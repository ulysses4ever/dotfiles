import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cloud
from cloud import CloudConfig, CloudFailed

NEED = os.environ.get("PHOTO_BACKUP_NEED_RCLONE")
PASSWORD = "correct horse battery staple"
NAMES = ["a/one.jpg", "a/# two; 'odd'  name .jpg", "a/back\\slash.jpg", "a/line\u2028sep д.jpg",
         " lead.jpg", "a/empty.jpg", "a/[x]*?.jpg", "a/" + "д" * 60 + ".jpg"]
# Up to 143 bytes: encrypted, a longer name does not fit a local folder, which
# is what stands in for the bucket here. S3 takes them (tried on 2026-12-31).


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def decrypt(bucket: Path, target: Path) -> Path:
    """What someone with nothing but the bucket, rclone and the password gets."""
    obscured = subprocess.run(["rclone", "obscure", PASSWORD], check=True, capture_output=True,
                              text=True).stdout.strip()
    env = dict(os.environ, RCLONE_CONFIG="/dev/null", RCLONE_CONFIG_MINE_TYPE="crypt",
               RCLONE_CONFIG_MINE_REMOTE=str(bucket / "um690-backup"),
               RCLONE_CONFIG_MINE_PASSWORD=obscured)
    subprocess.run(["rclone", "copy", "MINE:", str(target)], env=env, check=True, capture_output=True)
    return target


@unittest.skipUnless(NEED or shutil.which("rclone"), "no rclone here")
class CloudCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.bucket = self.tmp / "bucket"
        self.bucket.mkdir()
        self.password_file = self.tmp / "password"
        self.password_file.write_text(PASSWORD + "\n")
        self.cloud = CloudConfig(bucket=str(self.bucket), password_file=self.password_file,
                                 storage_class="DEEP_ARCHIVE")


class CloudTest(CloudCase):
    def setUp(self):
        super().setUp()
        self.source = self.tmp / "source"
        for i, name in enumerate(NAMES):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"" if "empty" in name else b"photo %d" % i)
        self.done = []

    def up(self, names=NAMES):
        cloud.upload(self.cloud, self.source, "archive", names, self.done.append)

    def test_the_password_alone_gives_everything_back(self):
        self.up()
        self.assertEqual(tree(decrypt(self.bucket, self.tmp / "out") / "archive"), tree(self.source))

    def test_nothing_readable_reaches_the_bucket(self):
        self.up()
        for name, data in tree(self.bucket).items():
            self.assertNotIn("jpg", name)
            self.assertNotIn("archive", name)
            self.assertNotIn(b"photo", data)

    def test_each_file_is_reported_once_it_is_up(self):
        self.up()
        self.assertEqual(sorted(self.done), sorted(NAMES))

    def test_only_the_files_asked_for_go_up(self):
        self.up(["a/one.jpg"])
        self.assertEqual(cloud.listing(self.cloud), {"archive/a/one.jpg": 7})

    def test_a_file_that_is_gone_is_not_reported(self):
        self.up(["a/one.jpg", "a/gone.jpg"])
        self.assertEqual(self.done, ["a/one.jpg"])

    def test_a_link_goes_up_as_the_file_it_points_to(self):
        (self.source / "link.jpg").symlink_to(self.password_file)
        self.up(["link.jpg"])
        self.assertEqual(cloud.listing(self.cloud), {"archive/link.jpg": len(PASSWORD) + 1})

    def test_a_file_already_there_is_replaced(self):
        self.up()
        (self.source / "a" / "one.jpg").write_bytes(b"PHOTO 0")
        self.up(["a/one.jpg"])
        out = decrypt(self.bucket, self.tmp / "out")
        self.assertEqual((out / "archive" / "a" / "one.jpg").read_bytes(), b"PHOTO 0")

    def test_one_bad_file_does_not_keep_the_others_back(self):
        os.chmod(self.source / "a" / "one.jpg", 0)
        with self.assertRaises(CloudFailed) as caught:
            self.up()
        self.assertIn("permission denied", str(caught.exception))
        self.assertEqual(sorted(self.done), sorted(set(NAMES) - {"a/one.jpg"}))

    def test_listing_has_names_and_true_sizes(self):
        self.up()
        self.assertEqual(cloud.listing(self.cloud),
                         {f"archive/{n}": (self.source / n).stat().st_size for n in NAMES})

    def test_listing_an_empty_bucket(self):
        self.assertEqual(cloud.listing(self.cloud), {})

    def test_listing_a_bucket_that_cannot_be_reached_fails(self):
        broken = CloudConfig(bucket="s3:nowhere", password_file=self.password_file, env={
            "RCLONE_CONFIG_S3_TYPE": "s3", "RCLONE_CONFIG_S3_PROVIDER": "Other",
            "RCLONE_CONFIG_S3_ENDPOINT": "http://127.0.0.1:9", "RCLONE_LOW_LEVEL_RETRIES": "1",
            "RCLONE_CONFIG_S3_ACCESS_KEY_ID": "x", "RCLONE_CONFIG_S3_SECRET_ACCESS_KEY": "y"})
        with self.assertRaises(CloudFailed):
            cloud.listing(broken)

    def test_delete(self):
        self.up()
        cloud.delete(self.cloud, "archive", ["a/one.jpg", "a/[x]*?.jpg", "a/never-there.jpg"])
        self.assertEqual(set(cloud.listing(self.cloud)),
                         {f"archive/{n}" for n in NAMES} - {"archive/a/one.jpg", "archive/a/[x]*?.jpg"})

    def test_put_and_get(self):
        self.assertIsNone(cloud.get(self.cloud, "manifest.tsv.gz"))
        (self.tmp / "m").write_bytes(b"\x00list")
        cloud.put(self.cloud, self.tmp / "m", "manifest.tsv.gz")
        self.assertEqual(cloud.get(self.cloud, "manifest.tsv.gz"), b"\x00list")

    def test_the_guide_can_be_read_without_the_password(self):
        (self.tmp / "guide").write_bytes(b"how to restore")
        cloud.put_readable(self.cloud, self.tmp / "guide", "RESTORE.md")
        self.assertEqual((self.bucket / "RESTORE.md").read_bytes(), b"how to restore")

    def test_fetch_brings_back_what_is_asked_for_and_nothing_else(self):
        self.up()
        asked = ["archive/a/# two; 'odd'  name .jpg", "archive/ lead.jpg"]
        cloud.fetch(self.cloud, asked, self.tmp / "back")
        self.assertEqual(tree(self.tmp / "back"),
                         {k: (self.source / k[len("archive/"):]).read_bytes() for k in asked})

    def test_thaw_asks_for_the_encrypted_names(self):
        self.up()
        asked = []

        def output(c, *args):
            if args[0] != "backend":
                return real(c, *args)
            self.assertEqual(args[:3], ("backend", "restore", f"{self.bucket}/um690-backup"))
            asked.extend(Path(args[args.index("--files-from-raw") + 1]).read_text().split("\n")[:-1])
            return b'[{"Status": "OK", "Remote": "x"}]'
        real = cloud._output
        with mock.patch.object(cloud, "_output", output):
            cloud.thaw(self.cloud, ["archive/a/one.jpg", "archive/a/line\u2028sep д.jpg"])
        self.assertEqual(len(asked), 2)
        for name in asked:
            self.assertTrue((self.bucket / "um690-backup" / name).is_file(), name)

    def test_thaw_takes_more_names_than_rclone_converts_at_once(self):
        names = [f"archive/{i}.jpg" for i in range(25)]
        asked = []

        def output(c, *args):
            if args[0] != "backend":
                return real(c, *args)
            asked.extend(Path(args[args.index("--files-from-raw") + 1]).read_text().split())
            return b"[]"
        real = cloud._output
        with mock.patch.object(cloud, "_output", output):
            cloud.thaw(self.cloud, names)
        self.assertEqual(len(set(asked)), 25)

    def test_a_thaw_under_way_already_is_fine_and_a_refused_one_is_not(self):
        for status, fine in (("operation error S3: RestoreObject, api error RestoreAlreadyInProgress: x", True),
                             ("api error AccessDenied: no", False)):
            with self.subTest(status=status):
                said = json.dumps([{"Status": "OK", "Remote": "a"}, {"Status": status, "Remote": "b"}])
                with mock.patch.object(cloud, "_output", lambda c, *args: said.encode()
                                       if args[0] == "backend" else b"a \t b\n"):
                    if fine:
                        cloud.thaw(self.cloud, ["x"])
                    else:
                        with self.assertRaises(CloudFailed) as caught:
                            cloud.thaw(self.cloud, ["x"])
                        self.assertIn("AccessDenied", str(caught.exception))

    def test_no_password_no_upload(self):
        for text in (None, "\n"):
            with self.subTest(text=text):
                self.password_file.unlink(missing_ok=True)
                if text is not None:
                    self.password_file.write_text(text)
                with self.assertRaises(CloudFailed) as caught:
                    self.up()
                self.assertIn("password", str(caught.exception))
                self.assertEqual(tree(self.bucket), {})

    def test_the_password_is_not_on_a_command_line(self):
        seen = []
        real = subprocess.Popen

        class Spy(real):
            def __init__(self, args, *a, **kw):
                seen.append(" ".join(map(str, args)))
                super().__init__(args, *a, **kw)
        subprocess.Popen = Spy
        try:
            self.up()
        finally:
            subprocess.Popen = real
        self.assertTrue(seen)
        self.assertNotIn(PASSWORD, " ".join(seen))

    def test_stopping_the_upload_stops_rclone(self):
        def stop(rel):
            raise SystemExit("signal 15")
        with self.assertRaises(SystemExit):
            cloud.upload(self.cloud, self.source, "archive", NAMES, stop)
        self.assertEqual(subprocess.run(["pgrep", "-f", str(self.bucket)], capture_output=True).stdout
                         if shutil.which("pgrep") else b"", b"")


if __name__ == "__main__":
    unittest.main()
