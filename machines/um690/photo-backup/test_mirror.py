import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from mirror import (Changes, RsyncFailed, empty_out, guard, parse_itemized, prune_history,
                    run_rsync)


def write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()
    }


class ParseTest(unittest.TestCase):
    def test_parse_itemized(self):
        changes = parse_itemized(
            "*deleting  |sub/big.bin\n"
            "*deleting  |sub/\n"
            "*deleting  |trailing dot.\n"
            ".d..t......|./\n"
            ">f..t......|Case.jpg\n"
            ">f.st......|plain.txt\n"
            "cd+++++++++|sub2/\n"
            ">f+++++++++|sub2/big.bin\n"
        )
        self.assertEqual(changes.deleted, ["sub/big.bin", "trailing dot."])
        self.assertEqual(changes.overwritten, ["Case.jpg", "plain.txt"])
        self.assertEqual(changes.new, ["sub2/big.bin"])

    def test_parse_itemized_decodes_rsync_escapes_and_keeps_bars_in_names(self):
        changes = parse_itemized(">f+++++++++|\\#320\\#244 a|b.jpg\ncL+++++++++|link\n")
        self.assertEqual(changes.new, ["Ф a|b.jpg"])

    def test_parse_itemized_keeps_unicode_line_separators_in_names(self):
        changes = parse_itemized(">f+++++++++|a\u2028b.jpg\n>f+++++++++|c\u0085d.jpg\n")
        self.assertEqual(changes.new, ["a\u2028b.jpg", "c\u0085d.jpg"])

    def test_guard_limits(self):
        def changes(n):
            return Changes(new=[], overwritten=["o"], deleted=["d"] * (n - 1))
        self.assertIsNone(guard(changes(1000), 100_000))
        self.assertIsNone(guard(changes(5000), 100_000))
        self.assertIn("5,001", guard(Changes([], [], ["d"] * 5001), 100_000))
        message = guard(changes(1001), 10_000)
        self.assertIn("1,000", message)
        self.assertIn("10,000", message)
        self.assertIsNone(guard(Changes(new=["n"] * 50_000, overwritten=[], deleted=[]), 10))


class RsyncTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.src = self.tmp / "src"
        self.dst = self.tmp / "drive" / "um690-backup" / "archive"
        self.hist = self.tmp / "drive" / "um690-backup" / ".history" / "2026-12-27_120000" / "archive"
        write(self.src / "keep.jpg", b"keep")
        write(self.src / "2022" / "change.jpg", b"old")
        write(self.src / "2022" / "Снимок от 19:20:21.png", b"gone soon")

    def test_run_rsync_moves_changed_and_deleted_into_backup_dir(self):
        first = run_rsync(self.src, self.dst, self.hist, (), dry_run=False)
        self.assertEqual(sorted(first.new), ["2022/change.jpg", "2022/Снимок от 19:20:21.png", "keep.jpg"])
        self.assertFalse(self.hist.exists())
        write(self.src / "2022" / "change.jpg", b"new and longer")
        (self.src / "2022" / "Снимок от 19:20:21.png").unlink()
        second = run_rsync(self.src, self.dst, self.hist, (), dry_run=False)
        self.assertEqual(second.overwritten, ["2022/change.jpg"])
        self.assertEqual(second.deleted, ["2022/Снимок от 19:20:21.png"])
        self.assertEqual(tree(self.dst), tree(self.src))
        self.assertEqual(
            tree(self.hist),
            {"2022/change.jpg": b"old", "2022/Снимок от 19:20:21.png": b"gone soon"},
        )

    def test_run_rsync_without_backup_dir_just_deletes(self):
        run_rsync(self.src, self.dst, None, (), dry_run=False)
        (self.src / "keep.jpg").unlink()
        changes = run_rsync(self.src, self.dst, None, (), dry_run=False)
        self.assertEqual(changes.deleted, ["keep.jpg"])
        self.assertEqual(tree(self.dst), tree(self.src))
        self.assertFalse((self.tmp / "drive" / "um690-backup" / ".history").exists())

    def test_run_rsync_copies_link_target_and_skips_excluded(self):
        write(self.tmp / "outside" / "shot.png", b"png")
        os.symlink(self.tmp / "outside", self.src / "screens")
        os.symlink("/nonexistent/girls", self.src / "g [1]")
        write(self.src / ".stfolder" / "empty.txt")
        write(self.src / "2022" / ".stfolder" / "kept.txt")
        changes = run_rsync(self.src, self.dst, self.hist, (".stfolder", "g [1]"), dry_run=False)
        self.assertIn("screens/shot.png", changes.new)
        self.assertEqual((self.dst / "screens" / "shot.png").read_bytes(), b"png")
        self.assertFalse((self.dst / "screens").is_symlink())
        self.assertFalse((self.dst / ".stfolder").exists())
        self.assertTrue((self.dst / "2022" / ".stfolder" / "kept.txt").exists())
        self.assertFalse(os.path.lexists(self.dst / "g [1]"))

    def test_excluded_names_with_backslashes_and_wildcards(self):
        names = ("back\\slash", "star*back\\slash", "q?mark", "br[ack]et", "plain name")
        for name in names:
            os.symlink("/nonexistent/x", self.src / name)
        changes = run_rsync(self.src, self.dst, self.hist, names, dry_run=False)
        self.assertEqual(len(changes.new), 3)
        for name in names:
            self.assertFalse(os.path.lexists(self.dst / name), name)

    def test_a_skipped_name_is_not_copied_and_the_drives_copy_of_it_goes_to_history(self):
        write(self.src / "julia" / "2026" / "j.jpg", b"hers")
        write(self.src / "sub" / "julia" / "kept.jpg", b"not at the top")
        run_rsync(self.src, self.dst, self.hist, (), dry_run=False)
        dry = run_rsync(self.src, self.dst, self.hist, (), dry_run=True, skip=("julia",))
        self.assertEqual((dry.deleted, dry.new, dry.overwritten), (["julia/2026/j.jpg"], [], []))
        self.assertTrue((self.dst / "julia" / "2026" / "j.jpg").exists())
        changes = run_rsync(self.src, self.dst, self.hist, (), dry_run=False, skip=("julia",))
        self.assertEqual(changes.deleted, ["julia/2026/j.jpg"])
        self.assertFalse((self.dst / "julia").exists())
        self.assertEqual(tree(self.hist), {"julia/2026/j.jpg": b"hers"})
        self.assertTrue((self.dst / "sub" / "julia" / "kept.jpg").exists())
        again = run_rsync(self.src, self.dst, self.hist, (), dry_run=False, skip=("julia",))
        self.assertEqual((again.deleted, again.new), ([], []))

    def test_a_skipped_name_is_never_copied(self):
        write(self.src / "julia" / "2026" / "j.jpg", b"hers")
        changes = run_rsync(self.src, self.dst, self.hist, (), dry_run=False, skip=("julia",))
        self.assertEqual(len(changes.new), 3)
        self.assertFalse((self.dst / "julia").exists())

    def test_an_excluded_name_stays_on_the_drive_unlike_a_skipped_one(self):
        write(self.src / ".stfolder" / "mark", b"m")
        run_rsync(self.src, self.dst, self.hist, (), dry_run=False)
        changes = run_rsync(self.src, self.dst, self.hist, (".stfolder",), dry_run=False)
        self.assertEqual(changes.deleted, [])
        self.assertTrue((self.dst / ".stfolder" / "mark").exists())

    def test_skipped_names_with_backslashes_wildcards_and_spaces(self):
        names = ("back\\slash", "star*back\\slash", "q?mark", "br[ack]et", "plain name", " edge ")
        for name in names:
            write(self.src / name / "f.jpg", b"f")
        write(self.src / "starXback\\slash" / "f.jpg", b"not named")
        run_rsync(self.src, self.dst, self.hist, (), dry_run=False)
        changes = run_rsync(self.src, self.dst, self.hist, (), dry_run=False, skip=names)
        self.assertEqual(sorted(changes.deleted), sorted(f"{name}/f.jpg" for name in names))
        for name in names:
            self.assertFalse((self.dst / name).exists(), name)
        self.assertTrue((self.dst / "starXback\\slash" / "f.jpg").exists())

    def test_empty_out_moves_a_whole_folder_into_history(self):
        run_rsync(self.src, self.dst, self.hist, (), dry_run=False)
        dry = empty_out(self.dst, self.hist, dry_run=True)
        self.assertEqual(sorted(dry.deleted), sorted(tree(self.src)))
        self.assertEqual(tree(self.dst), tree(self.src))
        self.assertFalse(self.hist.exists())
        done = empty_out(self.dst, self.hist, dry_run=False)
        self.assertEqual(sorted(done.deleted), sorted(tree(self.src)))
        self.assertFalse(self.dst.exists())
        self.assertEqual(tree(self.hist), tree(self.src))

    def test_empty_out_of_a_folder_that_is_not_there_does_nothing(self):
        for dry_run in (True, False):
            self.assertEqual(empty_out(self.dst, self.hist, dry_run=dry_run), Changes())
        self.assertFalse((self.tmp / "drive").exists())

    def test_dry_run_changes_nothing(self):
        fresh = run_rsync(self.src, self.dst, self.hist, (), dry_run=True)
        self.assertEqual(len(fresh.new), 3)
        self.assertFalse((self.tmp / "drive").exists())
        run_rsync(self.src, self.dst, self.hist, (), dry_run=False)
        before = tree(self.dst)
        (self.src / "keep.jpg").unlink()
        write(self.src / "2022" / "change.jpg", b"new and longer")
        dry = run_rsync(self.src, self.dst, self.hist, (), dry_run=True)
        self.assertEqual((dry.deleted, dry.overwritten), (["keep.jpg"], ["2022/change.jpg"]))
        self.assertEqual(tree(self.dst), before)
        self.assertFalse(self.hist.exists())

    def test_run_rsync_raises_when_source_is_missing(self):
        with self.assertRaises(RsyncFailed) as caught:
            run_rsync(self.tmp / "nowhere", self.dst, self.hist, (), dry_run=False)
        self.assertNotEqual(caught.exception.returncode, 0)


class PruneTest(unittest.TestCase):
    def test_prune_history_keeps_recent_and_unknown_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = Path(tmp) / ".history"
            for name in ("2026-09-01_033000", "2026-09-29_033000", "2026-12-26_033000", "keep-me", "2026-01-01"):
                write(history / name / "archive" / "x.jpg")
            write(history / "2026-01-01_000000.txt")
            removed = prune_history(history, datetime(2026, 12, 27, 12, 0, 0))
            self.assertEqual([p.name for p in removed], ["2026-09-01_033000"])
            self.assertEqual(
                sorted(p.name for p in history.iterdir()),
                ["2026-01-01", "2026-01-01_000000.txt", "2026-09-29_033000", "2026-12-26_033000", "keep-me"],
            )
            self.assertEqual(prune_history(Path(tmp) / "absent", datetime(2026, 12, 27)), [])


if __name__ == "__main__":
    unittest.main()
