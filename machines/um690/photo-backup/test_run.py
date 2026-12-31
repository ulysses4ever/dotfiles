import dataclasses
import fcntl
import gzip
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import run as runmod
import vault
from drive import DirDrive, DriveInUse
from manifest import Manifest
from mirror import RsyncFailed
from run import BACKUP_DIR, Config, DbConfig, RunFailed, RunSkipped, Section, run, stale_drives

NOW = datetime(2026, 12, 27, 12, 0, 0)
RUN = "2026-12-27_120000"


def write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def flip_byte_keeping_stat(path: Path) -> None:
    st = path.stat()
    data = bytearray(path.read_bytes())
    data[0] ^= 0xFF
    path.write_bytes(bytes(data))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class RunCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / "server" / "archive"
        self.dumps = self.tmp / "server" / "backups"
        write(self.archive / "2022" / "a.jpg", b"photo a")
        write(self.archive / "2022" / "b.jpg", b"photo b")
        write(self.dumps / ".immich", b"")
        write(self.dumps / "immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz", b"dump 26")
        self.cfg = Config(
            sections=(
                Section("archive", self.archive),
                Section("immich/db/nightly", self.dumps, require=(".immich",)),
                Section("julia-to-upload", self.tmp / "server" / "julia", optional=True),
            ),
            drives={"portable": "EAA4F316A4F2E44B"},
            state_dir=self.tmp / "state",
            mount_root=self.tmp / "run",
            db=None,
            notify_user=None,
        )
        self.drive = DirDrive("portable", self.tmp / "drive")
        self.base = self.drive.root / BACKUP_DIR
        write(self.base / ".initialized", b"")
        self.notices = []

    def go(self, **kw):
        kw.setdefault("now", NOW)
        return run(self.cfg, self.drive, notify=lambda *a: self.notices.append(a), **kw)

    def state(self):
        return json.loads((self.cfg.state_dir / "portable.json").read_text())


class RunTest(RunCase):
    def test_first_run_copies_everything_and_writes_sums_and_state(self):
        report = self.go()
        self.assertEqual(tree(self.base / "archive"), tree(self.archive))
        self.assertEqual(tree(self.base / "immich" / "db" / "nightly"), tree(self.dumps))
        self.assertEqual(sorted(report.copied), [
            "archive/2022/a.jpg", "archive/2022/b.jpg",
            "immich/db/nightly/.immich",
            "immich/db/nightly/immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz",
        ])
        sums = (self.base / "SHA256SUMS").read_text()
        self.assertIn("  archive/2022/a.jpg\n", sums)
        self.assertEqual(Manifest.load(self.cfg.state_dir / "manifest.tsv").verify_tree(self.base), [])
        state = self.state()
        self.assertEqual(state["result"], "ok")
        self.assertEqual(state["last_success"], NOW.isoformat())
        self.assertEqual(state["last_full_verify"], NOW.isoformat())
        self.assertEqual(state["copied_files"], 4)
        self.assertIn("4 new files", (self.base / "last-backup.txt").read_text())
        self.assertEqual(len(self.notices), 1)
        title, body, critical = self.notices[0]
        self.assertEqual(title, "Portable: backup done")
        self.assertIn("4 new files", body)
        self.assertIn("Safe to unplug.", body)
        self.assertFalse(critical)
        self.assertFalse(self.drive.mounted)
        self.assertTrue(report.full_reread)

    def test_second_run_copies_nothing_and_skips_the_full_reread(self):
        self.go()
        report = self.go(now=NOW + timedelta(days=1))
        self.assertEqual(report.copied, [])
        self.assertFalse(report.full_reread)
        self.assertEqual(self.state()["last_full_verify"], NOW.isoformat())

    def test_full_reread_is_due_after_90_days(self):
        self.go()
        self.assertFalse(self.go(now=NOW + timedelta(days=90)).full_reread)
        self.assertTrue(self.go(now=NOW + timedelta(days=91)).full_reread)

    def test_refuses_drive_without_initialized_marker(self):
        (self.base / ".initialized").unlink()
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn(".initialized", str(caught.exception))
        self.assertFalse((self.base / "archive").exists())
        self.assertFalse(self.drive.mounted)
        self.assertEqual(self.drive.calls, ["mount-ro", "unmount"])

    def test_no_dump_is_made_for_a_drive_that_is_refused(self):
        (self.base / ".initialized").unlink()
        self.cfg = dataclasses.replace(self.cfg, db=DbConfig(
            dump_command=("sh", "-c", "echo 'SELECT 1;'"), version_command=None,
            immich_version_url=None, nightly_dir=self.dumps))
        with self.assertRaises(RunFailed):
            self.go()
        self.assertFalse((self.cfg.state_dir / "fresh").exists())

    def test_source_without_required_marker_stops_before_touching_mirror(self):
        self.go()
        before = tree(self.base)
        calls = len(self.drive.calls)
        (self.dumps / ".immich").unlink()
        (self.archive / "2022" / "a.jpg").unlink()
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("immich/db/nightly", str(caught.exception))
        self.assertEqual(tree(self.base), before)
        self.assertEqual(self.drive.calls[calls:], [])

    def test_empty_source_stops_before_touching_mirror(self):
        self.go()
        before = tree(self.base)
        for p in sorted(self.archive.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("archive", str(caught.exception))
        self.assertIn("empty", str(caught.exception))
        self.assertEqual(tree(self.base), before)

    def test_missing_optional_section_is_skipped_and_its_copy_kept(self):
        write(self.tmp / "server" / "julia" / "v.mp4", b"video")
        self.go()
        (self.tmp / "server" / "julia" / "v.mp4").unlink()
        (self.tmp / "server" / "julia").rmdir()
        self.go()
        self.assertEqual((self.base / "julia-to-upload" / "v.mp4").read_bytes(), b"video")

    def test_changed_and_deleted_files_go_to_history(self):
        self.go(now=NOW - timedelta(days=1))
        write(self.archive / "2022" / "a.jpg", b"photo a, edited")
        (self.archive / "2022" / "b.jpg").unlink()
        report = self.go()
        hist = self.base / ".history" / RUN / "archive"
        self.assertEqual(tree(hist), {"2022/a.jpg": b"photo a", "2022/b.jpg": b"photo b"})
        self.assertEqual(tree(self.base / "archive"), {"2022/a.jpg": b"photo a, edited"})
        self.assertEqual(report.history_files, 2)
        self.assertNotIn("archive/2022/b.jpg", (self.base / "SHA256SUMS").read_text())

    def test_rotated_dumps_go_to_history(self):
        old = "immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz"
        self.go(now=NOW - timedelta(days=1))
        (self.dumps / old).unlink()
        write(self.dumps / "immich-db-backup-20261227T020000-v3.4.3-pg15.20.sql.gz", b"dump 27")
        self.go()
        self.assertEqual(tree(self.base / "immich" / "db" / "nightly"), tree(self.dumps))
        self.assertEqual(tree(self.base / ".history" / RUN / "immich" / "db" / "nightly"),
                         {old: b"dump 26"})

    def test_dumps_on_the_drive_outlive_the_servers_own(self):
        old = "immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz"
        self.go(now=NOW - timedelta(days=1))
        (self.dumps / old).unlink()   # deleted in Immich's admin page, say
        self.go()
        self.assertEqual((self.base / ".history" / RUN / "immich" / "db" / "nightly" / old).read_bytes(),
                         b"dump 26")

    def test_guard_stops_mass_deletion_and_force_overrides(self):
        for i in range(1200):
            write(self.archive / "many" / f"{i:04}.jpg", b"m")
        self.go(now=NOW - timedelta(days=1))
        for i in range(1200):
            (self.archive / "many" / f"{i:04}.jpg").unlink()
        before = tree(self.base)
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("would delete 1,200", str(caught.exception))
        self.assertIn("--force archive", str(caught.exception))
        self.assertEqual(tree(self.base), before)
        self.assertFalse((self.base / ".run-in-progress").exists())
        self.go(force=("archive",))
        self.assertEqual(len(tree(self.base / ".history" / RUN / "archive")), 1200)
        self.assertEqual(tree(self.base / "archive"), tree(self.archive))

    def test_file_changed_between_copy_and_checksum_is_copied_again(self):
        real_update = Manifest.update
        target = self.archive / "2022" / "a.jpg"

        def edit_then_update(manifest, section, root, excludes=()):
            if section == "archive" and target.read_bytes() == b"photo a":
                st = target.stat()
                target.write_bytes(b"edited!")
                os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 3_000_000_000))
            return real_update(manifest, section, root, excludes)

        with mock.patch.object(Manifest, "update", edit_then_update):
            report = self.go()
        self.assertEqual(report.changed_during_run, [])
        self.assertIn("archive/2022/a.jpg", report.copied)
        self.assertEqual((self.base / "archive" / "2022" / "a.jpg").read_bytes(), b"edited!")
        self.assertEqual(self.state()["result"], "ok")

    def test_file_removed_after_the_copy_on_a_full_reread_run(self):
        real_update = Manifest.update
        target = self.archive / "2022" / "b.jpg"

        def remove_then_update(manifest, section, root, excludes=()):
            target.unlink(missing_ok=True)
            return real_update(manifest, section, root, excludes)

        with mock.patch.object(Manifest, "update", remove_then_update):
            report = self.go()
        self.assertTrue(report.full_reread)
        self.assertEqual(report.changed_during_run, ["archive/2022/b.jpg"])
        self.assertNotIn("archive/2022/b.jpg", report.copied)
        self.assertNotIn("b.jpg", (self.base / "SHA256SUMS").read_text())
        self.go(now=NOW + timedelta(days=1))
        self.assertFalse((self.base / "archive" / "2022" / "b.jpg").exists())

    def test_files_that_arrive_during_the_run_are_copied_in_it(self):
        real_update = Manifest.update

        def arrive_then_update(manifest, section, root, excludes=()):
            if section == "archive" and not (self.archive / "new").exists():
                for i in range(150):
                    write(self.archive / "new" / f"{i:03}.jpg", b"n%d" % i)
            return real_update(manifest, section, root, excludes)

        with mock.patch.object(Manifest, "update", arrive_then_update):
            report = self.go()
        self.assertEqual(len(report.copied), 154)
        self.assertEqual(tree(self.base / "archive"), tree(self.archive))
        self.assertEqual(report.repaired, [])
        self.assertFalse((self.base / ".history").exists())

    def test_file_still_changing_is_left_for_the_next_run(self):
        # Changed after the copy and again after its checksum was taken, as a
        # file that is being written does.
        real_update, real_save = Manifest.update, Manifest.save
        target = self.archive / "2022" / "a.jpg"

        def edit(data, seconds):
            st = target.stat()
            target.write_bytes(data)
            os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + seconds * 1_000_000_000))

        def edit_then_update(manifest, section, root, excludes=()):
            if section == "archive" and target.read_bytes() == b"photo a":
                edit(b"edited!", 3)
            return real_update(manifest, section, root, excludes)

        def save_then_edit(manifest, path):
            real_save(manifest, path)
            if target.read_bytes() == b"edited!":
                edit(b"edited again", 3)

        with mock.patch.object(Manifest, "update", edit_then_update), \
             mock.patch.object(Manifest, "save", save_then_edit):
            report = self.go()
        self.assertEqual(report.changed_during_run, ["archive/2022/a.jpg"])
        self.assertNotIn("archive/2022/a.jpg", report.copied)
        self.assertEqual(self.state()["result"], "ok")
        self.assertIn("1 file changed during the run", self.notices[-1][1])
        self.assertNotIn("a.jpg", (self.base / "SHA256SUMS").read_text())
        again = self.go(now=NOW + timedelta(days=1))
        self.assertEqual(again.copied, ["archive/2022/a.jpg"])
        self.assertEqual(again.changed_during_run, [])
        self.assertEqual((self.base / "archive" / "2022" / "a.jpg").read_bytes(), b"edited again")
        self.assertIn("  archive/2022/a.jpg\n", (self.base / "SHA256SUMS").read_text())

    def test_corrupt_copy_fails_verification_and_names_file(self):
        self.go(now=NOW - timedelta(days=1))
        write(self.archive / "2022" / "new.jpg", b"new photo")
        real_unmount = DirDrive.unmount
        victim = self.base / "archive" / "2022" / "new.jpg"

        def corrupting_unmount(drive):
            if victim.exists() and victim.read_bytes() == b"new photo":
                flip_byte_keeping_stat(victim)
            real_unmount(drive)

        with mock.patch.object(DirDrive, "unmount", corrupting_unmount):
            with self.assertRaises(RunFailed) as caught:
                self.go()
        self.assertIn("archive/2022/new.jpg", str(caught.exception))
        self.assertIn("just copied", str(caught.exception))
        self.assertFalse((self.base / ".history").exists())  # no attempt to paper over it
        self.assertTrue((self.base / ".run-in-progress").exists())
        self.assertEqual(self.state()["result"], "failed")
        self.assertEqual(self.state()["last_success"], (NOW - timedelta(days=1)).isoformat())

    def test_repair_that_does_not_take_fails_the_run(self):
        self.go(now=NOW - timedelta(days=1))
        write(self.base / ".run-in-progress", b"x")
        victim = self.base / "archive" / "2022" / "b.jpg"
        real_unmount = DirDrive.unmount

        def corrupting_unmount(drive):
            if victim.exists() and victim.read_bytes() == b"photo b":
                flip_byte_keeping_stat(victim)
            real_unmount(drive)

        with mock.patch.object(DirDrive, "unmount", corrupting_unmount):
            with self.assertRaises(RunFailed) as caught:
                self.go()
        self.assertIn("could not be replaced: archive/2022/b.jpg", str(caught.exception))
        self.assertTrue((self.base / ".run-in-progress").exists())

    def second_drive(self):
        second = DirDrive("plus", self.tmp / "drive2")
        write(second.root / BACKUP_DIR / ".initialized", b"")
        self.cfg = dataclasses.replace(self.cfg, drives={"portable": "A", "plus": "B"})
        return second, second.root / BACKUP_DIR

    def test_server_file_changed_under_the_same_date_is_reported_as_the_servers(self):
        self.go(now=NOW - timedelta(days=2))
        flip_byte_keeping_stat(self.archive / "2022" / "a.jpg")
        second, base2 = self.second_drive()
        for day in (1, 0):   # the same finding each time, nothing piling up
            with self.assertRaises(RunFailed) as caught:
                run(self.cfg, second, now=NOW - timedelta(days=day),
                    notify=lambda *a: self.notices.append(a))
            message = str(caught.exception)
            self.assertIn("archive/2022/a.jpg", message)
            self.assertIn("on the server", message)
            self.assertIn("touch", message)   # what to do if the change was meant
            self.assertNotIn("cable", message)
            self.assertFalse((base2 / ".history").exists())
            self.assertFalse((base2 / ".run-in-progress").exists())
            self.assertNotIn("a.jpg", (base2 / "SHA256SUMS").read_text())
        self.assertEqual(second.calls.count("mount"), 2 * 2)   # no repair cycles
        # The first drive still has the contents from before the change.
        write(self.base / ".run-in-progress", b"x")
        self.go()   # a full re-read: its copy still matches the checksum, so it is left alone
        self.assertEqual((self.base / "archive" / "2022" / "a.jpg").read_bytes(), b"photo a")
        self.assertFalse((self.base / ".history").exists())

    def test_many_damaged_copies_stop_the_run_and_nothing_is_moved(self):
        for i in range(60):
            write(self.archive / "many" / f"{i:02}.jpg", b"photo %d" % i)
        self.go(now=NOW - timedelta(days=1))
        for copy in (self.base / "archive" / "many").iterdir():
            flip_byte_keeping_stat(copy)
        write(self.base / ".run-in-progress", b"x")
        before = tree(self.base / "archive")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("60 copies", str(caught.exception))
        self.assertIn("cable", str(caught.exception))
        self.assertEqual(tree(self.base / "archive"), before)
        self.assertFalse((self.base / ".history").exists())

    def test_copy_that_cannot_be_read_is_replaced(self):
        self.go(now=NOW - timedelta(days=1))
        write(self.base / ".run-in-progress", b"x")
        copy = self.base / "archive" / "2022" / "b.jpg"
        bad_inode = copy.stat().st_ino
        real = runmod.manifest_module.sha256_file

        def io_error(path):
            if Path(path) == copy and copy.stat().st_ino == bad_inode:
                raise OSError(5, "Input/output error")
            return real(path)

        with mock.patch.object(runmod.manifest_module, "sha256_file", io_error):
            report = self.go()
        self.assertEqual(report.repaired, ["archive/2022/b.jpg"])
        self.assertEqual(copy.read_bytes(), b"photo b")

    def test_the_restore_guide_goes_on_the_drive(self):
        guide = self.tmp / "RESTORE.md"
        guide.write_text("# How to restore\n")
        self.cfg = dataclasses.replace(self.cfg, guide=guide)
        self.go(now=NOW - timedelta(days=1))
        self.assertEqual((self.base / "HOW-TO-RESTORE.md").read_text(), "# How to restore\n")
        guide.write_text("# How to restore, second edition\n")
        self.go()
        self.assertEqual((self.base / "HOW-TO-RESTORE.md").read_text(),
                         "# How to restore, second edition\n")
        self.assertFalse((self.base / ".history").exists())   # it is the job's own file

    def test_a_section_may_not_be_named_like_the_guide(self):
        with self.assertRaises(ValueError):
            dataclasses.replace(self.cfg, sections=(Section("HOW-TO-RESTORE.md", self.archive),))

    def test_manifest_is_kept_on_the_drive_too(self):
        self.go()
        self.assertEqual((self.base / "manifest.tsv").read_bytes(),
                         (self.cfg.state_dir / "manifest.tsv").read_bytes())

    def test_lost_server_state_falls_back_on_the_drives_manifest(self):
        import shutil
        self.go(now=NOW - timedelta(days=1))
        shutil.rmtree(self.cfg.state_dir)
        flip_byte_keeping_stat(self.archive / "2022" / "a.jpg")   # the server's file rots
        report = self.go()
        self.assertTrue(report.full_reread)
        self.assertEqual(report.repaired, [])
        self.assertEqual((self.base / "archive" / "2022" / "a.jpg").read_bytes(), b"photo a")
        self.assertFalse((self.base / ".history").exists())
        # ... and the server's check still knows the good checksum.
        restored = Manifest.load(self.cfg.state_dir / "manifest.tsv")
        self.assertEqual(restored.rotted("archive", self.archive), ["archive/2022/a.jpg"])

    def test_damaged_server_manifest_stops_the_run_and_says_what_to_do(self):
        self.go(now=NOW - timedelta(days=1))
        (self.cfg.state_dir / "manifest.tsv").write_text("garbage\n")
        write(self.archive / "2022" / "c.jpg", b"photo c")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("manifest.tsv", str(caught.exception))
        self.assertIn("damaged", str(caught.exception))
        self.assertFalse((self.base / "archive" / "2022" / "c.jpg").exists())

    def test_failure_notice_is_sent_even_when_the_state_cannot_be_saved(self):
        (self.dumps / ".immich").unlink()
        with mock.patch.object(runmod, "save_state", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(RunFailed):
                self.go()
        self.assertEqual(self.notices[-1][0], "Portable: backup FAILED")

    def test_a_drive_that_reports_trouble_fails_the_run_after_the_copy(self):
        self.drive.health_result = (["the drive has 8 sectors it cannot read"], {"5": 0, "197": 8, "198": 0})
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("8 sectors it cannot read", str(caught.exception))
        self.assertIn("were copied and read back", str(caught.exception))
        self.assertEqual(tree(self.base / "archive"), tree(self.archive))
        self.assertFalse((self.base / ".run-in-progress").exists())
        self.assertIn("8 sectors", (self.base / "last-backup.txt").read_text())

    def test_the_drives_counters_are_remembered_for_the_next_run(self):
        self.drive.health_result = ([], {"5": 16, "197": 0, "198": 0})
        self.go(now=NOW - timedelta(days=1))
        self.assertEqual(self.drive.health_asked, [None])
        self.go()
        self.assertEqual(self.drive.health_asked, [None, {"5": 16, "197": 0, "198": 0}])

    def test_a_drive_that_tells_nothing_keeps_what_was_remembered(self):
        self.drive.health_result = ([], {"5": 16, "197": 0, "198": 0})
        self.go(now=NOW - timedelta(days=1))
        self.drive.health_result = ([], None)
        self.go()
        state = json.loads((self.cfg.state_dir / "portable.json").read_text())
        self.assertEqual(state["smart"], {"5": 16, "197": 0, "198": 0})

    def test_sums_that_do_not_read_back_fail_the_run(self):
        def bad_copy(src, dst):
            Path(dst).write_bytes(b"garbage")

        with mock.patch.object(runmod.shutil, "copyfile", bad_copy):
            with self.assertRaises(RunFailed) as caught:
                self.go()
        self.assertIn("SHA256SUMS on the drive does not read back", str(caught.exception))
        self.assertFalse(self.drive.mounted)

    def test_damaged_copy_of_a_file_that_then_changed_is_not_listed(self):
        self.go(now=NOW - timedelta(days=1))
        write(self.base / ".run-in-progress", b"x")
        flip_byte_keeping_stat(self.base / "archive" / "2022" / "b.jpg")
        target = self.archive / "2022" / "b.jpg"
        real_save = Manifest.save

        def save_then_edit(manifest, path):
            real_save(manifest, path)
            if target.read_bytes() == b"photo b":
                st = target.stat()
                target.write_bytes(b"photo b, edited")
                os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 3_000_000_000))

        with mock.patch.object(Manifest, "save", save_then_edit):
            report = self.go()
        self.assertEqual(report.changed_during_run, ["archive/2022/b.jpg"])
        self.assertEqual(report.repaired, [])
        self.assertNotIn("b.jpg", (self.base / "SHA256SUMS").read_text())
        self.go(now=NOW + timedelta(days=1))
        self.assertEqual((self.base / "archive" / "2022" / "b.jpg").read_bytes(), b"photo b, edited")
        done = subprocess.run(["sha256sum", "--check", "--quiet", "--strict", "SHA256SUMS"],
                              cwd=self.base, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_cut_off_run_rereads_all_and_repairs(self):
        self.go(now=NOW - timedelta(days=1))
        write(self.base / ".run-in-progress", b"2026-12-26_120000")
        flip_byte_keeping_stat(self.base / "archive" / "2022" / "b.jpg")
        report = self.go()
        self.assertTrue(report.full_reread)
        self.assertEqual(report.repaired, ["archive/2022/b.jpg"])
        self.assertEqual((self.base / "archive" / "2022" / "b.jpg").read_bytes(), b"photo b")
        damaged = self.base / ".history" / RUN / "damaged" / "archive" / "2022" / "b.jpg"
        self.assertTrue(damaged.exists())
        self.assertFalse((self.base / ".run-in-progress").exists())
        body = self.notices[-1][1]
        self.assertIn("cut off", body)
        self.assertIn("chkdsk", body)
        self.assertIn("other files on the drive were not checked", body)

    def test_old_history_is_pruned(self):
        write(self.base / ".history" / "2026-09-01_033000" / "archive" / "old.jpg")
        write(self.base / ".history" / "2026-12-01_033000" / "archive" / "recent.jpg")
        self.go()
        self.assertEqual(sorted(p.name for p in (self.base / ".history").iterdir()), ["2026-12-01_033000"])

    def test_failure_sends_critical_notice_and_records_state(self):
        (self.dumps / ".immich").unlink()
        with self.assertRaises(RunFailed):
            self.go()
        title, body, critical = self.notices[-1]
        self.assertEqual(title, "Portable: backup FAILED")
        self.assertTrue(critical)
        self.assertIn("immich/db/nightly", body)
        state = self.state()
        self.assertEqual((state["result"], state["last_success"]), ("failed", None))
        self.assertEqual(state["last_attempt"], NOW.isoformat())

    def test_bad_file_name_fails_before_anything_is_copied(self):
        write(self.archive / "2022" / "bad\nname.jpg")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("bad", str(caught.exception))
        self.assertFalse((self.base / "archive").exists())

    def test_dangling_link_is_skipped_and_reported(self):
        os.symlink("/nonexistent/girls", self.archive / "g")
        report = self.go()
        self.assertEqual(report.skipped_links, ["archive/g"])
        self.assertFalse(os.path.lexists(self.base / "archive" / "g"))

    def two_sections_over_the_limit(self):
        julia = self.tmp / "server" / "julia"
        for i in range(1100):
            write(self.archive / "many" / f"{i:04}.jpg", b"m")
            write(julia / f"{i:04}.mp4", b"v")
        self.go(now=NOW - timedelta(days=1))
        for i in range(1100):
            (self.archive / "many" / f"{i:04}.jpg").unlink()
            (julia / f"{i:04}.mp4").unlink()
        write(julia / "left.mp4", b"v")

    def test_guard_names_every_section_over_the_limit(self):
        self.two_sections_over_the_limit()
        with self.assertRaises(RunFailed) as caught:
            self.go()
        message = str(caught.exception)
        self.assertIn("archive: would delete 1,100", message)
        self.assertIn("julia-to-upload: would delete 1,100", message)
        self.assertIn("--force archive --force julia-to-upload", message)

    def test_force_covers_only_the_section_it_names(self):
        self.two_sections_over_the_limit()
        before = tree(self.base)
        with self.assertRaises(RunFailed) as caught:
            self.go(force=("archive",))
        self.assertNotIn("archive: would delete", str(caught.exception))
        self.assertIn("julia-to-upload: would delete 1,100", str(caught.exception))
        self.assertEqual(tree(self.base), before)
        self.go(force=("archive", "julia-to-upload"))
        self.assertEqual(tree(self.base / "julia-to-upload"), {"left.mp4": b"v"})

    def test_force_for_a_section_that_does_not_exist_is_refused(self):
        with self.assertRaises(RunFailed) as caught:
            self.go(force=("archiv",))
        self.assertIn("archiv", str(caught.exception))
        self.assertEqual(self.drive.calls, [])

    def test_expired_history_is_pruned_before_the_space_check(self):
        expired = self.base / ".history" / "2026-09-01_033000"
        write(expired / "archive" / "old.jpg")
        with mock.patch.object(DirDrive, "free_bytes",
                               lambda drive: 1024 if expired.exists() else 10**12):
            self.go()
        self.assertFalse(expired.exists())

    def test_marker_removed_only_on_success(self):
        self.go(now=NOW - timedelta(days=1))
        self.assertFalse((self.base / ".run-in-progress").exists())
        write(self.archive / "2022" / "c.jpg", b"photo c")
        real = runmod.run_rsync

        def failing(src, dst, backup_dir, excludes, dry_run, skip=()):
            if not dry_run:
                raise RsyncFailed(11, "write failed: No space left on device (28)")
            return real(src, dst, backup_dir, excludes, dry_run, skip)

        with mock.patch.object(runmod, "run_rsync", failing):
            with self.assertRaises(RunFailed) as caught:
                self.go()
        self.assertIn("No space left", str(caught.exception))
        self.assertTrue((self.base / ".run-in-progress").exists())
        self.assertFalse(self.drive.mounted)
        self.assertIn("The drive is unmounted.", self.notices[-1][1])

    def test_not_enough_space_stops_before_copying(self):
        write(self.archive / "2022" / "big.bin", b"b" * 4096)
        with mock.patch.object(DirDrive, "free_bytes", lambda drive: 1024):
            with self.assertRaises(RunFailed) as caught:
                self.go()
        self.assertIn("free", str(caught.exception))
        self.assertFalse((self.base / "archive").exists())
        self.assertFalse((self.base / ".run-in-progress").exists())

    def edit_keeping_size_and_second(self, path: Path, data: bytes):
        st = path.stat()
        assert len(data) == st.st_size
        path.write_bytes(data)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))

    def test_edit_with_the_same_size_in_the_same_second_is_copied(self):
        target = self.archive / "2022" / "a.jpg"
        os.utime(target, ns=(0, 1_600_000_000_000_000_000))
        self.go(now=NOW - timedelta(days=1))
        self.edit_keeping_size_and_second(target, b"PHOTO A")
        report = self.go()
        self.assertEqual((self.base / "archive" / "2022" / "a.jpg").read_bytes(), b"PHOTO A")
        self.assertEqual(report.copied, ["archive/2022/a.jpg"])
        self.assertEqual(report.repaired, [])
        self.assertEqual(tree(self.base / ".history" / RUN / "superseded"),
                         {"archive/2022/a.jpg": b"photo a"})
        self.assertEqual(Manifest.load(self.cfg.state_dir / "manifest.tsv").verify_tree(self.base), [])

    def test_second_drive_also_gets_a_same_second_edit(self):
        target = self.archive / "2022" / "a.jpg"
        os.utime(target, ns=(0, 1_600_000_000_000_000_000))
        second = DirDrive("plus", self.tmp / "drive2")
        write(second.root / BACKUP_DIR / ".initialized", b"")
        cfg = dataclasses.replace(self.cfg, drives={"portable": "A", "plus": "B"})
        self.go(now=NOW - timedelta(days=2))
        run(cfg, second, now=NOW - timedelta(days=2), notify=lambda *a: None)
        self.edit_keeping_size_and_second(target, b"PHOTO A")
        self.go(now=NOW - timedelta(days=1))
        report = run(cfg, second, now=NOW, notify=lambda *a: None)
        self.assertEqual(report.copied, ["archive/2022/a.jpg"])
        self.assertEqual((second.root / BACKUP_DIR / "archive" / "2022" / "a.jpg").read_bytes(), b"PHOTO A")

    def test_many_copies_with_other_dates_stop_the_run(self):
        for i in range(150):
            write(self.archive / "many" / f"{i:03}.jpg", b"m")
        self.go(now=NOW - timedelta(days=1))
        for copy in (self.base / "archive" / "many").iterdir():
            st = copy.stat()
            os.utime(copy, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
        before = tree(self.base / "archive")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("150", str(caught.exception))
        self.assertIn("dates", str(caught.exception))
        self.assertEqual(tree(self.base / "archive"), before)
        self.assertFalse((self.base / ".history").exists())

    def test_damaged_copy_whose_original_is_gone_is_reported_and_left(self):
        julia = self.tmp / "server" / "julia"
        write(julia / "v.mp4", b"video")
        self.go(now=NOW - timedelta(days=1))
        (julia / "v.mp4").unlink()
        julia.rmdir()
        copy = self.base / "julia-to-upload" / "v.mp4"
        flip_byte_keeping_stat(copy)
        write(self.base / ".run-in-progress", b"x")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("julia-to-upload/v.mp4", str(caught.exception))
        self.assertIn("no longer on the server", str(caught.exception))
        self.assertTrue(copy.exists())
        self.assertEqual(self.state()["last_full_verify"], NOW.isoformat())

    def test_sums_list_only_what_this_drive_holds(self):
        julia = self.tmp / "server" / "julia"
        write(julia / "v.mp4", b"video")
        self.go(now=NOW - timedelta(days=1))
        (julia / "v.mp4").unlink()
        julia.rmdir()
        second = DirDrive("plus", self.tmp / "drive2")
        write(second.root / BACKUP_DIR / ".initialized", b"")
        cfg = dataclasses.replace(self.cfg, drives={"portable": "A", "plus": "B"})
        run(cfg, second, now=NOW, notify=lambda *a: None)
        self.go()
        self.assertNotIn("julia", (second.root / BACKUP_DIR / "SHA256SUMS").read_text())
        self.assertIn("  julia-to-upload/v.mp4\n", (self.base / "SHA256SUMS").read_text())
        for base in (self.base, second.root / BACKUP_DIR):
            done = subprocess.run(["sha256sum", "--check", "--quiet", "--strict", "SHA256SUMS"],
                                  cwd=base, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_no_space_after_a_cut_off_run_keeps_the_mark(self):
        self.go(now=NOW - timedelta(days=1))
        write(self.base / ".run-in-progress", b"x")
        write(self.archive / "2022" / "big.bin", b"b" * 4096)
        with mock.patch.object(DirDrive, "free_bytes", lambda drive: 1024):
            with self.assertRaises(RunFailed):
                self.go()
        self.assertTrue((self.base / ".run-in-progress").exists())

    def test_space_margin_is_configurable(self):
        with mock.patch.object(DirDrive, "free_bytes", lambda drive: 100_000):
            with self.assertRaises(RunFailed):
                self.go()
            self.cfg = dataclasses.replace(self.cfg, space_margin=50_000)
            self.assertEqual(len(self.go().copied), 4)

    def test_second_drive_is_verified_against_the_same_manifest(self):
        self.go(now=NOW - timedelta(days=1))
        second = DirDrive("plus", self.tmp / "drive2")
        write(second.root / BACKUP_DIR / ".initialized", b"")
        cfg = dataclasses.replace(self.cfg, drives={"portable": "A", "plus": "B"})
        report = run(cfg, second, now=NOW, notify=lambda *a: None)
        self.assertEqual(len(report.copied), 4)
        self.assertTrue(report.full_reread)
        self.assertEqual(tree(second.root / BACKUP_DIR / "archive"), tree(self.archive))
        self.assertEqual(
            (second.root / BACKUP_DIR / "SHA256SUMS").read_bytes(),
            (self.base / "SHA256SUMS").read_bytes(),
        )
        self.assertEqual(second.calls[-2:], ["mount-ro", "unmount"])


class SideBySideTest(RunCase):
    """Reading a drive back takes hours and needs nothing the drives share: other drives' runs go on meanwhile."""

    def free(self, name: str = "lock") -> bool:
        """Could another run take this lock right now?"""
        with open(self.cfg.mount_root / name, "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True

    def watching(self, what: str, seen: list, name: str = "lock", then=None):
        """Patch run.WHAT so that each call first notes whether the lock NAME is free."""
        real = getattr(runmod, what)

        def stand_in(*args, **kw):
            seen.append(self.free(name))
            if then:
                then()
            return real(*args, **kw)

        return mock.patch.object(runmod, what, stand_in)

    def test_the_shared_lock_is_free_while_the_copies_are_read_back(self):
        seen = []
        with self.watching("_check", seen):
            self.go()
        self.assertEqual(seen, [True])

    def test_the_shared_lock_is_held_while_files_are_copied(self):
        seen = []
        with self.watching("_copy", seen):
            self.go()
        self.assertTrue(seen)
        self.assertEqual(set(seen), {False})

    def test_the_shared_lock_is_held_again_when_the_run_is_written_up(self):
        seen = []
        with self.watching("_message", seen):
            self.go()
        self.assertEqual(seen, [False])

    def test_the_second_reading_after_a_repair_is_under_the_lock(self):
        self.go()
        flip_byte_keeping_stat(self.base / "archive" / "2022" / "a.jpg")
        seen = []
        with self.watching("_check", seen):
            report = self.go(now=NOW + timedelta(days=100))
        self.assertEqual(report.repaired, ["archive/2022/a.jpg"])
        self.assertEqual(seen, [True, False])

    def test_the_drives_own_lock_is_held_from_the_copy_to_the_end(self):
        copying, reading, writing_up = [], [], []
        with self.watching("_copy", copying, "portable.lock"), \
                self.watching("_check", reading, "portable.lock"), \
                self.watching("_message", writing_up, "portable.lock"):
            self.go()
        self.assertEqual(set(copying) | set(reading) | set(writing_up), {False})
        self.assertTrue(self.free("portable.lock"))
        self.assertTrue(self.free())

    def test_what_another_run_added_to_the_list_of_checksums_is_kept(self):
        listed = self.cfg.state_dir / "manifest.tsv"

        def another_run():
            m = Manifest.load(listed)
            m.entries["julia-archive/new.jpg"] = dataclasses.replace(
                m.entries["archive/2022/a.jpg"], size=7)
            m.save(listed)

        with self.watching("_check", [], then=another_run):
            self.go()
        self.assertIn("julia-archive/new.jpg", Manifest.load(listed).entries)
        self.assertEqual((self.base / "manifest.tsv").read_bytes(), listed.read_bytes())
        self.assertEqual(self.state()["result"], "ok")
        self.assertNotIn("julia-archive/new.jpg", (self.base / "SHA256SUMS").read_text())

    def test_a_run_stopped_while_reading_does_not_wait_for_the_lock(self):
        held = []

        def another_run_takes_the_lock_and_this_one_is_stopped():
            f = open(self.cfg.mount_root / "lock", "w")
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held.append(f)
            raise SystemExit("signal 15")

        outcome = []

        def go():
            try:
                self.go()
            except BaseException as e:
                outcome.append(e)

        with self.watching("_check", [], then=another_run_takes_the_lock_and_this_one_is_stopped):
            t = threading.Thread(target=go, daemon=True)
            t.start()
            t.join(10)
            stuck = t.is_alive()
        for f in held:
            f.close()
        self.assertFalse(stuck, "the stopped run is waiting for the lock")
        self.assertIsInstance(outcome[0], RunFailed)
        self.assertEqual(self.state()["result"], "failed")
        self.assertFalse(self.drive.mounted)


class OpenOnTheDesktopTest(RunCase):
    """Someone is using the drive: that is what it is there for, not a failure."""

    def in_use_at_mount(self, nth):
        real, count = self.drive.mount, [0]

        def mount(read_only=False):
            count[0] += 1
            if count[0] == nth:
                raise DriveInUse("/dev/sdz1", "/run/media/me/Portable")
            real(read_only)

        self.drive.mount = mount

    def check_skipped(self, nth_mount):
        self.go()
        before, files = self.state(), tree(self.base)
        self.notices.clear()
        self.in_use_at_mount(nth_mount)
        with self.assertRaises(RunSkipped):
            self.go(now=NOW + timedelta(days=1))
        self.assertEqual(self.state(), before)
        self.assertEqual(tree(self.base), files)
        self.assertFalse(self.drive.mounted)
        [(title, body, critical)] = self.notices
        self.assertEqual(title, "Portable: backup skipped")
        self.assertIn("/run/media/me/Portable", body)
        self.assertFalse(critical)

    def test_open_from_the_start_skips_the_run(self):
        self.check_skipped(1)

    def test_opened_while_the_database_was_dumped_skips_the_run(self):
        self.check_skipped(2)

    def test_opened_half_way_through_the_run_is_a_failure(self):
        self.in_use_at_mount(3)
        with self.assertRaises(RunFailed):
            self.go()
        self.assertEqual(self.state()["result"], "failed")
        self.assertTrue(self.notices[-1][2])


class VaultSectionTest(RunCase):
    """The encrypted section, with a stand-in for restic: what the run does around it."""

    def setUp(self):
        super().setUp()
        self.secret = self.tmp / "server" / "Dropbox"
        write(self.secret / "a-list.txt", b"hunter2")
        self.vault = vault.Vault("dropbox", self.secret, self.tmp / "password")
        self.cfg = dataclasses.replace(self.cfg, vaults=(self.vault,))
        self.repo = self.cfg.state_dir / "encrypted" / "dropbox"
        self.fail = None

        def update(v, repo):
            if self.fail:
                raise vault.VaultFailed(self.fail)
            write(repo / "config", b"cfg")
            write(repo / "locks" / "1", b"lock")
            write(repo / "data" / "ab" / "abcd", bytes(b ^ 0x55 for b in (v.source / "a-list.txt").read_bytes()))

        patcher = mock.patch.object(vault, "update", update)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_drive_gets_the_encrypted_copy_and_not_the_folder(self):
        report = self.go()
        self.assertIn("dropbox/data/ab/abcd", report.copied)
        self.assertEqual(sorted(tree(self.base / "dropbox")), ["config", "data/ab/abcd"])
        for data in tree(self.base).values():
            self.assertNotIn(b"hunter2", data)
        self.assertIn("  dropbox/config\n", (self.base / "SHA256SUMS").read_text())

    def test_when_it_fails_the_rest_is_copied_and_the_drive_keeps_its_copy(self):
        self.go()
        self.fail = "dropbox: no encryption password"
        write(self.archive / "2022" / "new.jpg", b"new")
        shutil.rmtree(self.repo)
        with self.assertRaises(RunFailed) as caught:
            self.go(now=NOW + timedelta(days=1))
        self.assertIn("no encryption password", str(caught.exception))
        self.assertEqual((self.base / "archive" / "2022" / "new.jpg").read_bytes(), b"new")
        self.assertTrue((self.base / "dropbox" / "config").exists())

    def test_a_refused_drive_makes_no_encrypted_copy(self):
        (self.base / ".initialized").unlink()
        with self.assertRaises(RunFailed):
            self.go()
        self.assertFalse(self.repo.exists())

    def test_its_name_may_not_overlap_a_section(self):
        with self.assertRaises(ValueError):
            dataclasses.replace(self.cfg, vaults=(dataclasses.replace(self.vault, name="archive"),))


class NotifierTest(RunCase):
    def notifier(self):
        self.alerts = []
        with mock.patch.object(runmod, "desktop_notifier", lambda user: lambda *a: self.notices.append(a)):
            send = runmod.notifier(self.cfg)
        patcher = mock.patch.object(runmod, "send_alert", lambda cfg, heading: self.alerts.append(heading))
        patcher.start()
        self.addCleanup(patcher.stop)
        return send

    def test_a_failure_is_told_on_the_desktop_and_no_email_goes_out_yet(self):
        """It may be mended within the hour; the daily reminder sends out what still stands."""
        self.notifier()("Portable: backup FAILED", "archive/x.jpg is damaged", True)
        self.assertEqual(self.notices, [("Portable: backup FAILED", "archive/x.jpg is damaged", True)])
        self.assertEqual(self.alerts, [])

    def test_a_failure_that_cannot_be_recorded_is_sent_at_once(self):
        """The reminder would never learn of it."""
        self.notifier()
        shutil.rmtree(self.archive)

        def full(*args):
            raise OSError(28, "No space left on device")
        with mock.patch.object(runmod, "save_state", full), self.assertRaises(RunFailed):
            self.go()
        self.assertEqual(self.alerts, ["Portable: backup FAILED"])


class ConfigTest(RunCase):
    def test_overlapping_section_names_are_rejected(self):
        for names in (("immich", "immich/library"), ("a", "a"), (".history",), ("x/../y",), ("SHA256SUMS",)):
            with self.assertRaises(ValueError, msg=names):
                dataclasses.replace(self.cfg, sections=tuple(Section(n, self.archive) for n in names))

    def test_config_from_json(self):
        path = self.tmp / "config.json"
        path.write_text(json.dumps({
            "sections": [
                {"name": "archive", "source": "/mnt/data/artem/Pictures/archive"},
                {"name": "immich/db/nightly", "source": "/x/backups", "require": [".immich"]},
                {"name": "Dropbox", "source": "/home/artem/Dropbox", "excludes": [".stfolder"],
                 "optional": True},
            ],
            "drives": {"portable": "EAA4F316A4F2E44B"},
            "state_dir": "/var/lib/photo-backup",
            "mount_root": "/run/photo-backup",
            "notify_user": "artem", "guide": "/nix/store/x/RESTORE.md",
            "alert_repo": "someone/dotfiles",
            "encrypted": [{"name": "papers", "source": "/home/artem/Papers", "excludes": [".stversions"],
                           "password_file": "/etc/photo-backup/password", "require": [".stfolder"]}],
            "db": {"dump_command": ["pg_dump", "immich"], "version_command": ["psql", "-Atc", "x"],
                   "immich_version_url": "http://localhost:2283/api/server/version",
                   "nightly_dir": "/x/backups"},
        }))
        cfg = Config.from_json(path)
        self.assertEqual(cfg.sections[1], Section("immich/db/nightly", Path("/x/backups"),
                                                  require=(".immich",)))
        self.assertEqual(cfg.sections[2].excludes, (".stfolder",))
        self.assertTrue(cfg.sections[2].optional)
        self.assertEqual(cfg.db.keep, 3)
        self.assertEqual(cfg.space_margin, 1 << 30)
        self.assertEqual(cfg.guide, Path("/nix/store/x/RESTORE.md"))
        self.assertEqual(cfg.db.dump_command, ("pg_dump", "immich"))
        self.assertEqual([s.name for s in cfg.all_sections][-2:], ["immich/db/fresh", "papers"])
        self.assertEqual(cfg.all_sections[-2].source, Path("/var/lib/photo-backup/fresh"))
        self.assertEqual(cfg.all_sections[-1].source, Path("/var/lib/photo-backup/encrypted/papers"))
        self.assertEqual(cfg.vaults, (vault.Vault(
            "papers", Path("/home/artem/Papers"), Path("/etc/photo-backup/password"),
            excludes=(".stversions",), require=(".stfolder",)),))
        self.assertEqual((cfg.alert.repo, cfg.alert.user), ("someone/dotfiles", "artem"))


    def test_unknown_setting_in_a_section_is_rejected(self):
        path = self.tmp / "config.json"
        path.write_text(json.dumps({
            "sections": [{"name": "archive", "source": "/a", "histroy": False}],
            "drives": {}, "state_dir": "/s", "mount_root": "/m"}))
        with self.assertRaises(ValueError) as caught:
            Config.from_json(path)
        self.assertIn("histroy", str(caught.exception))


class DumpTest(RunCase):
    def with_db(self, *command):
        self.cfg = dataclasses.replace(self.cfg, db=DbConfig(
            dump_command=command, version_command=("echo", "15.20"),
            immich_version_url=None, nightly_dir=self.dumps))

    def test_fresh_dump_is_made_checked_and_copied(self):
        self.with_db("sh", "-c", "echo 'SELECT 1;'")
        report = self.go()
        name = "immich-db-backup-20261227T120000-v3.4.3-pg15.20.sql.gz"
        copy = self.base / "immich" / "db" / "fresh" / name
        self.assertEqual(gzip.decompress(copy.read_bytes()), b"SELECT 1;\n")
        self.assertIn(f"immich/db/fresh/{name}", report.copied)
        self.assertIn(f"  immich/db/fresh/{name}\n", (self.base / "SHA256SUMS").read_text())

    def test_only_three_fresh_dumps_are_kept_and_the_older_go_to_history(self):
        self.with_db("sh", "-c", "echo 'SELECT 1;'")
        for day in range(4):
            self.go(now=NOW + timedelta(days=day))
        fresh = self.base / "immich" / "db" / "fresh"
        self.assertEqual(sorted(p.name[17:25] for p in fresh.iterdir()),
                         ["20261228", "20261229", "20261230"])
        last = (NOW + timedelta(days=3)).strftime("%Y-%m-%d_%H%M%S")
        self.assertEqual([p.name[17:25] for p in (self.base / ".history" / last / "immich" / "db" / "fresh").iterdir()],
                         ["20261227"])

    def test_failed_dump_leaves_the_fresh_dumps_on_the_drive_alone(self):
        import shutil
        self.with_db("sh", "-c", "echo 'SELECT 1;'")
        self.go(now=NOW - timedelta(days=1))
        fresh = self.base / "immich" / "db" / "fresh"
        before = tree(fresh)
        shutil.rmtree(self.cfg.state_dir / "fresh")   # the system disk was replaced, say
        self.with_db("sh", "-c", "exit 3")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("database dump", str(caught.exception))
        self.assertEqual(tree(fresh), before)
        self.assertFalse((self.base / ".history").exists())

    def test_failed_dump_fails_the_run_after_copying_the_rest(self):
        self.with_db("sh", "-c", "echo partial; exit 3")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("database dump", str(caught.exception))
        self.assertEqual(tree(self.base / "archive"), tree(self.archive))
        self.assertEqual(list((self.cfg.state_dir / "fresh").iterdir()), [])
        self.assertFalse((self.base / ".run-in-progress").exists())
        state = self.state()
        self.assertEqual((state["result"], state["last_success"]), ("failed", None))
        self.assertEqual(state["last_full_verify"], NOW.isoformat())
        self.assertTrue(self.notices[-1][2])

    def test_empty_dump_counts_as_failed(self):
        self.with_db("true")
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("database dump", str(caught.exception))


class ReminderTest(RunCase):
    def test_reminder_names_drive_older_than_90_days(self):
        cfg = Config(self.cfg.sections, {"portable": "A", "plus": "B", "never": "C"},
                     self.cfg.state_dir, self.cfg.mount_root, None, None)
        self.cfg.state_dir.mkdir(parents=True)
        for name, age in (("portable", 90), ("plus", 91)):
            (cfg.state_dir / f"{name}.json").write_text(json.dumps(
                {"last_success": (NOW - timedelta(days=age)).isoformat()}))
        self.assertEqual(stale_drives(cfg, NOW), {"plus": 91, "never": None})


class WhoTakesWhatTest(RunCase):
    """Each drive takes its own sections, and of a shared folder its own parts."""

    def setUp(self):
        super().setUp()
        self.library = self.tmp / "server" / "library"
        write(self.library / ".immich", b"")
        write(self.library / "artem" / "2026" / "a.jpg", b"his photo")
        write(self.library / "julia" / "2026" / "j.jpg", b"her photo")
        self.hers = self.tmp / "server" / "julia-archive"
        write(self.hers / "2019" / "old.jpg", b"her archive")
        self.cfg = self.split(julia=("toshiba",))
        self.her_drive = DirDrive("toshiba", self.tmp / "her-drive")
        self.her_base = self.her_drive.root / BACKUP_DIR
        write(self.her_base / ".initialized", b"")

    def split(self, julia, archive=("portable",)):
        return dataclasses.replace(
            self.cfg,
            sections=(
                Section("archive", self.archive, drives=archive),
                Section("immich/db/nightly", self.dumps, require=(".immich",)),
                Section("immich/library", self.library, require=(".immich",),
                        only_on={"artem": ("portable",), "julia": julia}),
                Section("julia-archive", self.hers, drives=("toshiba",)),
            ),
            drives={"portable": "EAA4F316A4F2E44B", "toshiba": "BC9288309287ECE8"})

    def go_hers(self, **kw):
        kw.setdefault("now", NOW)
        return run(self.cfg, self.her_drive, notify=lambda *a: self.notices.append(a), **kw)

    def test_a_drive_takes_its_sections_and_its_parts_of_a_shared_one(self):
        self.go()
        self.go_hers()
        self.assertEqual(sorted(p.name for p in self.base.iterdir() if p.is_dir()),
                         ["archive", "immich"])
        self.assertEqual(sorted(tree(self.base / "immich" / "library")),
                         [".immich", "artem/2026/a.jpg"])
        self.assertEqual(sorted(p.name for p in self.her_base.iterdir() if p.is_dir()),
                         ["immich", "julia-archive"])
        self.assertEqual(sorted(tree(self.her_base / "immich" / "library")),
                         [".immich", "julia/2026/j.jpg"])
        self.assertEqual(tree(self.her_base / "immich" / "db" / "nightly"), tree(self.dumps))
        self.assertEqual(tree(self.her_base / "julia-archive"), tree(self.hers))

    def test_a_part_that_no_drive_was_named_for_goes_to_every_drive(self):
        write(self.library / "kid" / "2026" / "k.jpg", b"a new account")
        self.go()
        self.go_hers()
        for base in (self.base, self.her_base):
            self.assertEqual((base / "immich/library/kid/2026/k.jpg").read_bytes(), b"a new account")

    def test_sums_list_what_the_drive_took_and_they_check(self):
        self.go()
        self.go_hers()
        mine, hers = ((b / "SHA256SUMS").read_text() for b in (self.base, self.her_base))
        self.assertIn("  immich/library/artem/2026/a.jpg\n", mine)
        self.assertNotIn("julia", mine)
        self.assertIn("  immich/library/julia/2026/j.jpg\n", hers)
        self.assertIn("  julia-archive/2019/old.jpg\n", hers)
        self.assertNotIn("artem", hers)
        self.assertNotIn("  archive/", hers)
        for base in (self.base, self.her_base):
            done = subprocess.run(["sha256sum", "--check", "--quiet", "--strict", "SHA256SUMS"],
                                  cwd=base, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_what_went_to_the_other_drive_is_not_missed_on_this_one(self):
        self.go(now=NOW - timedelta(days=2))
        self.go_hers(now=NOW - timedelta(days=1))
        report = self.go()
        self.assertEqual(report.copied, [])
        self.assertEqual(self.state()["result"], "ok")
        self.assertFalse((self.base / "immich" / "library" / "julia").exists())

    def test_the_servers_checksums_cover_every_part_whichever_drive_ran(self):
        self.go()
        entries = Manifest.load(self.cfg.state_dir / "manifest.tsv").entries
        self.assertIn("immich/library/artem/2026/a.jpg", entries)
        self.assertIn("immich/library/julia/2026/j.jpg", entries)
        self.assertNotIn("julia-archive/2019/old.jpg", entries)  # not this drive's: left unread
        self.go_hers()
        entries = Manifest.load(self.cfg.state_dir / "manifest.tsv").entries
        self.assertIn("julia-archive/2019/old.jpg", entries)
        self.assertIn("archive/2022/a.jpg", entries)

    def test_a_part_the_drive_no_longer_takes_moves_to_its_history(self):
        self.cfg = self.split(julia=("portable", "toshiba"))
        self.go(now=NOW - timedelta(days=1))
        self.assertTrue((self.base / "immich/library/julia/2026/j.jpg").exists())
        self.cfg = self.split(julia=("toshiba",))
        report = self.go()
        self.assertFalse((self.base / "immich" / "library" / "julia").exists())
        self.assertEqual(tree(self.base / ".history" / RUN / "immich" / "library"),
                         {"julia/2026/j.jpg": b"her photo"})
        self.assertEqual(report.history_files, 1)
        self.assertNotIn("julia", (self.base / "SHA256SUMS").read_text())
        self.assertEqual((self.base / "immich/library/artem/2026/a.jpg").read_bytes(), b"his photo")

    def test_the_guard_stops_a_large_part_from_leaving_and_says_why(self):
        for i in range(1200):
            write(self.library / "julia" / "2025" / f"{i:04}.jpg", b"j")
        self.cfg = self.split(julia=("portable", "toshiba"))
        self.go(now=NOW - timedelta(days=1))
        self.cfg = self.split(julia=("toshiba",))
        before = tree(self.base)
        with self.assertRaises(RunFailed) as caught:
            self.go()
        self.assertIn("would delete 1,201", str(caught.exception))
        self.assertIn("this drive no longer takes julia", str(caught.exception))
        self.assertIn("--force immich/library", str(caught.exception))
        self.assertEqual(tree(self.base), before)
        self.go(force=("immich/library",))
        self.assertEqual(len(tree(self.base / ".history" / RUN / "immich" / "library" / "julia")), 1201)

    def test_a_section_the_drive_no_longer_takes_moves_to_its_history(self):
        self.cfg = self.split(julia=("toshiba",), archive=("portable", "toshiba"))
        self.go_hers(now=NOW - timedelta(days=1))
        self.assertTrue((self.her_base / "archive" / "2022" / "a.jpg").exists())
        self.cfg = self.split(julia=("toshiba",))
        report = self.go_hers()
        self.assertFalse((self.her_base / "archive").exists())
        self.assertEqual(tree(self.her_base / ".history" / RUN / "archive"), tree(self.archive))
        self.assertEqual(report.history_files, 2)
        self.assertNotIn("  archive/", (self.her_base / "SHA256SUMS").read_text())
        self.assertEqual(tree(self.her_base / "julia-archive"), tree(self.hers))

    def test_the_guard_stops_a_large_section_from_leaving(self):
        for i in range(1200):
            write(self.archive / "many" / f"{i:04}.jpg", b"m")
        self.cfg = self.split(julia=("toshiba",), archive=("portable", "toshiba"))
        self.go_hers(now=NOW - timedelta(days=1))
        self.cfg = self.split(julia=("toshiba",))
        before = tree(self.her_base)
        with self.assertRaises(RunFailed) as caught:
            self.go_hers()
        self.assertIn("archive: this drive no longer takes it", str(caught.exception))
        self.assertIn("1,202", str(caught.exception))
        self.assertIn("--force archive", str(caught.exception))
        self.assertEqual(tree(self.her_base), before)
        self.go_hers(force=("archive",))
        self.assertFalse((self.her_base / "archive").exists())

    def test_the_guard_counts_only_the_drives_own_part(self):
        # 5% of a large library that is mostly someone else's must not hide a loss here.
        for name in ("j2.jpg", "j3.jpg"):
            write(self.library / "julia" / "2026" / name, b"more of hers")
        with mock.patch.object(runmod, "guard", wraps=runmod.guard) as guard:
            self.go()
        counted = [call.args[1] for call in guard.call_args_list]
        self.assertEqual(counted[:3], [2, 2, 2])  # the library: .immich and artem's one photo
        self.assertNotIn(5, counted)

    def test_a_missing_folder_of_another_drives_section_does_not_stop_this_one(self):
        shutil.rmtree(self.hers)
        self.go()
        self.assertEqual(self.state()["result"], "ok")


class VaultDrivesTest(VaultSectionTest):
    def setUp(self):
        super().setUp()
        self.vault = dataclasses.replace(self.vault, drives=("portable",))
        self.cfg = dataclasses.replace(self.cfg, vaults=(self.vault,),
                                       drives={"portable": "A", "toshiba": "B"})
        self.other = DirDrive("toshiba", self.tmp / "other-drive")
        write(self.other.root / BACKUP_DIR / ".initialized", b"")

    def test_a_drive_it_is_not_for_gets_no_encrypted_copy_and_makes_none(self):
        report = run(self.cfg, self.other, now=NOW, notify=lambda *a: None)
        self.assertFalse((self.other.root / BACKUP_DIR / "dropbox").exists())
        self.assertFalse(self.repo.exists())
        self.assertNotIn("dropbox", (self.other.root / BACKUP_DIR / "SHA256SUMS").read_text())
        self.assertEqual(len(report.copied), 4)


class WhoTakesWhatConfigTest(RunCase):
    def config(self, **section):
        path = self.tmp / "config.json"
        path.write_text(json.dumps({
            "sections": [dict({"name": "library", "source": "/x/library"}, **section)],
            "encrypted": [{"name": "papers", "source": "/home/artem/Papers",
                           "password_file": "/etc/p", "drives": ["portable"]}],
            "drives": {"portable": "A", "toshiba": "B"},
            "state_dir": "/s", "mount_root": "/m"}))
        return Config.from_json(path)

    def test_drives_and_parts_are_read(self):
        cfg = self.config(drives=["toshiba"], only_on={"julia": ["toshiba"]})
        self.assertEqual(cfg.sections[0].drives, ("toshiba",))
        self.assertEqual(cfg.sections[0].only_on, {"julia": ("toshiba",)})
        self.assertEqual(cfg.vaults[0].drives, ("portable",))
        self.assertEqual([s.name for s in cfg.sections_for("toshiba")], ["library"])
        self.assertEqual([s.name for s in cfg.sections_for("portable")], [])
        self.assertEqual([v.name for v in cfg.vaults_for("portable")], ["papers"])
        self.assertEqual(cfg.vaults_for("toshiba"), ())

    def test_without_them_every_drive_takes_everything(self):
        cfg = self.config()
        self.assertIsNone(cfg.sections[0].drives)
        self.assertEqual([s.name for s in cfg.sections_for("portable")], ["library"])
        self.assertEqual(cfg.skipped("portable", cfg.sections[0]), ())

    def test_the_parts_a_drive_skips(self):
        cfg = self.config(only_on={"julia": ["toshiba"], "artem": ["portable"]})
        self.assertEqual(cfg.skipped("portable", cfg.sections[0]), ("julia",))
        self.assertEqual(cfg.skipped("toshiba", cfg.sections[0]), ("artem",))

    def test_a_drive_that_does_not_exist_is_rejected(self):
        for section in ({"drives": ["portabel"]}, {"only_on": {"julia": ["portabel"]}}):
            with self.assertRaises(ValueError, msg=section) as caught:
                self.config(**section)
            self.assertIn("portabel", str(caught.exception))

    def test_a_section_or_part_for_no_drive_is_rejected(self):
        for section in ({"drives": []}, {"only_on": {"julia": []}}):
            with self.assertRaises(ValueError, msg=section):
                self.config(**section)

    def test_a_part_is_a_name_at_the_top_of_the_folder(self):
        for name in ("julia/2026", "", ".", ".."):
            with self.assertRaises(ValueError, msg=name):
                self.config(only_on={name: ["toshiba"]})


if __name__ == "__main__":
    unittest.main()
