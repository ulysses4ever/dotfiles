"""Tell the owner by email that something is wrong, by way of an issue on GitHub.

The repository is public, so an issue carries a fixed heading and nothing
else: which files, which disk and what the error was stay on the server.
"""

from __future__ import annotations

import json
import logging
import os
import pwd
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

log = logging.getLogger("photo-backup")

PREFIX = "um690: "
AGAIN_DAYS = 3  # a problem that lasts is told again after this long
BODY = ("Details are on the server: `photo-backup status`, "
        "`journalctl -u 'photo-backup*' -u smartd`.\n\n"
        "Opened by the server itself. Close this once it is fixed; a problem that "
        f"lasts is told again here every {AGAIN_DAYS} days.")


@dataclass(frozen=True)
class AlertConfig:
    repo: str          # owner/name on GitHub
    user: str | None   # whose gh login to use when run as root


def _gh(cfg: AlertConfig, args: list[str]) -> list[str]:
    if os.geteuid() != 0 or not cfg.user:
        return ["gh", *args]
    who = pwd.getpwnam(cfg.user)
    run = f"/run/user/{who.pw_uid}"  # gh asks this user's keyring for its token
    return ["runuser", "-u", cfg.user, "--", "env", f"HOME={who.pw_dir}", f"XDG_RUNTIME_DIR={run}",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path={run}/bus", "gh", *args]


def _call(cfg: AlertConfig, *args: str) -> str:
    done = subprocess.run(_gh(cfg, list(args)), capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, cwd="/")
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or f"gh ended with code {done.returncode}")
    return done.stdout


def send_alert(cfg: AlertConfig | None, heading: str, now: datetime | None = None) -> bool:
    """Open an issue about HEADING, or add to the open one. False: could not; never raises."""
    if cfg is None:
        return False
    now = now or datetime.now(timezone.utc)
    title = PREFIX + heading
    try:
        found = json.loads(_call(cfg, "issue", "list", "--repo", cfg.repo, "--state", "open",
                                 "--limit", "200", "--json", "number,title,updatedAt"))
        same = [i for i in found if i["title"] == title]
        if not same:
            _call(cfg, "issue", "create", "--repo", cfg.repo, "--title", title, "--body", BODY)
        else:
            told = max(datetime.fromisoformat(i["updatedAt"].replace("Z", "+00:00")) for i in same)
            if now - told >= timedelta(days=AGAIN_DAYS):
                _call(cfg, "issue", "comment", str(same[0]["number"]), "--repo", cfg.repo,
                      "--body", "Still so, or so again.")
        return True
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
        log.error("could not send the alert %r: %s", heading, e)
        return False
