"""Compact, read-only count of open pull requests per GitHub organization.

Uses the existing gh sign-in and GitHub's search API, one count per
organization. Only the counts are shown; nothing is written to disk and gh is
never allowed to prompt.
"""

import argparse
import os
import shutil
import subprocess
import sys
import textwrap
import time

import fit
from panel import ColoredLine, draw

ORGS = (("Vartex", "Vartex-AB"), ("Wesports", "Wesports-Scandinavia-AB"))
REFRESH_SECONDS = 300


class FetchError(Exception):
    """Fixed, safe UI error without raw API diagnostics."""


def open_count(org):
    response = subprocess.run(
        ["gh", "api", "-X", "GET", "search/issues", "-f", f"q=is:pr is:open org:{org}",
         "-f", "per_page=1", "--jq", ".total_count"],
        capture_output=True, text=True, encoding="utf-8", timeout=20,
        stdin=subprocess.DEVNULL, env=dict(os.environ, GH_PROMPT_DISABLED="1"))
    value = response.stdout.strip()
    if response.returncode or not value.isdigit():
        raise FetchError("GitHub unavailable")
    return int(value)


def fetch_counts():
    try:
        return [(name, open_count(org)) for name, org in ORGS]
    except subprocess.TimeoutExpired:
        raise FetchError("Timeout") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("GitHub unavailable") from None


def lines_for(counts, error, width):
    width = max(10, width - 2)
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if counts is not None else ""), width) + [""]
    if counts is None:
        if not error:
            lines.append("… Loading")
        return lines
    for name, count in counts:
        text = f"{count} {'PR' if count == 1 else 'PRs'} {name}"
        lines.append(ColoredLine(text, "36") if count else text)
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
