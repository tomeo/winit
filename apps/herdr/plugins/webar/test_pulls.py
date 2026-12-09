"""Offline tests for the open PR panel; no network or gh calls."""

import subprocess
import unittest
from unittest.mock import patch

import pulls


def gh(stdout, code=0):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr="")


class PullsTests(unittest.TestCase):
    def test_one_line_per_repo_most_first(self):
        urls = "\n".join(["https://api.github.com/repos/Vartex-AB/libellus",
                          "https://api.github.com/repos/Wesports-Scandinavia-AB/arena",
                          "https://api.github.com/repos/Wesports-Scandinavia-AB/arena"])
        with patch.object(pulls.subprocess, "run", return_value=gh(urls + "\n")) as run:
            counts = pulls.fetch_counts()
        self.assertEqual(counts, [(2, "arena"), (1, "libellus")])
        self.assertEqual(pulls.lines_for(counts, None, 40), ["2 arena", "1 libellus"])
        self.assertIn("q=is:pr is:open org:Vartex-AB org:Wesports-Scandinavia-AB", run.call_args.args[0])

    def test_no_open_prs(self):
        with patch.object(pulls.subprocess, "run", return_value=gh("")):
            self.assertEqual(pulls.lines_for(pulls.fetch_counts(), None, 40), ["✓ No open PRs"])

    def test_failure_is_a_safe_error(self):
        with patch.object(pulls.subprocess, "run", return_value=gh("", 1)):
            with self.assertRaises(pulls.FetchError):
                pulls.fetch_counts()

    def test_error_keeps_last_counts_marked_stale(self):
        lines = pulls.lines_for([(3, "arena")], "GitHub unavailable", 40)
        self.assertEqual(lines[0], "! GitHub unavailable · stale")
        self.assertEqual(lines[-1], "3 arena")
        self.assertEqual(pulls.lines_for(None, None, 40), ["… Loading"])


if __name__ == "__main__":
    unittest.main()
