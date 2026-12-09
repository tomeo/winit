"""Compact, read-only Site Watch problem URLs for a Herdr terminal pane.

Uses the existing wsg Arena identity. No probes, acknowledgements or changes are
performed. Results stay in memory and requests never initiate interactive login.
"""

import argparse
from datetime import datetime, timezone
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
import urllib.parse

import fit
from panel import ColoredLine, draw

REFRESH_SECONDS = 120
OUTCOMES = {
    "unreachable": (0, "× UNREACHABLE"),
    "content_fail": (0, "× CONTENT"),
    "degraded": (1, "! DEGRADED"),
    "redirected": (1, "! REDIRECT"),
}


class FetchError(Exception):
    """Fixed, safe UI error without raw API diagnostics."""


def is_muted(target, now):
    until = target.get("mutedUntil")
    if not until:
        return False
    try:
        value = datetime.fromisoformat(until.replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value > now
    except (ValueError, TypeError):
        return True


def target_url(target):
    domain = target["domain"]
    if not isinstance(domain, str) or not domain or any(c.isspace() for c in domain):
        raise ValueError("Invalid target domain")
    parsed = urllib.parse.urlsplit("https://" + domain)
    if parsed.hostname != domain.lower() or parsed.username or parsed.password or parsed.path:
        raise ValueError("Invalid target domain")
    # The board's domain/path identify a public target; never expose query secrets.
    path = urllib.parse.urlsplit("/" + str(target.get("path") or "/").lstrip("/")).path
    return urllib.parse.urlunsplit(("https", domain, path, "", ""))


def select_problems(targets, now=None):
    if not isinstance(targets, list):
        raise ValueError("Invalid status board")
    now = now or datetime.now(timezone.utc)
    by_url = {}
    for target in targets:
        if target.get("state") != "active" or target.get("inMaintenance") or is_muted(target, now):
            continue
        outcome = target.get("lastOutcome")
        active_incident = target.get("incidentStatus") in ("open", "acknowledged")
        if outcome == "ok":
            # The latest check passed: an incident Arena has not closed yet is
            # not a current problem.
            continue
        if outcome in OUTCOMES:
            rank, label = OUTCOMES[outcome]
        elif active_incident:
            severity = target.get("incidentSeverity")
            rank, label = (0, "× ACUTE") if severity == "acute" else (1, "! WATCH")
        elif outcome in ("blocked", None):
            # Blocked checks (bot protection, 429) are not counted as down in
            # Arena and raise no alarm, so they are not a problem here either.
            continue
        else:
            rank, label = 2, "! UNKNOWN"
        url = target_url(target)
        status = target.get("lastStatus")
        if isinstance(status, int):
            label += " · " + str(status)
        row = (rank, url, label, status)
        if url not in by_url or row[0] < by_url[url][0]:
            by_url[url] = row
    return sorted(by_url.values())


def fetch_problems():
    try:
        response = subprocess.run(
            ["wsg", "arena", "get", "/api/site-watch/status"],
            capture_output=True, text=True, encoding="utf-8", timeout=12,
            stdin=subprocess.DEVNULL,
            env=dict(os.environ, WSG_ARENA_NO_RELOGIN="1"),
        )
        if response.returncode:
            raise FetchError("Site Watch unavailable")
        data = json.loads(response.stdout)
        return select_problems(data["targets"])
    except subprocess.TimeoutExpired:
        raise FetchError("Timeout") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("Site Watch unavailable") from None


def lines_for(problems, error, width):
    width = max(10, width - 2)
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if problems is not None else ""), width) + [""]
    if problems is None:
        if not error:
            lines.append("… Loading")
        return lines
    if not problems:
        lines.append("No saved issues" if error else "✓ All clear")
    for rank, url, _, status in problems:
        parsed = urllib.parse.urlsplit(url)
        address = parsed.netloc + (parsed.path if parsed.path != "/" else "")
        code = str(status) if isinstance(status, int) and 100 <= status <= 599 else "---"
        lines.append(ColoredLine(f"{code} {address}", "1;31" if rank == 0 else "33"))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    problems, error, next_refresh = None, None, 0
    fitter = fit.Fitter("sites")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            if time.monotonic() >= next_refresh:
                if not args.once:
                    draw(lines_for(problems, error, shutil.get_terminal_size().columns))
                try:
                    problems, error = fetch_problems(), None
                except FetchError as failure:
                    error = str(failure)
                next_refresh = time.monotonic() + REFRESH_SECONDS
            lines = lines_for(problems, error, shutil.get_terminal_size().columns)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if problems is not None:
                fitter.update(lines_for(problems, error, fit.UNWRAPPED))
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
