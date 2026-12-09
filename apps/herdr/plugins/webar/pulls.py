"""Compact, read-only list of open pull requests.

Covers the Vartex-AB and Wesports-Scandinavia-AB GitHub organizations through
the existing gh sign-in and GitHub's search API. Each PR shows its repository
and author, with the title wrapped beneath. Nothing is written to disk and gh
is never allowed to prompt.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time

import fit
from panel import ColoredLine, clean, draw

ORGS = ("Vartex-AB", "Wesports-Scandinavia-AB")
REFRESH_SECONDS = 300
FIELDS = ('.items[] | {repo: (.repository_url | split("/") | last), author: .user.login,'
          ' title, draft, number, created: .created_at}')


class FetchError(Exception):
    """Fixed, safe UI error without raw API diagnostics."""


def fetch_pulls():
    """Open PRs as dicts, ordered by repository and then oldest first."""
    query = "is:pr is:open " + " ".join("org:" + org for org in ORGS)
    try:
        response = subprocess.run(
            ["gh", "api", "-X", "GET", "search/issues", "--paginate", "-f", "q=" + query,
             "-f", "per_page=100", "--jq", FIELDS],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
            stdin=subprocess.DEVNULL, env=dict(os.environ, GH_PROMPT_DISABLED="1"))
        if response.returncode:
            raise FetchError("GitHub unavailable")
        pulls = [json.loads(line) for line in response.stdout.splitlines() if line.strip()]
        if not all(isinstance(pull, dict) for pull in pulls):
            raise FetchError("GitHub unavailable")
    except subprocess.TimeoutExpired:
        raise FetchError("Timeout") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("GitHub unavailable") from None
    return sorted(pulls, key=lambda p: (str(p.get("repo")).lower(), str(p.get("created"))))


def author(login):
    return clean(str(login or "?")).removesuffix("[bot]")


def lines_for(pulls, error, width, titles_only=False):
    width = max(10, width - 2)
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if pulls is not None else ""), width) + [""]
    if pulls is None:
        if not error:
            lines.append("… Loading")
        return lines
    if not pulls:
        lines.append("✓ No open PRs")
    for index, pull in enumerate(pulls):
        if index and not titles_only:
            lines.append("")
        head = f"{clean(pull.get('repo') or '?')} · {author(pull.get('author'))}"
        lines.append(ColoredLine(head, "2" if pull.get("draft") else "36"))
        if not titles_only:
            title = clean(pull.get("title") or "(no title)")
            lines += ["  " + part for part in textwrap.wrap(title, max(1, width - 2))]
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    pulls, error, next_refresh = None, None, 0
    fitter = fit.Fitter("prs")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            if time.monotonic() >= next_refresh:
                if not args.once:
                    draw(lines_for(pulls, error, shutil.get_terminal_size().columns))
                try:
                    pulls, error = fetch_pulls(), None
                except FetchError as failure:
                    error = str(failure)
                next_refresh = time.monotonic() + REFRESH_SECONDS
            lines = lines_for(pulls, error, shutil.get_terminal_size().columns)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if pulls is not None:
                # Titles wrap; only repository and author decide the column width.
                fitter.update(lines_for(pulls, error, fit.UNWRAPPED, titles_only=True))
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
