"""photo-backup: the command the systemd units and a person at the keyboard both use."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import vault
from alert import send_alert
from dbdump import dumps_in
from drive import NtfsDrive
from manifest import BadName, Manifest
from restoretest import dump_time, restore_test
from run import (CLOUD, CLOUD_REMINDER_DAYS, REMINDER_DAYS, Config, RunFailed, RunSkipped, human_size, load_state, lock,
                 notifier, plural, run, some, stale_drives, title, write_public)

DEFAULT_CONFIG = "/etc/photo-backup.json"

# Headings of failures. They are published, so they say nothing in particular.
SERVER_DAMAGED = "Server: photo files damaged"
RESTORE_FAILED = "Restore test FAILED"


def drive_for(cfg: Config, name: str) -> NtfsDrive:
    return NtfsDrive.by_uuid(name, cfg.drives[name], cfg.mount_root)


def drive_present(cfg: Config, name: str) -> bool:
    return drive_for(cfg, name).present()


def _ago(then: str, now: datetime) -> str:
    when = datetime.fromisoformat(then)
    days = (now - when).days
    age = "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"
    return f"{age} ({when:%Y-%m-%d %H:%M})"


def _cloud_status(cfg: Config, now: datetime, width: int) -> None:
    state = load_state(cfg, CLOUD)
    print(f"{CLOUD:<{width}}" + (
        f"last backup {_ago(state['last_success'], now)}, {plural(state['files'], 'file')}, "
        f"{human_size(state['bytes'])}" if state.get("last_success") else "never backed up"))
    lines = []
    if progress := state.get("progress"):
        when = datetime.fromisoformat(progress["when"])
        lines.append(f"uploading: {human_size(progress['done'])} of {human_size(progress['total'])} "
                     f"up ({when:%Y-%m-%d %H:%M})")
    elif state.get("result") == "failed":
        lines.append(f"last try {_ago(state['last_attempt'], now)} FAILED: {state.get('message', '')}")
    elif state.get("last_check"):
        lines.append(f"names and sizes there checked {_ago(state['last_check'], now)}"
                     + (f"; a sample brought back intact {_ago(state['last_sample'], now)}"
                        if state.get("last_sample") else ""))
    for line in lines:
        print(f"{'':<{width}}{line}")


def cmd_status(cfg: Config, now: datetime) -> int:
    width = max(len(name) for name in [*cfg.drives, "database"]) + 2
    for name in cfg.drives:
        state = load_state(cfg, name)
        parts = [f"last backup {_ago(state['last_success'], now)}" if state.get("last_success")
                 else "never backed up"]
        if state.get("free_bytes") is not None:
            parts.append(f"{state['free_bytes'] / 1e9:.0f} GB free")
        parts.append("attached" if drive_present(cfg, name) else "not attached")
        print(f"{name:<{width}}{', '.join(parts)}")
        if state.get("result") == "failed":
            print(f"{'':<{width}}last try {_ago(state['last_attempt'], now)} FAILED: "
                  f"{state.get('message', '')}")
        elif state.get("last_full_verify"):
            print(f"{'':<{width}}every file read back {_ago(state['last_full_verify'], now)}")
    if cfg.cloud:
        _cloud_status(cfg, now, width)
    try:
        check = json.loads((cfg.state_dir / "server-check.json").read_text())
        result = "all match" if not check["rotted"] else \
            f"{plural(len(check['rotted']), 'file')} DAMAGED: {some(check['rotted'])}"
        print(f"{'server':<{width}}{plural(check['files'], 'file')} checked "
              f"{_ago(check['when'], now)}: {result}")
    except (FileNotFoundError, ValueError, KeyError):
        print(f"{'server':<{width}}files not checked against their checksums yet")
    if cfg.restore:
        try:
            test = json.loads((cfg.state_dir / "restore-test.json").read_text())
            if test["result"] == "ok":
                n = len(test["dumps"])
                print(f"{'database':<{width}}restore tested {_ago(test['when'], now)}: "
                      f"{plural(n, 'dump')} load{'s' if n == 1 else ''} into an empty PostgreSQL")
            else:
                print(f"{'database':<{width}}restore test FAILED {_ago(test['when'], now)}: "
                      f"{'; '.join(test['problems'])}")
        except (FileNotFoundError, ValueError, KeyError):
            print(f"{'database':<{width}}restore not tested yet")
    return 0


def _saved(cfg: Config, name: str) -> dict:
    try:
        return json.loads((cfg.state_dir / name).read_text())
    except (FileNotFoundError, ValueError):
        return {}


def cmd_reminder(cfg: Config, now: datetime) -> int:
    """Daily: name the drives with no recent backup, and send out whatever failure still stands.

    The second in case GitHub could not be reached, or nobody had logged in
    yet, when it happened. send_alert keeps this from becoming a daily email.
    """
    notify = notifier(cfg)
    for name in cfg.drives:
        if load_state(cfg, name).get("result") == "failed":
            send_alert(cfg.alert, f"{title(name)}: backup FAILED")
    if _saved(cfg, "restore-test.json").get("result") == "failed":
        send_alert(cfg.alert, RESTORE_FAILED)
    if _saved(cfg, "server-check.json").get("rotted"):
        send_alert(cfg.alert, SERVER_DAMAGED)
    cloud_is_late = False
    if cfg.cloud:
        state = load_state(cfg, CLOUD)
        if state.get("result") == "failed":
            send_alert(cfg.alert, "Cloud: backup FAILED")
        since = state.get("last_success") or state.get("first_attempt")
        if since and (now - datetime.fromisoformat(since)).days > CLOUD_REMINDER_DAYS:
            cloud_is_late = True
            heading = f"Cloud: no backup for over {CLOUD_REMINDER_DAYS} days"
            print(heading)
            notify(heading, "See: photo-backup status", False)
            send_alert(cfg.alert, heading)
    stale = stale_drives(cfg, now)
    for name, days in stale.items():
        heading = f"{title(name)}: " + ("never backed up" if days is None
                                        else f"no backup for {days} days")
        print(heading)
        notify(heading, "Plug it in; the backup starts by itself.", False)
        send_alert(cfg.alert, f"{title(name)}: " + (
            "never backed up" if days is None else f"no backup for over {REMINDER_DAYS} days"))
    return 1 if stale or cloud_is_late else 0


def cmd_verify_server(cfg: Config, now: datetime) -> int:
    """Read every file on the server again: has one changed without its time changing?"""
    notify = notifier(cfg)
    with lock(cfg):
        manifest = Manifest.load(cfg.state_dir / "manifest.tsv")
        rotted: list[str] = []
        try:
            for s in cfg.all_sections:
                if s.source.is_dir():
                    rotted += manifest.rotted(s.name, s.source, s.excludes)
        except BadName as e:
            print(e, file=sys.stderr)
            return 1
    write_public(cfg.state_dir / "server-check.json", json.dumps(
        {"when": now.isoformat(), "files": len(manifest.entries), "rotted": rotted}, indent=1) + "\n")
    if not rotted:
        print(f"{plural(len(manifest.entries), 'file')} on the server match their checksums")
        return 0
    for key in rotted:
        print(f"DAMAGED: {key}")
    notify(SERVER_DAMAGED,
           f"{plural(len(rotted), 'file')}: {some(rotted)}\nThe contents changed and the dates did not. "
           "The backup drives still hold the earlier copies: do not delete anything there.", True)
    return 1


def cmd_restore_test(cfg: Config, now: datetime) -> int:
    """Load the newest dumps into a throwaway PostgreSQL and decrypt the encrypted copies:
    would a restore work today?"""
    if cfg.restore is None or cfg.db is None:
        print("the configuration has no restore_test (or no db)", file=sys.stderr)
        return 2
    notify = notifier(cfg)
    problems: list[str] = []
    dumps: list[Path] = []
    nightly = dumps_in(cfg.db.nightly_dir) if cfg.db.nightly_dir else []
    if nightly:
        dumps.append(nightly[-1])
        age = now - dump_time(nightly[-1])
        if age.days >= cfg.restore.max_age_days:
            problems.append(f"Immich's newest dump is {age.days} days old "
                            f"({nightly[-1].name}): its nightly dumps have stopped")
    elif cfg.db.nightly_dir:
        problems.append(f"Immich has no dump in {cfg.db.nightly_dir}")
    fresh = dumps_in(cfg.fresh_section.source)
    if fresh:
        dumps.append(fresh[-1])
    for dump in dumps:
        print(f"loading {dump.name} into an empty PostgreSQL ...", flush=True)
        result = restore_test(cfg.restore, dump)
        if result.counts:
            print("  " + ", ".join(f"{t}: {n:,}" for t, n in result.counts.items()))
        problems += [f"{dump.name}: {p}" for p in result.problems]
    for v in cfg.vaults:
        print(f"decrypting the copy of {v.name} ...", flush=True)
        with lock(cfg):  # a run may be adding to it
            bad = vault.check(v, cfg.vault_section(v).source)
        problems += [bad] if bad else []
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    write_public(cfg.state_dir / "restore-test.json", json.dumps(
        {"when": now.isoformat(), "result": "failed" if problems else "ok",
         "dumps": [d.name for d in dumps], "problems": problems}, indent=1) + "\n")
    if not problems:
        print(f"{plural(len(dumps), 'dump')} loaded; the row counts agree with the live database")
        for v in cfg.vaults:
            print(f"{v.name}: everything in the encrypted copy decrypts")
        return 0
    for problem in problems:
        print(f"PROBLEM: {problem}", file=sys.stderr)
    notify(RESTORE_FAILED,
           "; ".join(problems) + "\nA restore from these copies may not work. "
           "Run it again: sudo photo-backup restore-test", True)
    return 1


def cmd_alert(cfg: Config, heading: str) -> int:
    """For smartd: send a failure of something else on this server the same way."""
    return 0 if send_alert(cfg.alert, heading) else 1


def cmd_nightly(cfg: Config, now: datetime) -> int:
    for name in cfg.drives:
        # A drive that was never backed up is being set up by hand: leave it alone.
        if load_state(cfg, name).get("last_success") and drive_present(cfg, name):
            subprocess.run(["systemctl", "start", "--no-block", f"photo-backup@{name}.service"])
    return 0


def _stop_cleanly() -> None:
    def stop(signum, frame):
        raise SystemExit(f"signal {signum}")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)


def cmd_cloud(cfg: Config, force: list[str], now: datetime | None) -> int:
    if cfg.cloud is None:
        print("the configuration has no cloud", file=sys.stderr)
        return 2
    import cloudrun
    _stop_cleanly()
    try:
        report = cloudrun.cloud_run(cfg, force=force, now=now)
    except RunFailed as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    print(report.message)
    return 0


def cmd_run(cfg: Config, name: str, force: list[str], now: datetime | None) -> int:
    if name not in cfg.drives:
        print(f"no drive named {name}; there are: {', '.join(cfg.drives)}", file=sys.stderr)
        return 2
    _stop_cleanly()
    try:
        report = run(cfg, drive_for(cfg, name), force=force, now=now)
    except RunSkipped as e:
        print(f"skipped: {e}")
        return 0
    except RunFailed as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    print(report.message)
    return 0


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(prog="photo-backup")
    parser.add_argument("--config", default=os.environ.get("PHOTO_BACKUP_CONFIG", DEFAULT_CONFIG))
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="back up to an attached drive now")
    p_run.add_argument("name")
    p_run.add_argument("--force", action="append", default=[], metavar="SECTION",
                       help="let this section change by more than the limit (may be repeated)")
    p_cloud = sub.add_parser("cloud", help="back up to the cloud now")
    p_cloud.add_argument("--force", action="append", default=[], metavar="SECTION",
                         help="let this section change by more than the limit (may be repeated)")
    sub.add_parser("status", help="when each drive was last backed up")
    sub.add_parser("reminder", help="say which drives have had no backup for too long")
    sub.add_parser("verify-server", help="read every file on the server against its checksum")
    sub.add_parser("nightly", help="start a run for each attached drive")
    sub.add_parser("restore-test", help="load the newest database dumps into a throwaway PostgreSQL")
    p_alert = sub.add_parser("alert", help="open an issue on GitHub (an email) with this heading")
    p_alert.add_argument("heading")
    p_adopt = sub.add_parser("adopt", help="take over files already on a drive (once per drive)")
    p_adopt.add_argument("name")
    p_adopt.add_argument("--section", help="without one, the drive is only marked ready (--go)")
    p_adopt.add_argument("--from", dest="roots", action="append", default=[],
                         help="folder on the drive to look in, relative to its top")
    p_adopt.add_argument("--go", action="store_true", help="move the files (default: only report)")
    args = parser.parse_args(argv)

    cfg = Config.from_json(Path(args.config))
    if args.command == "run":
        return cmd_run(cfg, args.name, args.force, now)  # the run takes the time itself
    if args.command == "cloud":
        return cmd_cloud(cfg, args.force, now)
    if args.command == "alert":
        return cmd_alert(cfg, args.heading)
    now = now or datetime.now()
    if args.command == "adopt":
        from adopt import cmd_adopt
        if args.name not in cfg.drives:
            parser.error(f"no drive named {args.name}")
        return cmd_adopt(cfg, drive_for(cfg, args.name), args.section, args.roots, args.go)
    return {"status": cmd_status, "reminder": cmd_reminder,
            "verify-server": cmd_verify_server, "nightly": cmd_nightly,
            "restore-test": cmd_restore_test}[args.command](cfg, now)


def entry() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    sys.exit(main())


if __name__ == "__main__":
    entry()
