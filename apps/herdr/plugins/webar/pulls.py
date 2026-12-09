"""Compact, read-only list of repositories with open pull requests.

Covers the Vartex-AB and Wesports-Scandinavia-AB GitHub organizations through
the existing gh sign-in and GitHub's search API. One line per repository with
open PRs; nothing is written to disk and gh is never allowed to prompt.
"""

import argparse
from collections import Counter
import os
import shutil
import subprocess
import sys
import textwrap
import time

import fit
from panel import ColoredLine, draw

ORGS = ("Vartex-AB", "Wesports-Scandinavia-AB")
REFRESH_SECONDS = 300


class FetchError(Exception):
    """Fixed, safe UI error without raw API diagnostics."""


def fetch_counts():
    """[(count, repo)] for every repository with open PRs, most first."""
    query = "is:pr is:open " + " ".join("org:" + org for org in ORGS)
    try:
        response = subprocess.run(
            ["gh", "api", "-X", "GET", "search/issues", "--paginate", "-f", "q=" + query,
             "-f", "per_page=100", "--jq", ".items[].repository_url"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
            stdin=subprocess.DEVNULL, env=dict(os.environ, GH_PROMPT_DISABLED="1"))
    except subprocess.TimeoutExpired:
        raise FetchError("Timeout") from None
    except Exception:
        raise FetchError("GitHub unavailable") from None
    if response.returncode:
        raise FetchError("GitHub unavailable")
    repos = Counter(url.rstrip("/").rsplit("/", 1)[-1] for url in response.stdout.split())
    return sorted(((count, repo) for repo, count in repos.items()), key=lambda r: (-r[0], r[1].lower()))


def lines_for(counts, error, width):
    width = max(10, width - 2)
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if counts is not None else ""), width) + [""]
    if counts is None:
        if not error:
            lines.append("… Loading")
        return lines
    if not counts:
        lines.append("✓ No open PRs")
    for count, repo in counts:
        lines.append(ColoredLine(f"{count} {repo}", "36"))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    counts, error, next_refresh = None, None, 0
    fitter = fit.Fitter("prs")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            if time.monotonic() >= next_refresh:
                if not args.once:
                    draw(lines_for(counts, error, shutil.get_terminal_size().columns))
                try:
                    counts, error = fetch_counts(), None
                except FetchError as failure:
                    error = str(failure)
                next_refresh = time.monotonic() + REFRESH_SECONDS
            lines = lines_for(counts, error, shutil.get_terminal_size().columns)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if counts is not None:
                fitter.update(lines_for(counts, error, fit.UNWRAPPED))
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
