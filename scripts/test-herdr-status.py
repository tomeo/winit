"""Regression checks for Herdr status failures and timeout cleanup.

Run with: python scripts/test-herdr-status.py
No network or live mail/calendar access is used.
"""

import contextlib
import io
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

BIN = Path(__file__).resolve().parents[1] / "apps/herdr/bin"


def load(name):
    return runpy.run_path(str(BIN / name))


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.wrapper = load("status-entry")["render"]
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.wrapper.__globals__["__file__"] = str(self.root / "status-entry")

    def provider(self, source):
        (self.root / "inkorgen").write_text(source, encoding="utf-8")

    def test_success_and_empty_results(self):
        self.provider('print("Inbox 12")')
        self.assertEqual(self.wrapper("inkorgen"), "Inbox 12")
        self.provider('pass')
        self.assertEqual(self.wrapper("inkorgen"), "")

    def test_failure_does_not_expose_stderr_or_partial_stdout(self):
        self.provider('import sys; print("partial data"); print("private detail", file=sys.stderr); sys.exit(1)')
        self.assertEqual(self.wrapper("inkorgen"), "⚠ Inkorg: hämtningsfel")

    def test_missing_provider(self):
        self.assertEqual(self.wrapper("inkorgen"), "⚠ Inkorg: hämtningsfel")

    def test_timeout_stops_provider_and_children(self):
        marker = self.root / "orphan.txt"
        child = f"import time; from pathlib import Path; time.sleep(1.5); Path({str(marker)!r}).touch(); time.sleep(10)"
        self.provider(f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{child!r}]); time.sleep(10)")
        self.assertEqual(self.wrapper("inkorgen", timeout=0.8), "⚠ Inkorg: timeout")
        time.sleep(1.6)
        self.assertFalse(marker.exists(), "Timed-out provider left a running child")

    def test_provider_failures_exit_nonzero(self):
        for name in ("agenterna", "trycket", "aktiva-larm", "inkorgen", "nasta-mote"):
            with self.subTest(name=name):
                with patch("subprocess.run", side_effect=RuntimeError("simulated failure")), patch("ctypes.windll.kernel32.GlobalMemoryStatusEx", side_effect=OSError("simulated failure")), patch.object(sys, "argv", [name]):
                    with self.assertRaises(SystemExit) as failure:
                        runpy.run_path(str(BIN / name), run_name="__main__")
                    self.assertNotEqual(failure.exception.code, 0)

    def test_site_watch_partial_data(self):
        main = load("aktiva-larm")["main"]
        main.__globals__["incidents"] = lambda: []
        def fail():
            raise RuntimeError("private detail")
        main.__globals__["blocked"] = fail
        with patch.object(sys, "argv", ["aktiva-larm"]), contextlib.redirect_stdout(io.StringIO()) as output:
            main()
        self.assertIn("⚠ Site Watch: delvis data", output.getvalue())
        self.assertNotIn("private detail", output.getvalue())


if __name__ == "__main__":
    unittest.main()
