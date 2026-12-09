"""Offline tests for the open PR panel; no network or gh calls."""

import json
import subprocess
import unittest
from unittest.mock import patch

import pulls


def gh(stdout, code=0):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr="")


def pr(repo, author, title, created, draft=False):
    return json.dumps({"repo": repo, "author": author, "title": title,
                       "created": created, "draft": draft, "number": 1})


class PullsTests(unittest.TestCase):
    def test_each_pr_shows_repo_author_and_title(self):
        out = "\n".join([pr("libellus", "dependabot[bot]", "Bump x", "2026-12-02"),
                         pr("wesports-arena", "tomeo", "Guard retirement of archived copies", "2026-12-05"),
                         pr("arena", "anna", "Fix", "2026-12-01", draft=True)])
        with patch.object(pulls.subprocess, "run", return_value=gh(out + "\n")) as run:
            found = pulls.fetch_pulls()
        self.assertIn("q=is:pr is:open org:Vartex-AB org:Wesports-Scandinavia-AB", run.call_args.args[0])
        lines = pulls.lines_for(found, None, 30)
        self.assertEqual(lines, ["arena anna Fix",
                                 "arena tomeo Guard retiremen…",
                                 "libellus depen Bump x"])
        self.assertEqual(lines[0].color, "2")
        self.assertEqual(lines[1].color, "36")
        self.assertTrue(all(len(line) <= 28 for line in lines))
        self.assertEqual(pulls.lines_for(found, None, pulls.fit.UNWRAPPED, titles_only=True),
                         ["arena anna", "arena tomeo", "libellus depen"])

    def test_no_open_prs(self):
        with patch.object(pulls.subprocess, "run", return_value=gh("")):
            self.assertEqual(pulls.lines_for(pulls.fetch_pulls(), None, 40), ["✓ No open PRs"])

    def test_failures_are_safe_errors(self):
        for response in (gh("", 1), gh("not json")):
            with patch.object(pulls.subprocess, "run", return_value=response):
                with self.assertRaises(pulls.FetchError):
                    pulls.fetch_pulls()

    def test_error_keeps_last_list_marked_stale(self):
        found = [json.loads(pr("arena", "tomeo", "T", "2026-12-01"))]
        lines = pulls.lines_for(found, "GitHub unavailable", 40)
        self.assertEqual(lines[0], "! GitHub unavailable · stale")
        self.assertEqual(lines[2], "arena tomeo T")
        self.assertEqual(pulls.lines_for(None, None, 40), ["… Loading"])

    def test_external_text_is_sanitized(self):
        found = [{"repo": "a\x1b[2J", "author": "b\x07", "title": "c\x1b]0;x\x07"}]
        self.assertNotIn("\x1b", "".join(pulls.lines_for(found, None, 40)))


if __name__ == "__main__":
    unittest.main()
