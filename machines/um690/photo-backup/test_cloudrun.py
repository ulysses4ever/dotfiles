import dataclasses
import fcntl
import json
import os
import shutil
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import cloud
import cloudrun
import vault
from cloudrun import cloud_run
from manifest import Manifest
from run import GUIDE, Config, RunFailed, Section
from test_cloud import CloudCase, decrypt, tree
from vault import Vault

NOW = datetime(2026, 12, 31, 4, 15, 0)
DAY = timedelta(days=1)


def write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class CloudRunCase(CloudCase):
    def setUp(self):
        super().setUp()
        self.archive = self.tmp / "server" / "archive"
        self.library = self.tmp / "server" / "library"
        self.julia = self.tmp / "server" / "julia"
        write(self.archive / "2022" / "a.jpg", b"photo a")
        write(self.archive / "2022" / "b.jpg", b"photo b")
        write(self.archive / "cache" / "junk", b"junk")
        write(self.library / ".immich", b"")
        write(self.library / "artem" / "c.jpg", b"photo c")
        write(self.library / "julia" / "d.jpg", b"photo d")
        write(self.tmp / "guide.md", b"how to restore")
        self.cfg = Config(
            sections=(
                Section("archive", self.archive, excludes=("cache",), drives=("portable",)),
                Section("immich/library", self.library, require=(".immich",),
                        only_on={"julia": ("toshiba",)}),
                Section("julia-to-upload", self.julia, optional=True),
            ),
            drives={"portable": "U-1", "toshiba": "U-2"},
            state_dir=self.tmp / "state", mount_root=self.tmp / "run",
            db=None, notify_user=None, guide=self.tmp / "guide.md", cloud=self.cloud)
        self.notices = []
        self.waits = []
        self.sent = []
        real = cloud.upload

        def upload(c, source, section, rels, on_done):
            self.sent += [f"{section}/{rel}" for rel in rels]
            real(c, source, section, rels, on_done)
        self.thawed = []
        for where, name, new in ((cloudrun, "_sleep", self.waits.append),
                                 (cloud, "thaw", lambda c, names: self.thawed.append(list(names))),
                                 (cloud, "upload", upload)):
            patcher = mock.patch.object(where, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def go(self, now=NOW, **kw):
        self.sent.clear()
        return cloud_run(self.cfg, now=now, notify=lambda *a: self.notices.append(a), **kw)

    def failing(self, **kw):
        with self.assertRaises(RunFailed) as caught:
            self.go(**kw)
        return str(caught.exception)

    def state(self):
        return json.loads((self.cfg.state_dir / "cloud.json").read_text())

    def record(self):
        return Manifest.load(self.cfg.state_dir / "cloud.tsv").entries

    def in_cloud(self):
        """The decrypted copy, without the list of what is in it."""
        out = self.tmp / "out"
        shutil.rmtree(out, ignore_errors=True)
        files = tree(decrypt(self.bucket, out))
        files.pop("manifest.tsv.gz", None)
        return files

    ALL = {"archive/2022/a.jpg": b"photo a", "archive/2022/b.jpg": b"photo b",
           "immich/library/.immich": b"", "immich/library/artem/c.jpg": b"photo c",
           "immich/library/julia/d.jpg": b"photo d"}


class FirstRunTest(CloudRunCase):
    def test_everyones_files_go_up_encrypted(self):
        report = self.go()
        self.assertEqual(self.in_cloud(), self.ALL)
        self.assertEqual(sorted(report.uploaded), sorted(self.ALL))
        self.assertEqual(set(self.record()), set(self.ALL))

    def test_state_and_notice(self):
        self.go()
        state = self.state()
        self.assertEqual(state["result"], "ok")
        self.assertEqual(state["last_success"], NOW.isoformat())
        self.assertEqual((state["files"], state["bytes"]), (5, 28))
        self.assertEqual(state["last_check"], NOW.isoformat())
        self.assertEqual([(n[0], n[2]) for n in self.notices], [("Cloud: first backup done", False)])

    def test_the_guide_lies_in_the_bucket_for_anyone_with_the_account(self):
        self.go()
        self.assertEqual((self.bucket / GUIDE).read_bytes(), b"how to restore")

    def test_smaller_sections_go_first(self):
        write(self.archive / "2022" / "big.jpg", b"x" * 1000)
        self.go()
        self.assertTrue(self.sent[0].startswith("immich/library/"), self.sent)


class LaterRunTest(CloudRunCase):
    def test_nothing_new_nothing_sent_and_no_notice(self):
        self.go()
        self.notices.clear()
        report = self.go(now=NOW + DAY)
        self.assertEqual((self.sent, report.uploaded, self.notices), ([], [], []))
        self.assertEqual(self.state()["last_success"], (NOW + DAY).isoformat())

    def test_only_the_new_file_goes_up(self):
        self.go()
        write(self.archive / "2023" / "e.jpg", b"photo e")
        self.go(now=NOW + DAY)
        self.assertEqual(self.sent, ["archive/2023/e.jpg"])
        self.assertEqual(self.in_cloud(), {**self.ALL, "archive/2023/e.jpg": b"photo e"})

    def test_an_edit_that_keeps_the_size_goes_up(self):
        self.go()
        write(self.archive / "2022" / "a.jpg", b"PHOTO A")
        self.go(now=NOW + DAY)
        self.assertEqual(self.sent, ["archive/2022/a.jpg"])
        self.assertEqual(self.in_cloud()["archive/2022/a.jpg"], b"PHOTO A")

    def test_a_new_date_alone_sends_nothing(self):
        self.go()
        os.utime(self.archive / "2022" / "a.jpg", (1, 1))
        self.go(now=NOW + DAY)
        self.assertEqual(self.sent, [])

    def test_a_file_deleted_on_the_server_is_deleted_there(self):
        self.go()
        (self.archive / "2022" / "a.jpg").unlink()
        report = self.go(now=NOW + DAY)
        self.assertEqual(report.removed, ["archive/2022/a.jpg"])
        self.assertNotIn("archive/2022/a.jpg", self.in_cloud())
        self.assertNotIn("archive/2022/a.jpg", self.record())

    def test_a_section_taken_out_of_the_configuration_leaves_too(self):
        self.go()
        self.cfg = dataclasses.replace(self.cfg, sections=self.cfg.sections[1:])
        self.go(now=NOW + DAY)
        self.assertEqual(set(self.in_cloud()), {k for k in self.ALL if not k.startswith("archive/")})

    def test_an_optional_folder_that_is_gone_keeps_its_copy(self):
        write(self.julia / "f.jpg", b"photo f")
        self.go()
        shutil.rmtree(self.julia)
        self.go(now=NOW + DAY)
        self.assertEqual(self.in_cloud()["julia-to-upload/f.jpg"], b"photo f")


class GuardTest(CloudRunCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch("mirror.GUARD_FILES", 1)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_many_removals_stop_the_run_until_forced(self):
        self.go()
        write(self.archive / "2024" / "kept.jpg", b"kept")
        shutil.rmtree(self.archive / "2022")
        write(self.library / "artem" / "new.jpg", b"new")
        reason = self.failing(now=NOW + DAY)
        self.assertIn("archive: would delete 2", reason)
        self.assertIn("sudo photo-backup cloud --force archive", reason)
        self.assertEqual(self.in_cloud(), self.ALL)
        self.assertEqual(self.notices[-1][0], "Cloud: backup FAILED")
        self.assertTrue(self.notices[-1][2])
        self.go(now=NOW + DAY, force=["archive"])
        self.assertEqual({k for k in self.in_cloud() if k.startswith("archive/")},
                         {"archive/2024/kept.jpg"})

    def test_a_section_no_longer_configured_can_be_forced_out(self):
        self.go()
        self.cfg = dataclasses.replace(self.cfg, sections=self.cfg.sections[1:])
        self.assertIn("--force archive", self.failing(now=NOW + DAY))
        self.go(now=NOW + DAY, force=["archive"])
        self.assertEqual({k for k in self.in_cloud() if k.startswith("archive/")}, set())

    def test_force_must_name_a_section(self):
        self.assertIn("there is no such section", self.failing(force=["archief"]))

    def test_a_missing_folder_stops_the_run(self):
        self.go()
        self.archive.rename(self.tmp / "elsewhere")
        self.assertIn("is missing", self.failing(now=NOW + DAY))
        self.assertEqual(self.in_cloud(), self.ALL)


class InterruptedTest(CloudRunCase):
    def stop_after(self, count):
        real = cloud.upload  # the counting one of setUp

        def upload(c, source, section, rels, on_done):
            def once(rel):
                on_done(rel)
                if len(self.record()) >= count:
                    raise SystemExit("signal 15")
            real(c, source, section, rels, once)
        return mock.patch.object(cloud, "upload", upload)

    def test_a_stopped_run_goes_on_where_it_was(self):
        with self.stop_after(3), self.assertRaises(RunFailed):
            self.go()
        up = set(self.record())
        self.assertGreaterEqual(len(up), 3)
        self.go(now=NOW + DAY)
        self.assertEqual(set(self.sent), set(self.ALL) - up)
        self.assertEqual(self.in_cloud(), self.ALL)

    def test_a_stopped_run_is_not_told_as_a_failure(self):
        with self.stop_after(1), self.assertRaises(RunFailed):
            self.go()
        self.assertEqual(self.notices, [])
        self.assertEqual(self.state()["result"], "stopped")
        self.assertIsNone(self.state()["last_success"])

    def test_a_record_cut_off_in_mid_line_is_used_up_to_there(self):
        self.go()
        path = self.cfg.state_dir / "cloud.tsv"
        path.write_bytes(path.read_bytes()[:-20])
        self.go(now=NOW + DAY)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(set(self.record()), set(self.ALL))

    def test_a_lost_record_is_taken_from_the_cloud(self):
        self.go()
        (self.cfg.state_dir / "cloud.tsv").unlink()
        self.go(now=NOW + DAY)
        self.assertEqual(self.sent, [])
        self.assertEqual(set(self.record()), set(self.ALL))

    def test_a_damaged_record_stops_the_run_and_says_what_to_do(self):
        self.go()
        path = self.cfg.state_dir / "cloud.tsv"
        path.write_bytes(b"\0\0\0\n" + path.read_bytes())
        self.assertIn("Move that file away", self.failing(now=NOW + DAY))

    def test_a_server_that_lost_its_checksums_does_not_touch_the_cloud(self):
        self.go()
        (self.cfg.state_dir / "manifest.tsv").unlink()
        self.assertIn("list of checksums", self.failing(now=NOW + DAY))
        self.assertEqual(self.in_cloud(), self.ALL)

    def test_progress_is_there_to_read_while_it_uploads(self):
        seen = []
        real = cloud.upload

        def upload(c, source, section, rels, on_done):
            real(c, source, section, rels, on_done)
            seen.append(self.state()["progress"])
        with mock.patch.object(cloud, "upload", upload), mock.patch.object(cloudrun, "TICK", 0):
            self.go()
        self.assertEqual(seen[-1]["total"], 28)
        self.assertEqual(seen[-1]["done"], 28)
        self.assertNotIn("progress", self.state())


class TroubleTest(CloudRunCase):
    def test_a_bad_file_is_tried_again_and_then_told(self):
        bad = self.archive / "2022" / "a.jpg"
        real = cloud.upload

        def upload(*args):
            os.chmod(bad, 0)  # its checksum has been taken by now
            real(*args)
        with mock.patch.object(cloud, "upload", upload):
            reason = self.failing()
        self.assertIn("1 file did not go up", reason)
        self.assertIn("permission denied", reason)
        self.assertEqual(self.waits, list(cloudrun.WAITS))
        self.assertEqual(set(self.in_cloud()), set(self.ALL) - {"archive/2022/a.jpg"})
        self.assertEqual(self.notices[-1][0], "Cloud: backup FAILED")
        os.chmod(bad, 0o644)
        self.go(now=NOW + DAY)
        self.assertEqual(self.sent, ["archive/2022/a.jpg"])

    def test_a_file_edited_while_it_waits_its_turn_is_left_to_the_next_run(self):
        real = cloud.upload

        def upload(c, source, section, rels, on_done):
            if section == "archive":
                write(self.archive / "2022" / "a.jpg", b"edited meanwhile")
            real(c, source, section, rels, on_done)
        with mock.patch.object(cloud, "upload", upload):
            report = self.go()
        self.assertEqual(report.changed, ["archive/2022/a.jpg"])
        self.assertNotIn("archive/2022/a.jpg", self.record())
        self.go(now=NOW + DAY)
        self.assertEqual(self.sent, ["archive/2022/a.jpg"])
        self.assertEqual(self.in_cloud()["archive/2022/a.jpg"], b"edited meanwhile")

    @mock.patch.object(cloudrun, "_sample", lambda *args: None)  # it would find it too
    def test_the_monthly_check_finds_what_the_cloud_lost_and_the_next_run_mends_it(self):
        self.go()
        victim = max((p for p in (self.bucket / "um690-backup").rglob("*") if p.is_file()
                      and p.stat().st_size == 32 + 16 + 7), key=lambda p: p.name)
        victim.unlink()
        self.go(now=NOW + 29 * DAY)  # not due yet
        reason = self.failing(now=NOW + 31 * DAY)
        self.assertIn("1 file", reason)
        self.assertIn("missing", reason)
        self.go(now=NOW + 32 * DAY)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.in_cloud(), self.ALL)
        self.assertEqual(self.state()["last_check"], (NOW + 32 * DAY).isoformat())

    def test_the_monthly_check_finds_a_file_of_another_size(self):
        self.go()
        with mock.patch.object(cloud, "listing",
                               lambda c: {**{k: len(v) for k, v in self.ALL.items()},
                                          "archive/2022/a.jpg": 6}):
            self.assertIn("archive/2022/a.jpg", self.failing(now=NOW + 31 * DAY))
        self.assertNotIn("archive/2022/a.jpg", self.record())


class UnrecordedTest(CloudRunCase):
    def test_a_failure_that_cannot_be_recorded_is_sent_at_once(self):
        shutil.rmtree(self.archive)
        alerts = []

        def full(*args):
            raise OSError(28, "No space left on device")
        with mock.patch.object(cloudrun, "save_state", full), \
                mock.patch.object(cloudrun, "send_alert", lambda cfg, heading: alerts.append(heading)):
            self.failing()
        self.assertEqual(alerts, ["Cloud: backup FAILED"])


class SampleTest(CloudRunCase):
    """Once a year some files are thawed, brought back and compared."""

    def setUp(self):
        super().setUp()
        self.fetched = []
        real = cloud.fetch

        def fetch(c, names, target):
            self.fetched.append(sorted(names))
            real(c, names, target)
        patcher = mock.patch.object(cloud, "fetch", fetch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_good_run_asks_for_files_of_every_section(self):
        self.go()
        [asked] = self.thawed
        self.assertEqual({k.split("/")[0] for k in asked}, {"archive", "immich"})
        self.assertEqual(sorted(self.state()["sample"]["files"]), sorted(asked))
        self.assertEqual(self.fetched, [])

    def test_two_days_later_they_are_compared_and_then_not_for_a_year(self):
        self.go()
        self.go(now=NOW + DAY)
        self.assertEqual(self.fetched, [])  # a thaw takes up to two days
        self.go(now=NOW + 3 * DAY)
        self.assertEqual(self.fetched, [sorted(self.thawed[0])])
        self.assertEqual(self.state()["last_sample"], (NOW + 3 * DAY).isoformat())
        self.assertNotIn("sample", self.state())
        self.go(now=NOW + 300 * DAY)
        self.assertEqual((len(self.thawed), len(self.fetched)), (1, 1))
        self.go(now=NOW + 369 * DAY)
        self.assertEqual(len(self.thawed), 2)

    def test_still_frozen_is_no_failure_for_a_week(self):
        self.go()

        def frozen(*args):
            raise cloud.CloudFailed("Object in DEEP_ARCHIVE, restore first")
        with mock.patch.object(cloud, "fetch", frozen):
            self.go(now=NOW + 3 * DAY)
            self.assertIn("sample", self.state())
            reason = self.failing(now=NOW + 8 * DAY)
        self.assertIn("could not be brought back", reason)
        self.assertIn("restore first", reason)
        self.assertNotIn("last_sample", self.state())

    def test_a_file_that_comes_back_different_is_told(self):
        self.go()
        real = cloud.fetch

        def fetch(c, names, target):
            real(c, names, target)
            write(target / "archive" / "2022" / "a.jpg", b"PHOTO A")
        with mock.patch.object(cloud, "fetch", fetch):
            reason = self.failing(now=NOW + 3 * DAY)
        self.assertIn("came back different: archive/2022/a.jpg", reason)
        self.assertNotIn("last_sample", self.state())
        self.go(now=NOW + 4 * DAY)
        self.assertEqual(len(self.thawed), 2)  # it asks again

    def test_a_file_that_does_not_come_back_is_told(self):
        self.go()
        real = cloud.fetch

        def fetch(c, names, target):
            real(c, [n for n in names if n != "archive/2022/a.jpg"], target)
        with mock.patch.object(cloud, "fetch", fetch):
            self.assertIn("archive/2022/a.jpg", self.failing(now=NOW + 3 * DAY))

    def test_files_edited_or_deleted_since_are_not_compared(self):
        self.go()
        write(self.archive / "2022" / "a.jpg", b"edited")
        (self.archive / "2022" / "b.jpg").unlink()
        self.go(now=NOW + 3 * DAY)
        self.assertEqual(self.fetched, [[k for k in sorted(self.ALL) if not k.startswith("archive/")]])
        self.assertIn("last_sample", self.state())

    def test_nothing_stays_behind_on_the_server(self):
        self.go()
        before = set(self.cfg.state_dir.iterdir())
        self.go(now=NOW + 3 * DAY)
        self.assertEqual(set(self.cfg.state_dir.iterdir()), before)

    def test_the_sample_stays_small(self):
        for i in range(20):
            write(self.archive / "many" / f"{i}.jpg", b"%d" % i)
        write(self.archive / "film.mp4", b"x" * 5000)
        with mock.patch.object(cloudrun, "SAMPLE_BYTES", 1000):
            self.go()
        self.assertLessEqual(sum(k.startswith("archive/") for k in self.thawed[0]), cloudrun.SAMPLE_FILES)
        self.assertNotIn("archive/film.mp4", self.thawed[0])

    def test_no_thaw_without_a_cold_class(self):
        self.cfg = dataclasses.replace(self.cfg, cloud=dataclasses.replace(self.cloud, storage_class=None))
        self.go()
        self.assertEqual(self.thawed, [])
        self.go(now=NOW + DAY)
        self.assertIn("last_sample", self.state())  # nothing to wait for

    def test_a_refused_thaw_is_told(self):
        def refused(*args):
            raise cloud.CloudFailed("api error AccessDenied")
        with mock.patch.object(cloud, "thaw", refused):
            reason = self.failing()
        self.assertIn("AccessDenied", reason)
        self.assertIn("The rest is up", reason)  # the backup itself is done
        self.assertIsNotNone(cloud.get(self.cloud, "manifest.tsv.gz"))
        self.assertEqual(self.state()["last_check"], NOW.isoformat())


class SharingTest(CloudRunCase):
    def held(self, name):
        with open(self.cfg.mount_root / name, "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False

    def test_drives_can_be_backed_up_during_the_upload_but_not_a_second_upload(self):
        seen = []
        real = cloud.upload

        def upload(*args):
            seen.append((self.held("lock"), self.held("cloud.lock")))
            real(*args)
        with mock.patch.object(cloud, "upload", upload):
            self.go()
        self.assertEqual(set(seen), {(False, True)})

    def test_a_drives_run_in_between_keeps_its_checksums(self):
        real = cloud.upload

        def upload(*args):
            m = Manifest.load(self.cfg.state_dir / "manifest.tsv")
            m.entries["archive/from-another-run.jpg"] = next(iter(m.entries.values()))
            m.save(self.cfg.state_dir / "manifest.tsv")
            real(*args)
        with mock.patch.object(cloud, "upload", upload):
            self.go()
        self.assertIn("archive/from-another-run.jpg",
                      Manifest.load(self.cfg.state_dir / "manifest.tsv").entries)


class VaultInCloudTest(CloudRunCase):
    def setUp(self):
        super().setUp()
        self.cfg = dataclasses.replace(self.cfg, vaults=(
            Vault("dropbox", self.tmp / "Dropbox", self.password_file, drives=("portable",)),))

    def test_the_encrypted_copy_is_brought_up_to_date_and_goes_up(self):
        def update(v, repo):
            write(repo / "config", b"restic")
            write(repo / "locks" / "x", b"a lock")
        with mock.patch.object(vault, "update", update):
            self.go()
        self.assertEqual({k for k in self.in_cloud() if k.startswith("dropbox/")}, {"dropbox/config"})

    def test_when_it_cannot_be_the_rest_goes_up_and_the_old_copy_stays(self):
        with mock.patch.object(vault, "update", lambda v, repo: write(repo / "config", b"restic")):
            self.go()

        def broken(v, repo):
            raise vault.VaultFailed("dropbox: no")
        write(self.archive / "new.jpg", b"new")
        with mock.patch.object(vault, "update", broken):
            self.assertIn("dropbox: no", self.failing(now=NOW + DAY))
        self.assertIn("archive/new.jpg", self.in_cloud())
        self.assertIn("dropbox/config", self.in_cloud())


class ConfigTest(CloudRunCase):
    def test_no_drive_may_be_called_cloud(self):
        with self.assertRaises(ValueError):
            dataclasses.replace(self.cfg, drives={**self.cfg.drives, "cloud": "U-3"})

    def test_from_json(self):
        path = self.tmp / "c.json"
        path.write_text(json.dumps({
            "sections": [{"name": "archive", "source": str(self.archive)}], "drives": {"p": "U"},
            "state_dir": "/s", "mount_root": "/m",
            "cloud": {"bucket": "s3:b", "password_file": "/pw", "storage_class": "DEEP_ARCHIVE",
                      "bandwidth": "08:00,3M 23:00,off", "env": {"A": "b"}}}))
        c = Config.from_json(path).cloud
        self.assertEqual((c.bucket, c.password_file, c.storage_class, c.bandwidth, dict(c.env)),
                         ("s3:b", Path("/pw"), "DEEP_ARCHIVE", "08:00,3M 23:00,off", {"A": "b"}))


if __name__ == "__main__":
    unittest.main()
