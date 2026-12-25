"""Tests for calamares-mask-log.py: the password hash leaves the log, nothing else does."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "maze-installer"
SCRIPT = ROOT / "usr/local/share/maze/calamares-mask-log.py"
LINE = '.. Running "usermod" "-p" "{}" "{}" \n'


class TestMaskLog(unittest.TestCase):
    def run_on(self, path):
        return subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True)

    def test_hash_is_masked_in_place_while_the_log_is_open(self):
        secret = "$y$j9T$abcDEF./12$" + "x" * 43
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "session.log"
            before = "before ç\n" + LINE.format(secret, "ali") + LINE.format("!", "root")
            log.write_text(before)
            with open(log, "a") as calamares:
                r = self.run_on(log)
                calamares.write("after\n")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("1 password hash", r.stdout)
            self.assertEqual(log.read_text(), before.replace(secret, "*" * len(secret)) + "after\n")

    def test_missing_log_is_reported(self):
        self.assertEqual(self.run_on("/nonexistent/session.log").returncode, 1)

    def test_runs_right_after_users(self):
        seq = [l.split("#")[0].strip() for l in (ROOT / "etc/calamares/settings.conf").read_text().splitlines()]
        execs = seq[seq.index("- exec:"):]
        self.assertEqual(execs[execs.index("- users") + 1], "- shellprocess@masklog")


if __name__ == "__main__":
    unittest.main()
