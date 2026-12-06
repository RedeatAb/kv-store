"""Black-box tests: run main.py as a subprocess and pipe commands in."""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(ROOT, "main.py")


def run(commands: str, cwd: str) -> list[str]:
    """Pipe ``commands`` into the program and return its output lines."""
    result = subprocess.run(
        [sys.executable, MAIN],
        input=commands,
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=10,
        check=True,
    )
    return result.stdout.splitlines()


class CliTest(unittest.TestCase):
    def test_pipe_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run("SET name Ada\nGET name\nEXIT\n", tmp), ["OK", "Ada"])
            self.assertTrue(os.path.exists(os.path.join(tmp, "data.db")))
            self.assertEqual(run("GET name\nEXIT\n", tmp), ["Ada"])

    def test_eof_without_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run("SET a 1\nGET a\n", tmp), ["OK", "1"])

    def test_open_transaction_discarded_on_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            run("BEGIN\nSET a 1\nEXIT\n", tmp)
            self.assertEqual(run("GET a\n", tmp), [""])


if __name__ == "__main__":
    unittest.main()
