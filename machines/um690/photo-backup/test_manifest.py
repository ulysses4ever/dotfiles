import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import manifest
from manifest import BadName, LinkLoop, Manifest, dangling_links, walk


def write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "src"
        self.root.mkdir()


class WalkTest(Tmp):
    def test_walk_follows_link_out_of_root_and_skips_dangling(self):
        write(self.root / "a.jpg")
        write(self.tmp / "outside" / "shot.png", b"png")
        write(self.tmp / "outside" / "deep" / "more.png", b"png2")
        os.symlink(self.tmp / "outside", self.root / "screens")
        os.symlink(self.tmp / "outside" / "shot.png", self.root / "one.png")
        os.symlink("/nonexistent/girls", self.root / "g")
        os.symlink("a.jpg", self.root / "inside-link")
        found = {rel: path for rel, path in walk(self.root)}
        self.assertEqual(
            sorted(found),
            ["a.jpg", "one.png", "screens/deep/more.png", "screens/shot.png"],
        )
        self.assertEqual(found["screens/shot.png"].read_bytes(), b"png")
        self.assertEqual(dangling_links(self.root), ["g"])

    def test_walk_skips_top_level_excludes_only(self):
        write(self.root / ".stfolder" / "empty.txt")
        write(self.root / "docs" / ".stfolder" / "kept.txt")
        write(self.root / "docs" / "a.txt")
        rels = [rel for rel, _ in walk(self.root, excludes=(".stfolder",))]
        self.assertEqual(rels, ["docs/.stfolder/kept.txt", "docs/a.txt"])

    def test_walk_rejects_newline_in_name(self):
        write(self.root / "ok" / "bad\nname.jpg")
        with self.assertRaises(BadName) as caught:
            list(walk(self.root))
        self.assertEqual(caught.exception.path, "ok/bad\nname.jpg")

    def test_walk_rejects_name_that_is_not_utf8(self):
        os.makedirs(self.root / "d")
        with open(os.fsencode(self.root / "d") + b"/caf\xe9.jpg", "wb") as f:
            f.write(b"x")
        with self.assertRaises(BadName):
            list(walk(self.root))


class LinkTest(Tmp):
    def rsync_into(self, dst: Path) -> None:
        dead = dangling_links(self.root)
        done = subprocess.run(
            ["rsync", "-rtl", "--copy-unsafe-links", *[f"--exclude=/{d}" for d in dead],
             f"{self.root}/", f"{dst}/"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_walk_agrees_with_rsync_on_every_link_shape(self):
        outside = self.tmp / "outside"
        write(outside / "shot.png", b"shot")
        write(outside / "deep" / "more.png", b"more")
        os.symlink("shot.png", outside / "inner")            # relative, inside the followed folder
        os.symlink("../a.jpg", outside / "up")                # one level up from a followed folder
        write(self.root / "a.jpg", b"a")
        write(self.root / "sub" / "b.jpg", b"b")
        write(self.root / "sub" / "deeper" / "c.jpg", b"c")
        write(self.root / "other" / "o.jpg", b"o")
        (self.root / "other" / "x").mkdir()
        links = {
            "abs-file": str(outside / "shot.png"),
            "abs-dir": str(outside),
            "rel-out-file": "../outside/shot.png",
            "rel-out-dir": "../outside/deep",
            "sub/rel-in": "../a.jpg",
            "sub/rel-in-dot": "./b.jpg",
            "sub/rel-out": "../../outside/shot.png",
            "sub/deeper/rel-in-2": "../../a.jpg",
            "sub/deeper/rel-out-3": "../../../outside/shot.png",
            "dotdot-after-name": "sub/../a.jpg",              # unsafe since rsync 3.4
            "sub/dotdot-in-middle": "deeper/../b.jpg",        # unsafe since rsync 3.4
            "sub/deeper/ends-in-dotdot": "../../other/x/..",  # unsafe since rsync 3.4; is other/
            "double-slash": "sub//b.jpg",
            "to-safe-link": "sub/rel-in",                     # a chain: stays a link
            "to-unsafe-link": "abs-file",                     # safe itself, whatever it points at
            "dead-inside": "sub/nothing.jpg",                 # safe and dead: stays a link
            "dead-abs": "/nonexistent/x",                     # unsafe and dead: skipped
            "dead-rel-out": "../nonexistent/x",               # unsafe and dead: skipped
            "dead-dotdot": "nothing/../x.jpg",                # unsafe since 3.4, and dead
        }
        for name, target in links.items():
            os.symlink(target, self.root / name)
        dst = self.tmp / "dst"
        self.rsync_into(dst)
        copied_as_files = sorted(
            str(p.relative_to(dst)) for p in dst.rglob("*") if p.is_file() and not p.is_symlink())
        self.assertEqual([rel for rel, _ in walk(self.root)], copied_as_files)
        self.assertEqual(sorted(dangling_links(self.root)),
                         ["dead-abs", "dead-dotdot", "dead-rel-out"])
        for dead in ("dead-abs", "dead-dotdot", "dead-rel-out"):
            self.assertFalse(os.path.lexists(dst / dead), dead)
        self.assertTrue((dst / "dead-inside").is_symlink())
        self.assertIn("dotdot-after-name", copied_as_files)
        self.assertIn("sub/deeper/ends-in-dotdot/o.jpg", copied_as_files)

    def test_walk_refuses_a_relative_link_to_a_folder_above_it(self):
        write(self.root / "sub" / "deeper" / "c.jpg")
        os.symlink("../deeper/..", self.root / "sub" / "deeper" / "up")  # is sub/: rsync would never stop
        with self.assertRaises(LinkLoop):
            list(walk(self.root))

    def test_walk_refuses_a_link_that_leads_back_into_the_tree(self):
        write(self.root / "sub" / "a.jpg")
        os.symlink(self.root, self.root / "sub" / "back")
        with self.assertRaises(LinkLoop) as caught:
            list(walk(self.root))
        self.assertEqual(caught.exception.path, "sub/back")
        self.assertIsInstance(caught.exception, BadName)

    def test_walk_refuses_a_loop_through_two_outside_folders(self):
        one, two = self.tmp / "one", self.tmp / "two"
        write(one / "x.jpg")
        write(two / "y.jpg")
        os.symlink(two, one / "to-two")
        os.symlink(one, two / "to-one")
        os.symlink(one, self.root / "start")
        with self.assertRaises(LinkLoop):
            list(walk(self.root))

    def test_same_outside_folder_linked_twice_is_not_a_loop(self):
        write(self.tmp / "outside" / "x.jpg")
        os.symlink(self.tmp / "outside", self.root / "one")
        os.symlink(self.tmp / "outside", self.root / "two")
        self.assertEqual([rel for rel, _ in walk(self.root)], ["one/x.jpg", "two/x.jpg"])

    def test_missing_root_is_an_error_and_a_vanished_subfolder_is_not(self):
        with self.assertRaises(FileNotFoundError):
            list(walk(self.tmp / "nowhere"))
        write(self.root / "a.jpg")
        write(self.root / "sub" / "b.jpg")
        real = os.scandir

        def scandir(path):
            if str(path).endswith("/sub"):
                raise FileNotFoundError(path)
            return real(path)

        with mock.patch.object(manifest.os, "scandir", scandir):
            self.assertEqual([rel for rel, _ in walk(self.root)], ["a.jpg"])


class ManifestTest(Tmp):
    def test_names_with_unicode_line_separators_survive_save_and_load(self):
        for name in ("a\u2028b.jpg", "c\u0085d.jpg", "e\u2029f.jpg"):
            write(self.root / name, name.encode())
        m = Manifest()
        m.update("archive", self.root)
        m.save(self.tmp / "manifest.tsv")
        self.assertEqual(Manifest.load(self.tmp / "manifest.tsv").entries, m.entries)
        self.assertEqual(len(m.entries), 3)

    def test_damaged_manifest_file_is_reported_as_such(self):
        (self.tmp / "manifest.tsv").write_text("archive/a.jpg\t3\t17\n")
        with self.assertRaises(manifest.ManifestDamaged):
            Manifest.load(self.tmp / "manifest.tsv")

    def test_update_survives_a_file_that_vanishes_before_it_is_read(self):
        write(self.root / "a.jpg", b"one")
        gone = write(self.root / "gone.jpg", b"two")
        real = manifest.sha256_file

        def vanish(path):
            if path == gone:
                gone.unlink()
            return real(path)

        m = Manifest()
        with mock.patch.object(manifest, "sha256_file", vanish):
            update = m.update("archive", self.root)
        self.assertEqual(sorted(m.entries), ["archive/a.jpg"])
        self.assertEqual(update.new, ["archive/a.jpg"])

    def test_update_survives_a_file_that_vanishes_after_it_was_listed(self):
        write(self.root / "a.jpg", b"one")
        listing = [("a.jpg", self.root / "a.jpg"), ("gone.jpg", self.root / "gone.jpg")]
        m = Manifest()
        with mock.patch.object(manifest, "walk", lambda root, excludes=(): iter(listing)):
            m.update("archive", self.root)
        self.assertEqual(sorted(m.entries), ["archive/a.jpg"])

    def test_rotted_ignores_files_edited_or_removed_while_they_were_read(self):
        edited = write(self.root / "edited.jpg", b"abcdef")
        gone = write(self.root / "gone.jpg", b"abcdef")
        m = Manifest()
        m.update("archive", self.root)
        real = manifest.sha256_file

        def meddle(path):
            if path == edited:
                edited.write_bytes(b"abcdeX")
            if path == gone:
                gone.unlink()
            return real(path)

        with mock.patch.object(manifest, "sha256_file", meddle):
            self.assertEqual(m.rotted("archive", self.root), [])

    def test_verify_tree_counts_an_unreadable_copy_as_bad(self):
        write(self.root / "a.jpg", b"one")
        m = Manifest()
        m.update("archive", self.root)
        (self.tmp / "drive" / "archive" / "a.jpg").mkdir(parents=True)  # reading it fails
        self.assertEqual(m.verify_tree(self.tmp / "drive"), ["archive/a.jpg"])
        write(self.tmp / "drive2" / "archive" / "a.jpg", b"one")
        with mock.patch.object(manifest, "sha256_file", side_effect=OSError(5, "Input/output error")):
            self.assertEqual(m.verify_tree(self.tmp / "drive2"), ["archive/a.jpg"])

    def test_update_hashes_new_and_changed_only(self):
        write(self.root / "a.jpg", b"one")
        write(self.root / "sub" / "b.jpg", b"two")
        m = Manifest()
        real = manifest.sha256_file
        with mock.patch.object(manifest, "sha256_file", side_effect=real) as hashed:
            first = m.update("archive", self.root)
            self.assertEqual(hashed.call_count, 2)
            self.assertEqual(sorted(first.new), ["archive/a.jpg", "archive/sub/b.jpg"])
            second = m.update("archive", self.root)
            self.assertEqual(hashed.call_count, 2)
            self.assertEqual((second.new, second.changed, second.removed), ([], [], []))
            write(self.root / "a.jpg", b"one, changed")
            write(self.root / "c.jpg", b"three")
            third = m.update("archive", self.root)
            self.assertEqual(hashed.call_count, 4)
        self.assertEqual(third.changed, ["archive/a.jpg"])
        self.assertEqual(third.new, ["archive/c.jpg"])
        self.assertEqual(m.entries["archive/a.jpg"].sha256, real(self.root / "a.jpg"))
        self.assertEqual(m.entries["archive/a.jpg"].size, len(b"one, changed"))

    def test_update_drops_removed_in_its_own_section_only(self):
        write(self.root / "a.jpg")
        write(self.root / "b.jpg")
        other = self.tmp / "other"
        write(other / "a.jpg")
        m = Manifest()
        m.update("archive", self.root)
        m.update("archive2", other)
        (self.root / "b.jpg").unlink()
        update = m.update("archive", self.root)
        self.assertEqual(update.removed, ["archive/b.jpg"])
        self.assertEqual(sorted(m.entries), ["archive/a.jpg", "archive2/a.jpg"])

    def test_save_load_round_trip(self):
        write(self.root / "Изображения" / "Снимок экрана от 2012-07-18 19:20:21.png", b"shot")
        m = Manifest()
        m.update("archive", self.root)
        path = self.tmp / "state" / "manifest.tsv"
        m.save(path)
        self.assertEqual(Manifest.load(path).entries, m.entries)
        self.assertEqual(Manifest.load(self.tmp / "missing.tsv").entries, {})

    def test_write_sums_is_sha256sum_format(self):
        write(self.root / "a b.jpg", b"one")
        write(self.root / "sub" / "back\\slash.jpg", b"two")
        m = Manifest()
        m.update("archive", self.root)
        base = self.tmp / "drive"
        for rel, path in walk(self.root):
            write(base / "archive" / rel, path.read_bytes())
        m.write_sums(base / "SHA256SUMS")
        done = subprocess.run(
            ["sha256sum", "--check", "--strict", "SHA256SUMS"],
            cwd=base, capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.count(": OK"), 2)

    def test_write_sums_can_be_limited_to_some_keys(self):
        write(self.root / "a.jpg", b"one")
        write(self.root / "b.jpg", b"two")
        m = Manifest()
        m.update("archive", self.root)
        m.write_sums(self.tmp / "SHA256SUMS", ["archive/b.jpg"])
        self.assertEqual((self.tmp / "SHA256SUMS").read_text().split("  ")[1:], ["archive/b.jpg\n"])

    def test_verify_tree_reports_missing_and_different(self):
        for name in ("good.jpg", "gone.jpg", "bad.jpg"):
            write(self.root / name, name.encode())
        m = Manifest()
        m.update("archive", self.root)
        base = self.tmp / "drive"
        write(base / "archive" / "good.jpg", b"good.jpg")
        write(base / "archive" / "bad.jpg", b"bad.jpX")
        self.assertEqual(m.verify_tree(base), ["archive/bad.jpg", "archive/gone.jpg"])
        self.assertEqual(m.verify_tree(base, ["archive/good.jpg"]), [])

    def test_rotted_needs_same_size_and_mtime(self):
        rot = write(self.root / "rot.jpg", b"abcdef")
        edited = write(self.root / "edited.jpg", b"abcdef")
        m = Manifest()
        m.update("archive", self.root)
        st = rot.stat()
        rot.write_bytes(b"abcdeX")
        os.utime(rot, ns=(st.st_atime_ns, st.st_mtime_ns))
        st = edited.stat()
        edited.write_bytes(b"abcdeX")
        os.utime(edited, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.assertEqual(m.rotted("archive", self.root), ["archive/rot.jpg"])


if __name__ == "__main__":
    unittest.main()
