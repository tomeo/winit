"""Compact, read-only list of open pull requests.

Covers the Vartex-AB and Wesports-Scandinavia-AB GitHub organizations through
the existing gh sign-in and GitHub's search API. Each PR takes one line:
short repository name and PR number (ar#145), short author and as much of the
title as fits. Nothing is written to disk and gh is
never allowed to prompt.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time

import fit
from panel import ColoredLine, clean, draw

ORGS = ("Vartex-AB", "Wesports-Scandinavia-AB")
REFRESH_SECONDS = 300
# Short names; anything not listed falls back to the repository without its
# wesports- prefix and to the first five characters of the author.
REPO_SHORT = {"wesports-arena": "ar", "wesports-data": "dt", "robo-mike": "rm", "libellus": "lb",
              "vartex-service": "vs", "vartexapi": "va"}
AUTHOR_SHORT = {"tomeo": "ti", "erikbulowwesports": "eb", "akjellman": "ak"}
REPO_PREFIXES = ("wesports-",)
AUTHOR_CHARS = 5
FIELDS = ('.items[] | {repo: (.repository_url | split("/") | last), author: .user.login,'
          ' title, draft, number, created: .created_at}')


class FetchError(Exception):
    """Fixed, safe UI error without raw API diagnostics."""


def fetch_pulls():
    """Open PRs as dicts, ordered by repository and then oldest first."""
    query = "is:pr is:open draft:false " + " ".join("org:" + org for org in ORGS)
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
    return sorted(pulls, key=lambda p: (repo(p.get("repo")).lower(), str(p.get("created"))))


def author(login):
    login = clean(str(login or "?")).removesuffix("[bot]")
    return AUTHOR_SHORT.get(login.lower(), login[:AUTHOR_CHARS])


def repo(name):
    name = clean(str(name or "?"))
    if name.lower() in REPO_SHORT:
        return REPO_SHORT[name.lower()]
    for prefix in REPO_PREFIXES:
        if name.lower().startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix):]
    return name


# Conventional commit prefixes such as "feat(sites): " or "fix!: " say little in a narrow column.
PREFIX = re.compile(r"^[a-z]+(\([^)]*\))?!?:\s*", re.IGNORECASE)


def title(text):
    text = clean(str(text or ""))
    return PREFIX.sub("", text, count=1) or text or "(no title)"


def fitted(text, width):
    return text if len(text) <= width else text[:max(0, width - 1)].rstrip() + "…"


def lines_for(pulls, error, width, titles_only=False):
    width = max(10, width - 2)
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if pulls is not None else ""), width) + [""]
    if pulls is None:
        if not error:
            lines.append("… Loading")
        return lines
    pulls = [pull for pull in pulls if not pull.get("draft")]
    if not pulls:
        lines.append("✓ No open PRs")
    for pull in pulls:
        number = pull.get("number")
        tag = repo(pull.get("repo")) + (f"#{number}" if isinstance(number, int) else "")
        head = f"{tag} {author(pull.get('author'))}"
        # Only repository and author decide the column width; the title fills the rest.
        text = head if titles_only else fitted(f"{head} {title(pull.get('title'))}", width)
        lines.append(ColoredLine(text, "36"))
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
                fitter.update(lines_for(pulls, error, fit.UNWRAPPED, titles_only=True), lines)
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
