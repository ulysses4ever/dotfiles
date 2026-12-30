"""hledger-deploy.sh with real git repositories, and stand-ins for all that
would build or change the system.

Run from this directory: python3 -m unittest test_hledger_deploy
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "hledger-deploy.sh"
SYSTEM = "/nix/store/aaa-nixos-system"


def lock(rev, other="1"):
    return json.dumps({"nodes": {"hledger-src": {"locked": {"rev": rev}, "original": {}},
                                 "nixpkgs": {"locked": {"rev": other}}}}, indent=2) + "\n"


class DeployTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.dotfiles, self.fork, self.bin = (self.tmp / d for d in ("dotfiles", "fork", "bin"))
        self.log = self.tmp / "log"
        self.log.write_text("")
        self.env = {
            **os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
            "HLEDGER_DEPLOY_DOTFILES": str(self.dotfiles), "HLEDGER_DEPLOY_FORK": str(self.fork),
            "HLEDGER_DEPLOY_BRANCH": "phone", "HLEDGER_DEPLOY_HOST": "box",
        }

        self.git(None, "init", "-q", "-b", "phone", str(self.fork))
        (self.fork / "Main.hs").write_text("one")
        self.old = self.commit(self.fork, "first")
        (self.fork / "Main.hs").write_text("two")
        self.rev = self.commit(self.fork, "web: a \"quoted\" $subject")

        self.git(None, "init", "-q", "-b", "main", str(self.dotfiles))
        (self.dotfiles / "flake.lock").write_text(lock(self.old))
        (self.dotfiles / "a.nix").write_text("a")
        (self.dotfiles / "b.nix").write_text("b")
        self.head = self.commit(self.dotfiles, "dotfiles")

        self.bin.mkdir()
        self.built = self.tmp / "built"
        self.fake("hledger-web", "echo 'a test line'", where=self.built / "bin")
        self.updated = self.tmp / "updated.lock"  # what `nix flake update` makes of the lock
        self.updated.write_text(lock(self.rev))
        self.fake("nix", f'''case "$1" in
            eval) echo {SYSTEM};;
            build) echo "{self.built}";;
            flake) cat "{self.updated}" > "{self.dotfiles}/flake.lock";;
            esac''')
        self.fake("sudo", 'exec "$@"')
        self.fake("nixos-rebuild", "exit 0")
        self.fake("readlink", f"echo {SYSTEM}")
        self.fake("systemctl", f'''case "$1" in
            is-active) echo active; echo active;;
            show) echo "{{ path={self.built}/bin/hledger-web ; argv[]=x }}";;
            esac''')

    def fake(self, name, does, where=None):
        path = (where or self.bin) / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n{does}\n')
        path.chmod(0o755)

    def git(self, repo, *args):
        where = ["-C", str(repo)] if repo else []
        return subprocess.run(["git", *where, *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo, message):
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)
        return self.git(repo, "rev-parse", "HEAD")

    def deploy(self, *args):
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env, cwd=self.tmp,
                              capture_output=True, text=True, timeout=60)

    def ran(self, start):
        return [line for line in self.log.read_text().splitlines() if line.startswith(start)]

    def lock_now(self):
        return (self.dotfiles / "flake.lock").read_text()

    def assert_untouched(self):
        self.assertEqual(self.git(self.dotfiles, "rev-parse", "HEAD"), self.head)
        self.assertEqual(self.lock_now(), lock(self.old))
        self.assertEqual(self.ran("sudo") + self.ran("nixos-rebuild"), [])

    def assert_refused(self, done, why):
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(why, done.stderr)

    def test_a_changed_lock_is_refused(self):
        for stage in (False, True):
            with self.subTest(staged=stage):
                (self.dotfiles / "flake.lock").write_text(lock(self.old, other="2"))
                if stage:
                    self.git(self.dotfiles, "add", "flake.lock")
                self.assert_refused(self.deploy("--with-pending"), "flake.lock")
                self.assertEqual(self.log.read_text(), "")
                self.assertEqual(self.lock_now(), lock(self.old, other="2"))

    def test_already_at_that_commit(self):
        (self.dotfiles / "flake.lock").write_text(lock(self.rev))
        head = self.commit(self.dotfiles, "pinned")
        done = self.deploy()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("already", done.stdout)
        self.assertEqual(self.log.read_text(), "")
        self.assertEqual(self.git(self.dotfiles, "rev-parse", "HEAD"), head)

    def test_other_changes_waiting_are_refused_unless_asked_for(self):
        self.fake("readlink", "echo /nix/store/bbb-another-system")
        self.assert_refused(self.deploy(), "--with-pending")
        self.assert_untouched()
        self.assertEqual(self.ran("nix build"), [])
        done = self.deploy("--with-pending")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.ran("nixos-rebuild")), 1)

    def test_a_system_that_does_not_evaluate_is_refused(self):
        self.fake("nix", "exit 1")
        self.assert_refused(self.deploy(), "evaluate")
        self.assert_untouched()

    def test_a_build_that_fails(self):
        self.fake("nix", f'[ "$1" = eval ] && echo {SYSTEM} || exit 1')
        self.assert_refused(self.deploy(), "build")
        self.assert_untouched()

    def test_tests_that_fail(self):
        self.fake("hledger-web", "seq 100; echo 'broken here' >&2; exit 1", where=self.built / "bin")
        done = self.deploy()
        self.assert_refused(done, "tests failed")
        self.assertIn("broken here", done.stdout + done.stderr)
        self.assertNotIn("\n60\n", done.stdout + done.stderr)
        self.assert_untouched()
        self.assertEqual(self.ran("nix flake"), [])

    def test_a_good_deploy(self):
        (self.dotfiles / "a.nix").write_text("staged")
        self.git(self.dotfiles, "add", "a.nix")
        (self.dotfiles / "b.nix").write_text("modified")
        (self.dotfiles / "c.nix").write_text("untracked")
        before = self.git(self.dotfiles, "status", "--porcelain")
        (self.fork / "Main.hs").write_text("three")

        done = self.deploy()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("uncommitted", done.stdout)
        package = "nixosConfigurations.box.config.system.build"
        old_flake = f"git+file://{self.dotfiles}?rev={self.head}#{package}"
        self.assertEqual(self.ran("nix eval"), [f"nix eval --raw {old_flake}.toplevel.outPath"])
        self.assertEqual(self.ran("nix build"), [
            f"nix build --no-link --print-out-paths {old_flake}.hledger-web --override-input "
            f"hledger-src git+file://{self.fork}?ref=phone&rev={self.rev}"])
        self.assertEqual(self.ran("hledger-web"), ["hledger-web --test"])

        new = self.git(self.dotfiles, "rev-parse", "HEAD")
        self.assertEqual(self.git(self.dotfiles, "rev-parse", "HEAD^"), self.head)
        self.assertEqual(self.git(self.dotfiles, "show", "--format=", "--name-only", "HEAD"), "flake.lock")
        self.assertEqual(self.git(self.dotfiles, "log", "-1", "--format=%B"),
                         f'um690: hledger-web at {self.rev[:9]} (web: a "quoted" $subject)')
        self.assertEqual(self.lock_now(), lock(self.rev))
        self.assertEqual(self.git(self.dotfiles, "status", "--porcelain"), before)
        self.assertEqual(self.ran("sudo"), [
            f"sudo nixos-rebuild switch --flake git+file://{self.dotfiles}?rev={new}#box"])
        self.assertIn("active", done.stdout)
        self.assertIn(str(self.built), done.stdout)

    def test_a_lock_that_came_out_wrong_is_put_back(self):
        for wrong in (lock(self.old, other="2"), lock("f" * 40), lock(self.rev, other="2"), "not json"):
            with self.subTest(wrong):
                self.updated.write_text(wrong)
                self.assert_refused(self.deploy(), "flake.lock")
                self.assert_untouched()

    def test_a_commit_that_fails_puts_the_lock_back(self):
        hook = self.dotfiles / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.assert_refused(self.deploy(), "commit")
        self.assert_untouched()
        self.assertEqual(self.git(self.dotfiles, "status", "--porcelain"), "")

    def test_a_commit_made_meanwhile_is_not_switched_to(self):
        self.fake("hledger-web", f'git -C "{self.dotfiles}" commit -q --allow-empty -m other', where=self.built / "bin")
        self.assert_refused(self.deploy(), "meanwhile")
        self.assertEqual(self.lock_now(), lock(self.old))
        self.assertEqual(self.ran("nix flake") + self.ran("sudo"), [])

    def test_a_switch_that_fails(self):
        (self.dotfiles / "a.nix").write_text("staged")
        self.git(self.dotfiles, "add", "a.nix")
        self.fake("nixos-rebuild", "exit 4")
        done = self.deploy()
        self.assert_refused(done, "--rollback")
        self.assertEqual(self.lock_now(), lock(self.old))
        self.assertEqual(self.git(self.dotfiles, "log", "--format=%s", "-2").splitlines(), [
            f"um690: hledger-web back at {self.old[:9]}, the switch failed",
            f'um690: hledger-web at {self.rev[:9]} (web: a "quoted" $subject)'])
        self.assertEqual(self.git(self.dotfiles, "show", "--format=", "--name-only", "HEAD"), "flake.lock")
        self.assertEqual(self.git(self.dotfiles, "status", "--porcelain"), "M  a.nix")

    def test_a_service_that_is_down_after_the_switch_is_a_failure(self):
        self.fake("systemctl", "echo active; echo failed; exit 3")
        self.assert_refused(self.deploy(), "--rollback")
        self.assertEqual(self.lock_now(), lock(self.rev))

    def test_an_unknown_argument(self):
        self.assert_refused(self.deploy("--force"), "--with-pending")
        self.assertEqual(self.log.read_text(), "")


if __name__ == "__main__":
    unittest.main()
