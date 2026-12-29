"""The parts of NtfsDrive that can be tried without a real disk (the rest: e2e-test.sh)."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import drive as drivemod
from drive import DriveError, NtfsDrive, smart_report


class UnmountTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.device = self.tmp / "sdz1"
        self.device.write_bytes(b"")
        self.drive = NtfsDrive("portable", self.device, self.tmp / "mnt", settle_seconds=1)
        self.drive.mounted = True
        self.commands = []

    def unmount(self, flush_code):
        def fake(cmd, **kw):
            self.commands.append(cmd[0])
            if cmd[0] == "blockdev":
                return subprocess.CompletedProcess(cmd, flush_code, "", "Input/output error")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with mock.patch.object(drivemod.subprocess, "run", fake), \
             mock.patch.object(drivemod, "_mounts", lambda: []), \
             mock.patch.object(drivemod, "_holders", lambda device: []):
            self.drive.unmount()

    def test_unmount_flushes_the_device(self):
        self.unmount(0)
        self.assertEqual(self.commands, ["umount", "blockdev"])
        self.assertFalse(self.drive.mounted)

    def test_a_flush_that_fails_is_an_error(self):
        # Otherwise the read-back that follows may be answered from memory, not the disk.
        with self.assertRaises(DriveError) as caught:
            self.unmount(1)
        self.assertIn("Input/output error", str(caught.exception))
        self.assertFalse(self.drive.mounted)

    def test_a_flush_that_fails_because_the_drive_was_pulled_is_not(self):
        self.device.unlink()
        self.unmount(1)
        self.assertFalse(self.drive.mounted)


def smart(passed=True, **raw):
    """What `smartctl --json -H -A` prints for an ATA disk, cut down."""
    names = {5: "Reallocated_Sector_Ct", 197: "Current_Pending_Sector", 198: "Offline_Uncorrectable"}
    values = {5: raw.get("reallocated", 0), 197: raw.get("pending", 0), 198: raw.get("uncorrectable", 0)}
    return json.dumps({
        "smartctl": {"exit_status": 0}, "smart_status": {"passed": passed},
        "ata_smart_attributes": {"table": [
            {"id": i, "name": names[i], "raw": {"value": v, "string": str(v)}}
            for i, v in values.items()]}})


class SmartTest(unittest.TestCase):
    def test_a_healthy_disk_has_no_problems_and_its_counters_are_kept(self):
        self.assertEqual(smart_report(smart(), None), ([], {"5": 0, "197": 0, "198": 0}))

    def test_a_failed_health_check_is_a_problem(self):
        problems, _ = smart_report(smart(passed=False), None)
        self.assertEqual(len(problems), 1)
        self.assertIn("failing", problems[0])

    def test_sectors_that_cannot_be_read_are_a_problem(self):
        problems, _ = smart_report(smart(pending=8), None)
        self.assertEqual(len(problems), 1)
        self.assertIn("8 sectors", problems[0])
        problems, _ = smart_report(smart(uncorrectable=1), None)
        self.assertEqual(len(problems), 1)
        self.assertIn("1 sector", problems[0])

    def test_old_reallocated_sectors_are_not_but_new_ones_are(self):
        self.assertEqual(smart_report(smart(reallocated=16), None), ([], {"5": 16, "197": 0, "198": 0}))
        self.assertEqual(smart_report(smart(reallocated=16), {"5": 16, "197": 0, "198": 0})[0], [])
        problems, values = smart_report(smart(reallocated=24), {"5": 16, "197": 0, "198": 0})
        self.assertEqual(len(problems), 1)
        self.assertIn("8 more", problems[0])
        self.assertEqual(values["5"], 24)

    def test_a_disk_that_tells_nothing_is_not_a_problem(self):
        # The Portable's USB adapter hides SMART: smartctl answers without a health status.
        hidden = json.dumps({"smartctl": {"exit_status": 2}, "device": {"name": "/dev/sdc"}})
        self.assertEqual(smart_report(hidden, {"5": 1}), ([], None))
        self.assertEqual(smart_report("not json", None), ([], None))
        self.assertEqual(smart_report("", None), ([], None))

    def test_an_nvme_or_other_disk_without_the_ata_table_is_judged_by_its_status(self):
        nvme = json.dumps({"smartctl": {"exit_status": 0}, "smart_status": {"passed": False}})
        problems, values = smart_report(nvme, None)
        self.assertEqual(len(problems), 1)
        self.assertEqual(values, {})


class OpenElsewhereTest(unittest.TestCase):
    def test_a_drive_that_the_desktop_has_open_is_in_use_and_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            device = Path(tmp) / "sdz1"
            device.write_bytes(b"")
            real = str(device.resolve())
            disk = NtfsDrive("plus", device, Path(tmp) / "mnt")
            with mock.patch.object(drivemod, "_mounts", lambda: [(real, "/run/media/me/Plus", "rw")]), \
                 mock.patch.object(drivemod.subprocess, "run") as commands:
                with self.assertRaises(drivemod.DriveInUse) as caught:
                    disk.mount(read_only=True)
            self.assertEqual(caught.exception.where, "/run/media/me/Plus")
            commands.assert_not_called()
            self.assertFalse(disk.mounted)


class SlowWriteOutTest(unittest.TestCase):
    """After umount, ntfs-3g may hold gigabytes that a slow disk has yet to take."""

    def unmount(self, busy_for: float, writes_for: float) -> float:
        clock = [0.0]
        ok = subprocess.CompletedProcess([], 0, "", "")
        disk = NtfsDrive("slow", Path("/dev/nosuch"), Path("/nonexistent"), settle_seconds=60)
        with mock.patch.object(drivemod.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(drivemod.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), \
             mock.patch.object(drivemod.subprocess, "run", lambda *a, **kw: ok), \
             mock.patch.object(drivemod, "_holders", lambda device: ["ntfs-3g"] if clock[0] < busy_for else []), \
             mock.patch.object(drivemod, "_written", lambda device: int(min(clock[0], writes_for) * 100)):
            disk.mounted = True
            disk.unmount()
        self.assertFalse(disk.mounted)
        return clock[0]

    def test_a_disk_that_is_still_writing_is_waited_for(self):
        self.assertGreaterEqual(self.unmount(busy_for=600, writes_for=590), 600)

    def test_a_device_held_without_any_writing_is_given_up(self):
        with self.assertRaises(DriveError) as caught:
            self.unmount(busy_for=10_000, writes_for=100)
        self.assertIn("still in use", str(caught.exception))


class WrittenTest(unittest.TestCase):
    def test_it_reads_the_sectors_written_and_survives_a_missing_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            stat = Path(tmp) / "sdz1" / "stat"
            stat.parent.mkdir()
            stat.write_text("  11 22 33 44 55 66 77 88 99 1 2 3 4 5 6 7 8\n")
            with mock.patch.object(drivemod, "SYS_BLOCK", Path(tmp)):
                self.assertEqual(drivemod._written("/dev/sdz1"), 77)
                self.assertEqual(drivemod._written("/dev/gone"), 0)


if __name__ == "__main__":
    unittest.main()
