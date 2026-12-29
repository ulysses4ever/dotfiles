import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import vault
from vault import Vault, VaultFailed

NEED = os.environ.get("PHOTO_BACKUP_NEED_RESTIC")
LONG = "д" * 123 + "x"  # 247 bytes, the longest name in the real folder


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def restore(repo: Path, password_file: Path, target: Path, snapshot: str = "latest") -> Path:
    subprocess.run(["restic", "--no-cache", "--quiet", "-r", str(repo), "-p", str(password_file),
                    "--no-lock", "restore", snapshot, "--target", str(target)],
                   check=True, capture_output=True)
    return target


def snapshots(repo: Path) -> list[str]:
    return sorted(p.name for p in (repo / "snapshots").iterdir())


@unittest.skipUnless(NEED or shutil.which("restic"), "no restic here")
class VaultTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.source = self.tmp / "Dropbox"
        (self.source / "Notes").mkdir(parents=True)
        (self.source / ".stfolder").mkdir()
        (self.source / "secret-list.txt").write_text("hunter2 hunter2")
        (self.source / "Notes" / LONG).write_text("long name")
        self.password = self.tmp / "password"
        self.password.write_text("correct-horse\n")
        self.repo = self.tmp / "repo"
        self.vault = Vault("dropbox", self.source, self.password,
                           excludes=(".stversions",), require=(".stfolder",))

    def test_what_goes_in_comes_out_with_the_password(self):
        os.symlink("/nowhere/at/all", self.source / "link")
        vault.update(self.vault, self.repo)
        out = restore(self.repo, self.password, self.tmp / "out")
        self.assertEqual(tree(out / "Dropbox"), tree(self.source))
        self.assertEqual(os.readlink(out / "Dropbox" / "link"), "/nowhere/at/all")

    def test_neither_names_nor_contents_can_be_read_in_the_repository(self):
        vault.update(self.vault, self.repo)
        for name, data in tree(self.repo).items():
            for plain in ("secret-list", "hunter2", "Dropbox", "Notes"):
                self.assertNotIn(plain, name)
                self.assertNotIn(plain.encode(), data)

    def test_an_unchanged_folder_changes_nothing(self):
        vault.update(self.vault, self.repo)
        before = tree(self.repo)
        vault.update(self.vault, self.repo)
        self.assertEqual(tree(self.repo), before)

    def test_an_earlier_version_stays_available(self):
        vault.update(self.vault, self.repo)
        first = snapshots(self.repo)
        (self.source / "secret-list.txt").write_text("changed")
        vault.update(self.vault, self.repo)
        self.assertEqual(len(snapshots(self.repo)), 2)
        old = restore(self.repo, self.password, self.tmp / "old", first[0])
        self.assertEqual((old / "Dropbox" / "secret-list.txt").read_text(), "hunter2 hunter2")

    def test_excluded_names_stay_out(self):
        (self.source / ".stversions").mkdir()
        (self.source / ".stversions" / "old").write_text("old")
        vault.update(self.vault, self.repo)
        out = restore(self.repo, self.password, self.tmp / "out")
        self.assertFalse((out / "Dropbox" / ".stversions").exists())
        self.assertTrue((out / "Dropbox" / "secret-list.txt").exists())

    def test_without_a_password_file_nothing_is_made(self):
        self.password.unlink()
        with self.assertRaises(VaultFailed) as caught:
            vault.update(self.vault, self.repo)
        self.assertIn(str(self.password), str(caught.exception))
        self.assertFalse(self.repo.exists())

    def test_an_empty_password_file_is_refused(self):
        self.password.write_text("\n")
        with self.assertRaises(VaultFailed):
            vault.update(self.vault, self.repo)
        self.assertFalse(self.repo.exists())

    def test_a_folder_that_is_not_the_real_one_is_refused(self):
        vault.update(self.vault, self.repo)
        before = tree(self.repo)
        shutil.rmtree(self.source / ".stfolder")
        with self.assertRaises(VaultFailed) as caught:
            vault.update(self.vault, self.repo)
        self.assertIn(".stfolder", str(caught.exception))
        self.assertEqual(tree(self.repo), before)

    def test_another_password_does_not_start_a_new_repository(self):
        vault.update(self.vault, self.repo)
        before = tree(self.repo)
        self.password.write_text("another\n")
        with self.assertRaises(VaultFailed):
            vault.update(self.vault, self.repo)
        self.assertEqual(tree(self.repo), before)

    def test_check_passes_a_good_repository_and_finds_a_damaged_one(self):
        # Big enough that the largest pack is this file's contents, which only
        # a check that reads everything looks at.
        (self.source / "scan.pdf").write_bytes(os.urandom(300_000))
        vault.update(self.vault, self.repo)
        self.assertIsNone(vault.check(self.vault, self.repo))
        pack = max((p for p in (self.repo / "data").rglob("*") if p.is_file()),
                   key=lambda p: p.stat().st_size)
        data = bytearray(pack.read_bytes())
        data[len(data) // 2] ^= 0xFF
        os.chmod(pack, 0o600)
        pack.write_bytes(bytes(data))
        self.assertIn("dropbox", vault.check(self.vault, self.repo))

    def test_check_says_when_there_is_no_repository(self):
        self.assertIn("dropbox", vault.check(self.vault, self.repo))


if __name__ == "__main__":
    unittest.main()
