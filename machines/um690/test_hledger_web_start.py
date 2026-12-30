"""hledger-web-start.sh, with stand-ins for hledger-web.

Run from this directory: python3 -m unittest test_hledger_web_start
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "hledger-web-start.sh"
READER = "/nix/store/x-python3/bin/python3 /nix/store/y-client.py"
ARGS = ["--serve", "--allow=add", "--file=/books/a b.journal", "--css=*", ""]


class StartTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def start(self, on_help):
        """Start a fake hledger-web that does `on_help` for --help alone, and
        otherwise records its arguments: (those arguments, stderr)."""
        web = self.tmp / "hledger-web"
        web.write_text("#!/bin/sh\n"
                       f'if [ "$*" = --help ]; then {on_help}; fi\n'
                       f'printf "%s\\0" "$@" > "{self.tmp}/args"\n'
                       "exit 7\n")
        web.chmod(0o755)
        done = subprocess.run(["bash", str(SCRIPT), READER, str(web), *ARGS],
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 7)  # hledger-web's own
        self.assertEqual(done.stdout, "")
        return (self.tmp / "args").read_bytes().decode().split("\0")[:-1], done.stderr

    def test_a_build_that_knows_the_option_gets_it_last(self):
        args, err = self.start("echo '  --css=FILE'; echo '  --receipt-reader=CMD  read'; exit 0")
        self.assertEqual(args, [*ARGS, f"--receipt-reader={READER}"])
        self.assertEqual(err, "")

    def test_an_older_build_starts_without_it(self):
        args, err = self.start("echo '  --css=FILE'; exit 0")
        self.assertEqual(args, ARGS)
        self.assertEqual(len(err.splitlines()), 1)

    def test_a_help_that_fails_or_is_empty_starts_without_it(self):
        for on_help in ("echo ' --receipt-reader=CMD'; echo broken >&2; exit 1", "exit 0"):
            with self.subTest(on_help):
                args, err = self.start(on_help)
                self.assertEqual(args, ARGS)
                self.assertEqual(len(err.splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
