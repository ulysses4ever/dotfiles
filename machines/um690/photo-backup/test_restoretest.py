"""The weekly check that a database dump really loads.

The tests that start a PostgreSQL need its programs on PATH; the nix build
has them and sets PHOTO_BACKUP_NEED_POSTGRES so that they cannot be skipped.
"""

import contextlib
import gzip
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import cli
import run
import restoretest
from restoretest import RestoreConfig, compare, restore_test, unexpected_errors

NOW = datetime(2026, 12, 27, 12, 0, 0)
HAVE_POSTGRES = all(shutil.which(p) for p in ("initdb", "pg_ctl", "psql", "createdb"))
if os.environ.get("PHOTO_BACKUP_NEED_POSTGRES") and not HAVE_POSTGRES:
    raise RuntimeError("PostgreSQL's programs are not on PATH")

GOOD = """
CREATE TABLE public.asset (id int);
ALTER TABLE public.asset OWNER TO immich;
INSERT INTO public.asset VALUES (1), (2), (3);
CREATE TABLE public."user" (id int);
INSERT INTO public."user" VALUES (1);
"""


def dump_name(when: datetime) -> str:
    return f"immich-db-backup-{when:%Y%m%dT%H%M%S}-v3.4.3-pg15.20.sql.gz"


class CompareTest(unittest.TestCase):
    def test_a_dump_slightly_behind_or_ahead_is_fine(self):
        live = {"asset": 39625, "person": 789, "album": 0}
        self.assertEqual(compare({"asset": 39613, "person": 789, "album": 0}, live), [])
        self.assertEqual(compare({"asset": 39650, "person": 800, "album": 3}, live), [])

    def test_a_table_far_off_is_named_with_both_numbers(self):
        problems = compare({"asset": 30000, "person": 789}, {"asset": 39625, "person": 789})
        self.assertEqual(len(problems), 1)
        self.assertIn("asset", problems[0])
        self.assertIn("30,000", problems[0])
        self.assertIn("39,625", problems[0])

    def test_an_empty_table_is_a_problem_when_the_live_one_is_not(self):
        self.assertEqual(len(compare({"user": 0}, {"user": 2})), 1)

    def test_a_table_the_dump_does_not_have_is_a_problem(self):
        problems = compare({"asset": 5}, {"asset": 5, "person": 1})
        self.assertEqual(len(problems), 1)
        self.assertIn("person", problems[0])


class ErrorsTest(unittest.TestCase):
    TEXT = ('ERROR:  extension "vectors" is not available\n'
            "DETAIL:  Could not open extension control file\n"
            "INFO:  clustering: using 4 threads\n"
            'psql:<stdin>:12: ERROR:  relation "vectors.pg_vector_index_stat" does not exist\n'
            'ERROR:  relation "public.asset" does not exist\n'
            "FATAL:  terminating connection\n")

    def test_every_error_is_found(self):
        self.assertEqual(len(unexpected_errors(self.TEXT, ())), 4)

    def test_known_ones_are_passed_over(self):
        left = unexpected_errors(self.TEXT, (r'extension "vectors" ', r'relation "vectors\.'))
        self.assertEqual(left, ['ERROR:  relation "public.asset" does not exist',
                                "FATAL:  terminating connection"])


class CountsTest(unittest.TestCase):
    def test_counts_come_in_the_order_of_the_setting_whatever_order_psql_answers_in(self):
        import subprocess
        rt = RestoreConfig(as_user=None, role="immich", live_db="postgresql:///x",
                           tables=("asset", "person", "user"))
        answer = subprocess.CompletedProcess([], 0, "user\t2\nasset\t39613\nperson\t789\n", "")
        with mock.patch.object(restoretest.subprocess, "run", lambda *a, **kw: answer):
            counts = restoretest.live_counts(rt)
        self.assertEqual(list(counts.items()), [("asset", 39613), ("person", 789), ("user", 2)])


@unittest.skipUnless(HAVE_POSTGRES, "PostgreSQL's programs are not on PATH")
class LoadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.rt = RestoreConfig(as_user=None, role="immich", live_db=None,
                                tables=("asset", "user"), work_root=self.work)

    def dump(self, sql: str, when: datetime = NOW) -> Path:
        path = self.tmp / dump_name(when)
        with gzip.open(path, "wt") as out:
            out.write(sql)
        return path

    def go(self, dump, live=None, rt=None):
        return restore_test(rt or self.rt, dump, live_counts=lambda: live or {"asset": 3, "user": 1})

    def test_a_good_dump_loads_and_its_counts_match(self):
        result = self.go(self.dump(GOOD))
        self.assertEqual(result.problems, [])
        self.assertEqual(result.counts, {"asset": 3, "user": 1})

    def test_nothing_is_left_behind(self):
        self.go(self.dump(GOOD))
        self.go(self.dump(GOOD + "CREATE EXTENSION nosuchext;\n"))
        self.assertEqual(list(self.work.iterdir()), [])

    def test_counts_that_differ_from_the_live_database_fail(self):
        result = self.go(self.dump(GOOD), live={"asset": 3000, "user": 1})
        self.assertEqual(len(result.problems), 1)
        self.assertIn("asset", result.problems[0])

    def test_an_error_while_loading_fails_and_is_named(self):
        result = self.go(self.dump(GOOD + "CREATE EXTENSION nosuchext;\n"))
        self.assertEqual(len(result.problems), 1)
        self.assertIn("nosuchext", result.problems[0])

    def test_a_known_error_is_passed_over(self):
        import dataclasses
        rt = dataclasses.replace(self.rt, tolerate=(r'extension "nosuchext" ',))
        result = self.go(self.dump(GOOD + "CREATE EXTENSION nosuchext;\n"), rt=rt)
        self.assertEqual(result.problems, [])

    def test_a_dump_that_is_cut_short_fails(self):
        whole = self.dump(GOOD + "-- padding\n" * 2000)
        cut = self.tmp / "cut" / whole.name
        cut.parent.mkdir()
        cut.write_bytes(whole.read_bytes()[:-20])
        result = self.go(cut)
        self.assertTrue(result.problems)
        self.assertIn("gzip", result.problems[0])

    def test_a_dump_without_one_of_the_tables_fails(self):
        result = self.go(self.dump("CREATE TABLE public.asset (id int);\n"
                                   "INSERT INTO public.asset VALUES (1), (2), (3);\n"))
        self.assertTrue(result.problems)
        self.assertIn("user", " ".join(result.problems))

    def test_the_live_counts_are_asked_of_the_live_database(self):
        # Stand in for the live one with a second cluster's worth of nothing:
        # a connection string that cannot work must be reported, not passed over.
        import dataclasses
        rt = dataclasses.replace(self.rt, live_db="postgresql:///nosuch?host=/nonexistent")
        result = restore_test(rt, self.dump(GOOD))
        self.assertTrue(result.problems)
        self.assertIn("live database", result.problems[0])


class CommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.nightly = self.tmp / "backups"
        self.nightly.mkdir()
        self.state = self.tmp / "state"
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps({
            "sections": [{"name": "archive", "source": str(self.tmp / "archive")}],
            "drives": {"portable": "NO-SUCH-UUID-1"},
            "state_dir": str(self.state), "mount_root": str(self.tmp / "run"), "notify_user": None,
            "db": {"dump_command": ["true"], "version_command": None, "immich_version_url": None,
                   "nightly_dir": str(self.nightly)},
            "restore_test": {"as_user": None, "role": "immich", "live_db": "postgresql:///immich",
                             "tables": ["asset"], "preload": "vchord.so",
                             "tolerate": ['extension "vectors" ']},
        }))
        self.notices = []
        patcher = mock.patch.object(run, "desktop_notifier",
                                    lambda user: lambda *a: self.notices.append(a))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tested = []

    def nightly_dump(self, days_ago: float) -> Path:
        path = self.nightly / dump_name(NOW - timedelta(days=days_ago))
        path.write_bytes(b"x")
        return path

    def fresh_dump(self, days_ago: float) -> Path:
        path = self.state / "fresh" / dump_name(NOW - timedelta(days=days_ago))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def call(self, *args, problems=()):
        def fake(rt, dump, live_counts=None):
            self.tested.append((rt, dump))
            return restoretest.Result(dump=dump, counts={"asset": 5}, problems=list(problems))

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "restore_test", fake), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", str(self.config), *args], now=NOW)
        return code, out.getvalue() + err.getvalue()

    def test_the_newest_of_each_kind_is_tested(self):
        self.nightly_dump(2.4)
        newest = self.nightly_dump(0.4)
        self.fresh_dump(9)
        fresh = self.fresh_dump(1)
        code, out = self.call("restore-test")
        self.assertEqual(code, 0)
        self.assertEqual([d for _, d in self.tested], [newest, fresh])
        self.assertEqual(self.tested[0][0].preload, "vchord.so")
        self.assertEqual(self.notices, [])
        saved = json.loads((self.state / "restore-test.json").read_text())
        self.assertEqual(saved["result"], "ok")
        self.assertEqual(saved["dumps"], [newest.name, fresh.name])

    def test_status_shows_the_result(self):
        self.nightly_dump(0.4)
        self.call("restore-test")
        code, out = self.call("status")
        self.assertRegex(out, r"database +restore tested today \(.*\): 1 dump loads")

    def test_status_before_any_test(self):
        code, out = self.call("status")
        self.assertRegex(out, r"database +restore not tested yet")

    def test_a_failure_notifies_and_is_shown(self):
        self.nightly_dump(0.4)
        code, out = self.call("restore-test", problems=["asset: 0 rows restored, 5 in the live database"])
        self.assertEqual(code, 1)
        self.assertEqual(len(self.notices), 1)
        heading, body, critical = self.notices[0]
        self.assertEqual(heading, "Restore test FAILED")
        self.assertIn("asset: 0 rows", body)
        self.assertTrue(critical)
        code, out = self.call("status")
        self.assertRegex(out, r"database +restore test FAILED today \(.*\): .*asset: 0 rows")

    def test_dumps_that_have_stopped_coming_are_a_failure(self):
        self.nightly_dump(5.4)
        code, out = self.call("restore-test")
        self.assertEqual(code, 1)
        self.assertIn("5 days old", self.notices[0][1])

    def test_no_dump_at_all_is_a_failure(self):
        code, out = self.call("restore-test")
        self.assertEqual(code, 1)
        self.assertIn("no dump", self.notices[0][1])
        self.assertEqual(self.tested, [])

    def with_vault(self, answer):
        raw = json.loads(self.config.read_text())
        raw["encrypted"] = [{"name": "papers", "source": str(self.tmp / "papers"),
                             "password_file": str(self.tmp / "password")}]
        self.config.write_text(json.dumps(raw))
        asked = []
        patcher = mock.patch.object(cli.vault, "check",
                                    lambda v, repo: asked.append((v.name, repo)) or answer)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked

    def test_the_encrypted_copy_is_tried_too(self):
        self.nightly_dump(0.4)
        asked = self.with_vault(None)
        code, out = self.call("restore-test")
        self.assertEqual(code, 0)
        self.assertEqual(asked, [("papers", self.state / "encrypted" / "papers")])
        self.assertIn("papers", out)

    def test_an_encrypted_copy_that_does_not_open_is_a_failure(self):
        self.nightly_dump(0.4)
        self.with_vault("papers: restic check ended with code 1")
        code, out = self.call("restore-test")
        self.assertEqual(code, 1)
        self.assertIn("papers: restic check", self.notices[0][1])

    def test_without_the_setting_the_command_says_so(self):
        raw = json.loads(self.config.read_text())
        del raw["restore_test"]
        self.config.write_text(json.dumps(raw))
        code, out = self.call("restore-test")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
