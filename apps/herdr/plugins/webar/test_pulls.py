"""Offline tests for the open PR panel; no network or gh calls."""

import json
import subprocess
import unittest
from unittest.mock import patch

import pulls


def gh(stdout, code=0):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr="")


def pr(repo, author, title, created, draft=False, number=1):
    return json.dumps({"repo": repo, "author": author, "title": title,
                       "created": created, "draft": draft, "number": number})


class PullsTests(unittest.TestCase):
    def test_each_pr_shows_repo_author_and_title(self):
        out = "\n".join([pr("libellus", "dependabot[bot]", "Bump x", "2026-12-02", number=7),
                         pr("wesports-arena", "tomeo", "Guard retirement of archived copies", "2026-12-05", number=568),
                         pr("wesports-arena", "erikbulowwesports", "Fix", "2026-12-01", draft=True, number=145)])
        with patch.object(pulls.subprocess, "run", return_value=gh(out + "\n")) as run:
            found = pulls.fetch_pulls()
        self.assertIn("q=is:pr is:open draft:false org:Vartex-AB org:Wesports-Scandinavia-AB", run.call_args.args[0])
        lines = pulls.lines_for(found, None, 30)
        self.assertEqual(lines, ["ar#568 ti Guard retirement…",
                                 "lb#7 depen Bump x"])
        self.assertEqual(lines[0].color, "36")
        self.assertEqual(lines[1].color, "36")
        self.assertTrue(all(len(line) <= 28 for line in lines))
        self.assertEqual(pulls.lines_for(found, None, pulls.fit.UNWRAPPED, titles_only=True),
                         ["ar#568 ti", "lb#7 depen"])

    def test_only_drafts_show_empty_state(self):
        found = [json.loads(pr("wesports-arena", "tomeo", "Draft", "2026-12-01", draft=True))]
        self.assertEqual(pulls.lines_for(found, None, 40), ["✓ No open PRs"])

    def test_commit_prefixes_are_dropped(self):
        self.assertEqual([pulls.title(t) for t in ("feat(spobik): Add x", "fix: y", "chore!: z", "Fix the bug", "feat:", None)],
                         ["Add x", "y", "z", "Fix the bug", "feat:", "(no title)"])

    def test_short_names(self):
        self.assertEqual([pulls.repo(n) for n in ("wesports-arena", "wesports-data", "robo-mike", "wesports-merx", "VartexAPI", "vartex-service", "other-repo")],
                         ["ar", "dt", "rm", "merx", "va", "vs", "other-repo"])
        self.assertEqual([pulls.author(n) for n in ("tomeo", "ErikBulowWesports", "someone")], ["ti", "eb", "someo"])

    def test_no_open_prs(self):
        with patch.object(pulls.subprocess, "run", return_value=gh("")):
            self.assertEqual(pulls.lines_for(pulls.fetch_pulls(), None, 40), ["✓ No open PRs"])

    def test_failures_are_safe_errors(self):
        for response in (gh("", 1), gh("not json")):
            with patch.object(pulls.subprocess, "run", return_value=response):
                with self.assertRaises(pulls.FetchError):
                    pulls.fetch_pulls()

    def test_error_keeps_last_list_marked_stale(self):
        found = [json.loads(pr("wesports-data", "tomeo", "T", "2026-12-01", number=3))]
        lines = pulls.lines_for(found, "GitHub unavailable", 40)
        self.assertEqual(lines[0], "! GitHub unavailable · stale")
        self.assertEqual(lines[2], "dt#3 ti T")
        self.assertEqual(pulls.lines_for(None, None, 40), ["… Loading"])

    def test_external_text_is_sanitized(self):
        found = [{"repo": "a\x1b[2J", "author": "b\x07", "title": "c\x1b]0;x\x07"}]
        self.assertNotIn("\x1b", "".join(pulls.lines_for(found, None, 40)))


if __name__ == "__main__":
    unittest.main()
