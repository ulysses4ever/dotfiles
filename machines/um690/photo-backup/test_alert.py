import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import alert
from alert import AlertConfig, send_alert

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
CFG = AlertConfig(repo="someone/dotfiles", user=None)


class AlertTest(unittest.TestCase):
    """send_alert against a stand-in for gh that records how it is called."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.calls = self.tmp / "calls"
        self.calls.write_text("")
        self.open_issues([])
        gh = self.tmp / "gh"
        gh.write_text('#!/bin/sh\n'
                      f'[ -e "{self.tmp}/broken" ] && {{ echo "no network" >&2; exit 1; }}\n'
                      f'for a in "$@"; do printf "%s\\037" "$a"; done >> "{self.calls}"; printf "\\036" >> "{self.calls}"\n'
                      f'[ "$2" = list ] && cat "{self.tmp}/issues"\nexit 0\n')
        gh.chmod(0o755)
        patcher = mock.patch.dict(os.environ, {"PATH": f"{self.tmp}:{os.environ['PATH']}"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_issues(self, issues):
        (self.tmp / "issues").write_text(json.dumps(issues))

    def called(self, verb):
        calls = [line.split("\037")[:-1] for line in self.calls.read_text().split("\036")[:-1]]
        return [c for c in calls if c[1] == verb]

    def test_a_new_problem_opens_an_issue(self):
        self.assertTrue(send_alert(CFG, "Portable: backup FAILED", now=NOW))
        (created,) = self.called("create")
        self.assertEqual(created[created.index("--repo") + 1], "someone/dotfiles")
        self.assertEqual(created[created.index("--title") + 1], "um690: Portable: backup FAILED")
        self.assertIn("photo-backup status", created[created.index("--body") + 1])

    def test_a_problem_told_lately_is_not_told_again(self):
        self.open_issues([{"number": 7, "title": "um690: Portable: backup FAILED",
                           "updatedAt": "2026-12-26T12:00:00Z"}])
        self.assertTrue(send_alert(CFG, "Portable: backup FAILED", now=NOW))
        self.assertEqual(self.called("create") + self.called("comment"), [])

    def test_a_problem_that_lasts_is_told_again_on_the_same_issue(self):
        self.open_issues([{"number": 7, "title": "um690: Portable: backup FAILED",
                           "updatedAt": "2026-12-25T11:00:00Z"}])
        self.assertTrue(send_alert(CFG, "Portable: backup FAILED", now=NOW))
        self.assertEqual(self.called("create"), [])
        (comment,) = self.called("comment")
        self.assertEqual(comment[2], "7")

    def test_another_problem_gets_its_own_issue(self):
        self.open_issues([{"number": 7, "title": "um690: Plus: backup FAILED",
                           "updatedAt": "2026-12-28T11:00:00Z"}])
        send_alert(CFG, "Portable: backup FAILED", now=NOW)
        self.assertEqual(len(self.called("create")), 1)

    def test_no_network_is_not_an_error_for_the_caller(self):
        (self.tmp / "broken").touch()
        self.assertFalse(send_alert(CFG, "Portable: backup FAILED", now=NOW))

    def test_no_gh_is_not_an_error_for_the_caller(self):
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
            self.assertFalse(send_alert(CFG, "Portable: backup FAILED", now=NOW))

    def test_root_uses_the_users_own_login(self):
        me = __import__("pwd").getpwuid(os.getuid())
        with mock.patch("os.geteuid", return_value=0):
            cmd = alert._gh(AlertConfig(repo="r", user=me.pw_name), ["issue", "list"])
        self.assertEqual(cmd[:4], ["runuser", "-u", me.pw_name, "--"])
        self.assertIn(f"HOME={me.pw_dir}", cmd)
        self.assertIn(f"XDG_RUNTIME_DIR=/run/user/{me.pw_uid}", cmd)
        self.assertEqual(cmd[-3:], ["gh", "issue", "list"])


if __name__ == "__main__":
    unittest.main()
