"""Offline tests for the PR count panel; no network or gh calls."""

import subprocess
import unittest
from unittest.mock import patch

import pulls


class PullsTests(unittest.TestCase):
    def test_counts_per_org(self):
        lines = pulls.lines_for([("Vartex", 2), ("Wesports", 1)], None, 40)
        self.assertEqual(lines, ["2 PRs Vartex", "1 PR Wesports"])

    def test_zero_is_shown_uncolored(self):
        lines = pulls.lines_for([("Vartex", 0)], None, 40)
        self.assertEqual(lines, ["0 PRs Vartex"])
        self.assertFalse(isinstance(lines[0], pulls.ColoredLine))

    def test_error_keeps_last_counts_marked_stale(self):
        lines = pulls.lines_for([("Vartex", 3)], "GitHub unavailable", 40)
        self.assertEqual(lines[0], "! GitHub unavailable · stale")
        self.assertEqual(lines[-1], "3 PRs Vartex")
        self.assertEqual(pulls.lines_for(None, None, 40), ["… Loading"])

    def test_queries_each_org_and_rejects_bad_output(self):
        done = subprocess.CompletedProcess([], 0, stdout="4\n", stderr="")
        with patch.object(pulls.subprocess, "run", return_value=done) as run:
            self.assertEqual(pulls.fetch_counts(), [("Vartex", 4), ("Wesports", 4)])
        queries = [call.args[0][call.args[0].index("-f") + 1] for call in run.call_args_list]
        self.assertEqual(queries, ["q=is:pr is:open org:Vartex-AB",
                                   "q=is:pr is:open org:Wesports-Scandinavia-AB"])
        bad = subprocess.CompletedProcess([], 1, stdout="", stderr="auth")
        with patch.object(pulls.subprocess, "run", return_value=bad):
            with self.assertRaises(pulls.FetchError):
                pulls.fetch_counts()


if __name__ == "__main__":
    unittest.main()
