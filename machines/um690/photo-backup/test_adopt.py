import dataclasses
import io
import os
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from adopt import Left, adopt, cmd_adopt
from drive import DirDrive
from manifest import Manifest
from mirror import run_rsync
from run import BACKUP_DIR, Config, Section


def write(path: Path, data: bytes = b"x", mtime: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class AdoptCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.server = self.tmp / "server" / "archive"
        self.drive = self.tmp / "drive"
        self.old = self.drive / "Personal" / "Photos"
        self.mirror = self.drive / BACKUP_DIR / "archive"

    def adopt(self, dry_run=False, roots=None):
        return adopt(self.server, self.mirror, roots or [self.old], dry_run=dry_run)


class AdoptTest(AdoptCase):
    def test_moves_identical_file_and_sets_mtime(self):
        write(self.server / "2019" / "trip" / "a.jpg", b"photo a", mtime=1_600_000_000)
        write(self.old / "Europe" / "a.jpg", b"photo a", mtime=1_700_000_000)
        result = self.adopt()
        self.assertEqual(result.moved, [("Personal/Photos/Europe/a.jpg", "2019/trip/a.jpg")])
        self.assertEqual((result.moved_bytes, result.missing, result.already), (7, 0, 0))
        target = self.mirror / "2019" / "trip" / "a.jpg"
        self.assertEqual(target.read_bytes(), b"photo a")
        self.assertEqual(target.stat().st_mtime_ns, (self.server / "2019" / "trip" / "a.jpg").stat().st_mtime_ns)
        self.assertFalse((self.old / "Europe" / "a.jpg").exists())

    def test_every_move_is_recorded_with_the_old_date_before_it_is_made(self):
        write(self.server / "2019" / "trip" / "a.jpg", b"photo a", mtime=1_600_000_000)
        old = write(self.old / "Europe" / "a.jpg", b"photo a", mtime=1_700_000_000)
        seen = []

        def on_move(old_path, new_path, old_mtime_ns):
            seen.append((old_path, new_path, old_mtime_ns, old.exists()))

        result = adopt(self.server, self.mirror, [self.old], dry_run=False, on_move=on_move)
        record = ("Personal/Photos/Europe/a.jpg", "2019/trip/a.jpg", 1_700_000_000 * 10**9)
        self.assertEqual(seen, [record + (True,)])
        self.assertEqual(result.log, [record])

    def test_dry_run_records_nothing(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.old / "a.jpg", b"photo a")
        seen = []
        adopt(self.server, self.mirror, [self.old], dry_run=True, on_move=lambda *a: seen.append(a))
        self.assertEqual(seen, [])

    def test_reports_what_stays_behind_in_each_folder(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.server / "twin.jpg", b"A" * 10)
        write(self.old / "a.jpg", b"photo a")
        write(self.old / "twin.jpg", b"B" * 10)            # a server file's name and size
        write(self.old / "only-here.jpg", b"precious!")
        other = self.drive / "Backups"
        write(other / "x" / "notes.txt", b"mine")
        for dry_run in (True, False):
            result = adopt(self.server, self.mirror, [self.old, other], dry_run=dry_run)
            self.assertEqual(result.left, [
                Left("Personal/Photos", files=2, bytes=19, only_here=1, only_here_bytes=9),
                Left("Backups", files=1, bytes=4, only_here=1, only_here_bytes=4),
            ])
            self.assertEqual(result.left_paths, [
                ("Backups/x/notes.txt", True),
                ("Personal/Photos/only-here.jpg", True),
                ("Personal/Photos/twin.jpg", False),
            ])

    def test_same_name_and_size_but_other_contents_stays(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.old / "a.jpg", b"photo X")
        result = self.adopt()
        self.assertEqual(result.moved, [])
        self.assertEqual(result.different, ["Personal/Photos/a.jpg"])
        self.assertEqual((result.missing, result.missing_bytes), (1, 7))
        self.assertEqual((self.old / "a.jpg").read_bytes(), b"photo X")
        self.assertFalse(self.mirror.exists())

    def test_picks_the_matching_one_of_two_candidates(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.old / "1" / "a.jpg", b"photo X")
        write(self.old / "2" / "a.jpg", b"photo a")
        result = self.adopt()
        self.assertEqual(result.moved, [("Personal/Photos/2/a.jpg", "a.jpg")])
        self.assertEqual(result.different, ["Personal/Photos/1/a.jpg"])
        self.assertTrue((self.old / "1" / "a.jpg").exists())

    def test_one_drive_file_serves_one_server_file(self):
        write(self.server / "x" / "a.jpg", b"photo a")
        write(self.server / "y" / "a.jpg", b"photo a")
        write(self.old / "a.jpg", b"photo a")
        result = self.adopt()
        self.assertEqual(len(result.moved), 1)
        self.assertEqual(result.missing, 1)
        self.assertEqual(result.different, [])

    def test_file_already_in_mirror_is_skipped(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.mirror / "a.jpg", b"photo a")
        write(self.old / "a.jpg", b"photo a")
        result = self.adopt()
        self.assertEqual((result.already, result.moved), (1, []))
        self.assertTrue((self.old / "a.jpg").exists())

    def test_files_only_on_the_drive_are_left_alone(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.old / "a.jpg", b"photo a")
        write(self.old / "only-here.jpg", b"precious")
        write(self.old / "sub" / "a.jpg", b"same name, other size")
        self.adopt()
        self.assertEqual(tree(self.old), {"only-here.jpg": b"precious",
                                          "sub/a.jpg": b"same name, other size"})

    def test_links_on_the_drive_are_not_followed(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.tmp / "elsewhere" / "a.jpg", b"photo a")
        self.old.mkdir(parents=True)
        os.symlink(self.tmp / "elsewhere", self.old / "link")
        os.symlink(self.tmp / "elsewhere" / "a.jpg", self.old / "a.jpg")
        result = self.adopt()
        self.assertEqual((result.moved, result.missing), ([], 1))
        self.assertTrue((self.tmp / "elsewhere" / "a.jpg").exists())

    def test_removes_only_dirs_it_emptied(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.server / "b.jpg", b"photo b")
        write(self.old / "emptied" / "deep" / "a.jpg", b"photo a")
        write(self.old / "kept" / "b.jpg", b"photo b")
        write(self.old / "kept" / "notes.txt", b"mine")
        (self.old / "was-empty").mkdir()
        result = self.adopt()
        self.assertEqual(result.emptied_dirs, ["Personal/Photos/emptied/deep", "Personal/Photos/emptied"])
        self.assertEqual(sorted(p.name for p in self.old.iterdir()), ["kept", "was-empty"])

    def test_search_root_itself_stays_when_emptied(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.old / "a.jpg", b"photo a")
        self.adopt()
        self.assertTrue(self.old.is_dir())

    def test_dry_run_changes_nothing(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.server / "b.jpg", b"photo b")
        write(self.old / "sub" / "a.jpg", b"photo a")
        before = tree(self.drive)
        result = self.adopt(dry_run=True)
        self.assertEqual(result.moved, [("Personal/Photos/sub/a.jpg", "a.jpg")])
        self.assertEqual((result.missing, result.missing_bytes), (1, 7))
        self.assertEqual(tree(self.drive), before)
        self.assertFalse(self.mirror.exists())

    def test_search_root_inside_the_backup_folder_is_refused(self):
        write(self.server / "a.jpg", b"photo a")
        write(self.mirror / "a.jpg", b"photo a")
        with self.assertRaises(ValueError):
            self.adopt(roots=[self.drive / BACKUP_DIR])
        with self.assertRaises(ValueError):
            self.adopt(roots=[self.drive / "no-such-folder"])
        (self.drive / "Personal").mkdir()
        with self.assertRaises(ValueError):
            self.adopt(roots=[self.drive / "Personal" / ".." / "um690-backup" / "archive"])
        with self.assertRaises(ValueError):
            self.adopt(roots=[self.tmp / "server"])     # not on the drive at all
        os.symlink(self.tmp / "server", self.drive / "link-out")
        with self.assertRaises(ValueError):
            self.adopt(roots=[self.drive / "link-out"])

    def test_after_adoption_rsync_dry_run_reports_no_overwrites(self):
        write(self.server / "2019" / "a.jpg", b"photo a", mtime=1_600_000_000)
        write(self.server / "2019" / "b.jpg", b"photo b", mtime=1_600_000_001)
        write(self.old / "a.jpg", b"photo a", mtime=1_700_000_000)
        self.adopt()
        changes = run_rsync(self.server, self.mirror, None, (), dry_run=True)
        self.assertEqual((changes.new, changes.overwritten, changes.deleted), (["2019/b.jpg"], [], []))


class CommandTest(AdoptCase):
    def setUp(self):
        super().setUp()
        write(self.server / "a.jpg", b"photo a")
        write(self.old / "a.jpg", b"photo a")
        self.cfg = Config(sections=(Section("archive", self.server),), drives={"portable": "X"},
                          state_dir=self.tmp / "state", mount_root=self.tmp / "run",
                          db=None, notify_user=None)
        self.dir_drive = DirDrive("portable", self.drive)

    def call(self, go, section="archive", roots=("Personal/Photos",)):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cmd_adopt(self.cfg, self.dir_drive, section, list(roots), go)
        return code, out.getvalue()

    def test_nothing_else_may_work_on_the_drive_meanwhile(self):
        # A run that is reading this drive back holds only the drive's own lock.
        import fcntl
        import adopt as adoptmod
        seen = []
        real = adoptmod.adopt

        def stand_in(*args, **kw):
            for name in ("portable.lock", "lock"):
                with open(self.cfg.mount_root / name, "w") as f:
                    try:
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        seen.append((name, "free"))
                    except BlockingIOError:
                        seen.append((name, "held"))
            return real(*args, **kw)

        with mock.patch.object(adoptmod, "adopt", stand_in):
            code, _ = self.call(go=True)
        self.assertEqual(code, 0)
        self.assertEqual(seen, [("portable.lock", "held"), ("lock", "held")])

    def test_without_go_reports_and_mounts_read_only(self):
        code, out = self.call(go=False)
        self.assertEqual(code, 0)
        self.assertIn("1 file", out)
        self.assertIn("--go", out)
        self.assertEqual(self.dir_drive.calls, ["mount-ro", "unmount"])
        self.assertTrue((self.old / "a.jpg").exists())
        self.assertFalse((self.drive / BACKUP_DIR / ".initialized").exists())

    def test_with_go_moves_records_and_does_not_yet_mark_the_drive_ready(self):
        write(self.old / "only-here.jpg", b"precious!")
        old_mtime_ns = (self.old / "a.jpg").stat().st_mtime_ns
        code, out = self.call(go=True)
        self.assertEqual(code, 0)
        self.assertEqual((self.mirror / "a.jpg").read_bytes(), b"photo a")
        self.assertFalse((self.drive / BACKUP_DIR / ".initialized").exists())
        self.assertFalse(self.dir_drive.mounted)
        saved = Manifest.load(self.cfg.state_dir / "manifest.tsv")
        self.assertEqual(saved.verify_tree(self.drive / BACKUP_DIR), [])
        for log in (self.cfg.state_dir / "portable.adopted.tsv", self.drive / BACKUP_DIR / "adopted.tsv"):
            fields = log.read_text().splitlines()[-1].split("\t")
            self.assertEqual(fields[1:4], ["archive", "Personal/Photos/a.jpg", "a.jpg"])
            self.assertEqual(int(fields[4]), old_mtime_ns)
        self.assertIn("Personal/Photos still holds 1 file (9 B)", out)
        self.assertIn("1 of them (9 B)", out)
        left = (self.cfg.state_dir / "portable.stayed-behind.txt").read_text()
        self.assertIn("only here\tPersonal/Photos/only-here.jpg\n", left)
        self.assertIn("adopt portable --go", out)

    def test_two_runs_add_to_the_record(self):
        write(self.server / "b.jpg", b"photo b")
        write(self.drive / "Other" / "b.jpg", b"photo b")
        self.call(go=True)
        self.call(go=True, roots=("Other",))
        lines = (self.drive / BACKUP_DIR / "adopted.tsv").read_text().splitlines()
        self.assertEqual([line.split("\t")[2] for line in lines if not line.startswith("#")],
                         ["Personal/Photos/a.jpg", "Other/b.jpg"])

    def test_go_without_a_section_marks_the_drive_ready(self):
        code, out = self.call(go=True, section=None, roots=())
        self.assertEqual(code, 0)
        self.assertTrue((self.drive / BACKUP_DIR / ".initialized").is_file())
        self.assertTrue((self.old / "a.jpg").exists())
        self.assertIn("ready", out)

    def test_without_go_and_without_a_section_does_nothing(self):
        code, out = self.call(go=False, section=None, roots=())
        self.assertEqual(code, 2)
        self.assertEqual(self.dir_drive.calls, [])

    def test_from_must_be_a_plain_path_on_the_drive(self):
        for bad in ("../x", "/etc", "Personal/../um690-backup/archive", ""):
            code, _ = self.call(go=True, roots=(bad,))
            self.assertEqual(code, 2, bad)
        self.assertEqual(self.dir_drive.calls, [])
        self.assertTrue((self.old / "a.jpg").exists())

    def test_section_whose_folder_is_not_the_real_one_is_refused(self):
        self.cfg = Config(sections=(Section("archive", self.server, require=(".marker",)),),
                          drives={"portable": "X"}, state_dir=self.tmp / "state",
                          mount_root=self.tmp / "run", db=None, notify_user=None)
        code, _ = self.call(go=True)
        self.assertEqual(code, 1)
        self.assertEqual(self.dir_drive.calls, [])
        self.assertFalse((self.cfg.state_dir / "manifest.tsv").exists())
        self.assertTrue((self.old / "a.jpg").exists())

    def test_a_section_that_is_not_this_drives_is_refused(self):
        self.cfg = dataclasses.replace(
            self.cfg, sections=(Section("archive", self.server, drives=("plus",)),),
            drives={"portable": "X", "plus": "Y"})
        code, _ = self.call(go=True)
        self.assertEqual(code, 2)
        self.assertTrue((self.old / "a.jpg").exists())
        self.assertEqual(self.dir_drive.calls, [])

    def test_a_part_that_is_not_this_drives_is_left_where_it_is(self):
        write(self.server / "julia" / "j.jpg", b"her photo")
        write(self.old / "j.jpg", b"her photo")
        self.cfg = dataclasses.replace(
            self.cfg, sections=(Section("archive", self.server, only_on={"julia": ("plus",)}),),
            drives={"portable": "X", "plus": "Y"})
        code, _ = self.call(go=True)
        self.assertEqual(code, 0)
        self.assertTrue((self.old / "j.jpg").exists())
        self.assertFalse((self.drive / BACKUP_DIR / "archive" / "julia").exists())
        self.assertTrue((self.drive / BACKUP_DIR / "archive" / "a.jpg").exists())

    def test_unknown_section_is_an_error(self):
        code, _ = self.call(go=True, section="nope")
        self.assertEqual(code, 2)
        self.assertEqual(self.dir_drive.calls, [])


if __name__ == "__main__":
    unittest.main()
