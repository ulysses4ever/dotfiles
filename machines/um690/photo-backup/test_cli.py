import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import cli
import run
from run import RunSkipped
from manifest import Manifest

NOW = datetime(2026, 12, 27, 12, 0, 0)


def write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class CliCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / "archive"
        write(self.archive / "a.jpg", b"photo a")
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps({
            "sections": [{"name": "archive", "source": str(self.archive)}],
            "drives": {"portable": "NO-SUCH-UUID-1", "plus": "NO-SUCH-UUID-2"},
            "state_dir": str(self.state),
            "mount_root": str(self.tmp / "run"),
            "notify_user": None,
            "db": None,
        }))
        self.notices = []
        self.alerts = []
        for where, name, fake in (
                (run, "desktop_notifier", lambda user: lambda *a: self.notices.append(a)),
                (run, "send_alert", lambda cfg, heading: self.alerts.append(heading) or True),
                (cli, "send_alert", lambda cfg, heading: self.alerts.append(heading) or True)):
            patcher = mock.patch.object(where, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--config", str(self.config), *args], now=NOW)
        return code, out.getvalue()

    def set_state(self, name, days_ago, result="ok"):
        (self.state / f"{name}.json").write_text(json.dumps({
            "last_success": (NOW - timedelta(days=days_ago)).isoformat(),
            "last_attempt": (NOW - timedelta(days=days_ago)).isoformat(),
            "result": result, "message": "4 new files, 14 B. Safe to unplug.",
            "copied_files": 4, "copied_bytes": 14, "free_bytes": 310 * 10**9,
            "last_full_verify": (NOW - timedelta(days=days_ago)).isoformat(),
        }))


class StatusTest(CliCase):
    def test_status_lists_each_drive(self):
        self.set_state("portable", 3)
        code, out = self.call("status")
        self.assertEqual(code, 0)
        self.assertIn("portable", out)
        self.assertIn("3 days ago", out)
        self.assertIn("310 GB free", out)
        self.assertIn("not attached", out)
        self.assertRegex(out, r"plus\s+never backed up")


class ReminderTest(CliCase):
    def test_reminder_is_quiet_when_drives_are_fresh(self):
        self.set_state("portable", 3)
        self.set_state("plus", 90)
        self.assertEqual(self.call("reminder")[0], 0)
        self.assertEqual(self.notices, [])

    def test_reminder_notifies_and_exits_1_for_a_stale_drive(self):
        self.set_state("portable", 3)
        self.set_state("plus", 95)
        code, out = self.call("reminder")
        self.assertEqual(code, 1)
        self.assertEqual(len(self.notices), 1)
        title, body, critical = self.notices[0]
        self.assertEqual(title, "Plus: no backup for 95 days")
        self.assertIn("Plug it in", body)
        # the heading of the issue stays the same from day to day
        self.assertEqual(self.alerts, ["Plus: no backup for over 90 days"])

    def test_a_failure_that_still_stands_is_sent_again(self):
        """GitHub may have been out of reach, or nobody logged in, when it happened."""
        self.set_state("portable", 1, result="failed")
        self.set_state("plus", 1)
        (self.state / "restore-test.json").write_text(json.dumps(
            {"when": NOW.isoformat(), "result": "failed", "dumps": [], "problems": ["x"]}))
        (self.state / "server-check.json").write_text(json.dumps(
            {"when": NOW.isoformat(), "files": 5, "rotted": ["archive/a.jpg"]}))
        code, _ = self.call("reminder")
        self.assertEqual(code, 0)
        self.assertEqual(self.notices, [])
        self.assertEqual(sorted(self.alerts), [
            "Portable: backup FAILED", "Restore test FAILED", "Server: photo files damaged"])


class AlertCommandTest(CliCase):
    def test_alert_sends_its_heading(self):
        self.assertEqual(self.call("alert", "a disk reports trouble")[0], 0)
        self.assertEqual(self.alerts, ["a disk reports trouble"])


class VerifyServerTest(CliCase):
    def prepare(self):
        m = Manifest()
        m.update("archive", self.archive)
        m.save(self.state / "manifest.tsv")

    def test_verify_server_passes_on_intact_files(self):
        self.prepare()
        code, out = self.call("verify-server")
        self.assertEqual(code, 0)
        self.assertEqual(self.notices, [])
        check = json.loads((self.state / "server-check.json").read_text())
        self.assertEqual((check["when"], check["rotted"]), (NOW.isoformat(), []))

    def test_verify_server_names_a_file_with_other_contents_and_same_stat(self):
        import os
        self.prepare()
        target = self.archive / "a.jpg"
        st = target.stat()
        target.write_bytes(b"photo X")
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
        code, out = self.call("verify-server")
        self.assertEqual(code, 1)
        self.assertIn("archive/a.jpg", out)
        self.assertTrue(self.notices[0][2])
        self.assertIn("archive/a.jpg", self.notices[0][1])
        self.assertEqual(self.alerts, ["Server: photo files damaged"])


class RunCommandTest(CliCase):
    def test_force_names_sections_and_the_time_is_left_to_the_run(self):
        seen = {}

        def fake_run(cfg, drive, *, force, now):
            seen.update(force=force, now=now, drive=drive.name)
            return mock.Mock(message="done")

        with mock.patch.object(cli, "run", fake_run):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cli.main(["--config", str(self.config), "run", "plus",
                                 "--force", "archive", "--force", "immich/library"])
        self.assertEqual(code, 0)
        self.assertEqual(seen, {"force": ["archive", "immich/library"], "now": None, "drive": "plus"})


class SkippedRunTest(CliCase):
    def test_a_skipped_run_is_no_failure_for_systemd(self):
        with mock.patch.object(cli, "run", side_effect=RunSkipped("the drive is open")):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = cli.main(["--config", str(self.config), "run", "plus"])
        self.assertIn("the drive is open", out.getvalue())
        self.assertEqual(code, 0)


class NightlyTest(CliCase):
    def test_nightly_leaves_a_drive_that_was_never_backed_up_alone(self):
        self.set_state("plus", 3)
        started = []
        with mock.patch.object(cli, "drive_present", lambda cfg, name: True), \
             mock.patch.object(cli.subprocess, "run", lambda cmd, **kw: started.append(cmd)):
            self.call("nightly")
        self.assertEqual(started, [["systemctl", "start", "--no-block", "photo-backup@plus.service"]])

    def test_nightly_starts_a_unit_per_attached_drive(self):
        self.set_state("portable", 3)
        self.set_state("plus", 3)
        started = []
        with mock.patch.object(cli, "drive_present", lambda cfg, name: name == "plus"), \
             mock.patch.object(cli.subprocess, "run", lambda cmd, **kw: started.append(cmd)):
            code, _ = self.call("nightly")
        self.assertEqual(code, 0)
        self.assertEqual(started, [["systemctl", "start", "--no-block", "photo-backup@plus.service"]])


if __name__ == "__main__":
    unittest.main()
