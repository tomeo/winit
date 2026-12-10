"""Compact, read-only Vartex Pulse verdict for a Herdr terminal pane.

Reads pulse.vartex.se/api/summary with the existing wsg Arena sign-in as a
bearer token. Shows one green line when every area is within limits, otherwise
one line per area that needs attention. Nothing is written to disk and requests
never start an interactive sign-in.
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
import urllib.error
import urllib.request

import fit
from panel import ColoredLine, clean, draw, styled_line

SUMMARY_URL = "https://pulse.vartex.se/api/summary"
REFRESH_SECONDS = 120
USER_AGENT = "webar-pulse/1.0"
STATUS_BADGE = "1;97;41"
MARKS = {"issue": ("×", "1;31"), "unknown": ("?", "33")}


class FetchError(Exception):
    """Fixed, safe UI error without raw API diagnostics."""


def arena_token():
    response = subprocess.run(["wsg", "arena", "token"], capture_output=True, text=True,
                              encoding="utf-8", timeout=12, stdin=subprocess.DEVNULL,
                              env=dict(os.environ, WSG_ARENA_NO_RELOGIN="1"))
    token = response.stdout.strip()
    if response.returncode or not token or any(c.isspace() for c in token):
        raise FetchError("Arena sign-in needed")
    return token


def fetch_summary():
    try:
        request = urllib.request.Request(SUMMARY_URL, headers={
            "Authorization": "Bearer " + arena_token(),
            "Accept": "application/json", "User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(1_048_577)
        if len(body) > 1_048_576:
            raise FetchError("Pulse unavailable")
        data = json.loads(body)
        if not isinstance(data.get("panels"), list):
            raise FetchError("Pulse unavailable")
        return data
    except urllib.error.HTTPError as failure:
        raise FetchError("Pulse access denied" if failure.code in (401, 403) else "Pulse unavailable") from None
    except subprocess.TimeoutExpired:
        raise FetchError("Timeout") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("Pulse unavailable") from None


def problems(data):
    """(mark, color, title, summary) for every flow area that is not OK, worst first.

    Pulse's per-order exceptions (order matching) are left out on purpose: the
    panel is for general flow stops, not single orders.
    """
    rows = []
    for panel in data.get("panels") or []:
        if not isinstance(panel, dict) or panel.get("state") == "ok":
            continue
        state = panel.get("state")
        if panel.get("advisory"):
            mark, color, rank = "!", "33", 2
        elif state in MARKS:
            (mark, color), rank = MARKS[state], 0 if state == "issue" else 1
        else:
            mark, color, rank = "?", "33", 1
        rows.append((rank, mark, color, clean(panel.get("title") or "?"), clean(panel.get("summary") or "")))
    return [row[1:] for row in sorted(rows, key=lambda row: row[0])]


def services(summary):
    """'Cloudflare (degraded), OpenAI' -> [('Cloudflare', 'degraded'), ('OpenAI', '')]."""
    result = []
    for part in re.split(r",\s*(?![^()]*\))", summary):
        match = re.fullmatch(r"\s*(.*?)\s*(?:\(([^)]*)\))?\s*", part)
        if match and match.group(1):
            result.append((match.group(1), (match.group(2) or "").strip()))
    return result


def lines_for(data, error, width, titles_only=False):
    width = max(10, width - 2)
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if data is not None else ""), width) + [""]
    if data is None:
        if not error:
            lines.append("… Loading")
        return lines
    rows = problems(data)
    if not rows:
        lines.append("✓ Order flow OK")
    for mark, color, title, summary in rows:
        if mark == "!":
            # Third parties: no heading, one short grey line per service.
            for name, status in services(summary):
                status = status[:3].upper()
                lines.append(ColoredLine(f"{status} {name}" if status else name,
                                         "90", status, STATUS_BADGE))
            continue
        lines.append(ColoredLine(f"{mark} {title}", color))
        if summary and not titles_only:
            lines += ["  " + part for part in textwrap.wrap(summary, max(1, width - 2))]
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    data, error, next_refresh = None, None, 0
    fitter = fit.Fitter("pulse")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            if time.monotonic() >= next_refresh:
                if not args.once:
                    draw(lines_for(data, error, shutil.get_terminal_size().columns))
                try:
                    data, error = fetch_summary(), None
                except FetchError as failure:
                    error = str(failure)
                next_refresh = time.monotonic() + REFRESH_SECONDS
            lines = lines_for(data, error, shutil.get_terminal_size().columns)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if data is not None:
                # Summaries wrap; only the area titles decide the column width.
                fitter.update(lines_for(data, error, fit.UNWRAPPED, titles_only=True), lines)
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
