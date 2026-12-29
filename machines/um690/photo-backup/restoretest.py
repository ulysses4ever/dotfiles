"""Does a database dump really load? Tried on a throwaway PostgreSQL, never on the live one."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

_ERROR = re.compile(r"^(?:psql:[^ ]*: )?((?:ERROR|FATAL|PANIC):.*)$", re.MULTILINE)
_WHEN = re.compile(r"^immich-db-backup-(\d{8}T\d{6})-")


@dataclass(frozen=True)
class RestoreConfig:
    as_user: str | None             # PostgreSQL will not run as root: run its programs as this user
    role: str                       # the role the dump's tables belong to
    live_db: str | None             # connection string of the live database, for its row counts
    tables: tuple[str, ...]         # whose row counts are compared
    preload: str = ""               # shared_preload_libraries the dump's extensions need
    tolerate: tuple[str, ...] = ()  # regexes for errors that are known and harmless
    max_age_days: int = 3           # Immich makes a dump every night
    work_root: Path = Path("/var/tmp")


@dataclass
class Result:
    dump: Path
    counts: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def dump_time(dump: Path) -> datetime | None:
    found = _WHEN.match(Path(dump).name)
    return datetime.strptime(found[1], "%Y%m%dT%H%M%S") if found else None


def compare(restored: dict[str, int], live: dict[str, int]) -> list[str]:
    """A dump is a day or so behind the live database, so the counts need not be equal."""
    problems = []
    for table, there in live.items():
        here = restored.get(table)
        if here is None:
            problems.append(f"{table}: not in the dump")
        elif abs(here - there) > max(50, there // 20) or (here == 0 and there > 0):
            problems.append(f"{table}: {here:,} rows restored, {there:,} in the live database")
    return problems


def unexpected_errors(text: str, tolerate: tuple[str, ...]) -> list[str]:
    return [line for line in _ERROR.findall(text)
            if not any(re.search(known, line) for known in tolerate)]


def _as(rt: RestoreConfig, cmd: list[str]) -> list[str]:
    return ["runuser", "-u", rt.as_user, "--"] + cmd if rt.as_user else cmd


def _counts(rt: RestoreConfig, connect: list[str]) -> dict[str, int]:
    query = " union all ".join(f"select '{t}', count(*) from \"{t}\"" for t in rt.tables)
    done = subprocess.run(_as(rt, ["psql", *connect, "-X", "-At", "-F", "\t", "-c", query]),
                          capture_output=True, text=True, timeout=600, cwd="/")
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        raise RuntimeError(next((line for line in lines if "ERROR" in line or "FATAL" in line),
                                lines[0] if lines else f"psql ended with {done.returncode}"))
    found = {name: int(n) for name, n in (line.split("\t") for line in done.stdout.splitlines())}
    return {table: found[table] for table in rt.tables if table in found}


def live_counts(rt: RestoreConfig) -> dict[str, int]:
    return _counts(rt, ["--dbname", rt.live_db])


def restore_test(rt: RestoreConfig, dump: Path,
                 live_counts: Callable[[], dict[str, int]] | None = None) -> Result:
    """Load DUMP into a new, empty PostgreSQL in a temporary folder and count its rows."""
    result = Result(dump=Path(dump))
    live_counts = live_counts or (lambda: globals()["live_counts"](rt))
    work = Path(tempfile.mkdtemp(prefix="photo-backup-restore-", dir=rt.work_root))
    started = False

    def tool(cmd: list[str], **kw) -> subprocess.CompletedProcess:
        return subprocess.run(_as(rt, cmd), capture_output=True, text=True, cwd="/", **kw)

    try:
        if rt.as_user:
            shutil.chown(work, rt.as_user)
        data, connect = work / "data", ["-h", str(work), "-U", rt.role]
        done = tool(["initdb", "-D", str(data), "-U", rt.role, "-E", "UTF8", "--locale=C.UTF-8",
                     "-A", "trust"], timeout=300)
        if done.returncode != 0:
            result.problems.append("could not set up a test database: "
                                   + (done.stderr.strip().splitlines() or ["initdb failed"])[-1])
            return result
        # No network, a socket only this user can reach, and no care for a crash.
        options = (f"-c listen_addresses='' -c unix_socket_directories='{work}' "
                   f"-c shared_preload_libraries='{rt.preload}' -c fsync=off -c full_page_writes=off")
        done = tool(["pg_ctl", "-D", str(data), "-w", "-t", "120", "-l", str(work / "log"),
                     "-o", options, "start"], timeout=300)
        if done.returncode != 0:
            result.problems.append("the test database did not start: "
                                   + (done.stderr.strip().splitlines() or ["pg_ctl failed"])[-1])
            return result
        started = True
        done = tool(["createdb", *connect, "restored"], timeout=120)
        if done.returncode != 0:
            result.problems.append("could not create the test database: " + done.stderr.strip())
            return result

        # The dump is read here, as root if need be, and fed to psql.
        with open(work / "errors", "w+") as errors:
            unpack = subprocess.Popen(["gzip", "-dc", str(dump)], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE)
            with unpack.stdout, unpack.stderr:
                load = subprocess.run(
                    _as(rt, ["psql", *connect, "-d", "restored", "-X", "-q", "-o", "/dev/null"]),
                    stdin=unpack.stdout, stdout=subprocess.DEVNULL, stderr=errors, cwd="/",
                    timeout=4 * 3600)
                unpacked = unpack.stderr.read().decode(errors="replace").strip()
            if unpack.wait() != 0:
                result.problems.append(f"gzip could not unpack {Path(dump).name}: {unpacked}")
                return result
            errors.seek(0)
            bad = unexpected_errors(errors.read(), rt.tolerate)
        if load.returncode != 0:
            result.problems.append(f"psql ended with {load.returncode} while loading the dump")
        if bad:
            more = f" (and {len(bad) - 3:,} more)" if len(bad) > 3 else ""
            result.problems.append("errors while loading: " + "; ".join(bad[:3]) + more)
        try:
            result.counts = _counts(rt, connect + ["-d", "restored"])
        except (RuntimeError, ValueError) as e:
            result.problems.append(f"could not count the restored rows: {e}")
            return result
        try:
            live = live_counts()
        except (RuntimeError, ValueError, OSError) as e:
            result.problems.append(f"could not ask the live database for its row counts: {e}")
            return result
        result.problems += compare(result.counts, live)
        return result
    except subprocess.TimeoutExpired as e:
        result.problems.append(f"{e.cmd[0] if isinstance(e.cmd, list) else e.cmd} took too long")
        return result
    finally:
        if started:
            tool(["pg_ctl", "-D", str(work / "data"), "-m", "immediate", "-w", "stop"], timeout=120)
        shutil.rmtree(work, ignore_errors=True)
