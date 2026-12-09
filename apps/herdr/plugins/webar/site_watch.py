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


def parse_utc(value):
    """Arena stores SQLite UTC timestamps such as 2026-10-27 21:26:08."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def opened_by_target(incidents):
    """Earliest openedAt per target among unresolved incidents."""
    opened = {}
    for incident in incidents if isinstance(incidents, list) else []:
        if not isinstance(incident, dict) or incident.get("status") not in ("open", "acknowledged"):
            continue
        moment, target = parse_utc(incident.get("openedAt")), incident.get("targetId")
        if target and moment and (target not in opened or moment < opened[target]):
            opened[target] = moment
    return opened


def age(seconds):
    minutes = int(max(0, seconds) // 60)
    if minutes < 1:
        return "<1m"
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 48 * 60:
        return f"{minutes // 60}h"
    return f"{minutes // 1440}d"


class FirstSeen:
    """When this panel first saw each problem URL, kept in memory only.

    Used for problems without an Arena incident. A problem already present on
    the first fetch is at least that old, so it is marked as a lower bound.
    """

    def __init__(self):
        self.since, self.started = {}, False

    def update(self, problems, now):
        current = {row[1] for row in problems}
        self.since = {url: value for url, value in self.since.items() if url in current}
        for url in current:
            self.since.setdefault(url, (now, not self.started))
        self.started = True


def select_problems(targets, now=None, opened=None):
    if not isinstance(targets, list):
        raise ValueError("Invalid status board")
    now = now or datetime.now(timezone.utc)
    opened = opened or {}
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
        since = opened.get(target.get("targetId"))
        row = (rank, url, label, status, since)
        if url not in by_url or row[0] < by_url[url][0]:
            known = by_url.get(url, row)[4]
            by_url[url] = row[:4] + (min(filter(None, (since, known)), default=None),)
        elif since and (by_url[url][4] is None or since < by_url[url][4]):
            by_url[url] = by_url[url][:4] + (since,)
    return sorted(by_url.values(), key=lambda row: row[:2])


def arena_get(path):
    return subprocess.run(
        ["wsg", "arena", "get", path],
        capture_output=True, text=True, encoding="utf-8", timeout=12,
        stdin=subprocess.DEVNULL,
        env=dict(os.environ, WSG_ARENA_NO_RELOGIN="1"),
    )


def incident_openings():
    """Incident start times only add the age; a failure here hides nothing."""
    try:
        response = arena_get("/api/site-watch/incidents?status=active")
        if response.returncode:
            return {}
        return opened_by_target(json.loads(response.stdout).get("incidents"))
    except Exception:
        return {}


def fetch_problems():
    try:
        response = arena_get("/api/site-watch/status")
        if response.returncode:
            raise FetchError("Site Watch unavailable")
        data = json.loads(response.stdout)
        targets = data["targets"]
        return select_problems(targets, opened=incident_openings())
    except subprocess.TimeoutExpired:
        raise FetchError("Timeout") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("Site Watch unavailable") from None


def lines_for(problems, error, width, now=None, seen=None):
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
    now = now or datetime.now(timezone.utc)
    seen = seen or {}
    for rank, url, _, status, opened in problems:
        parsed = urllib.parse.urlsplit(url)
        address = parsed.netloc + (parsed.path if parsed.path != "/" else "")
        code = str(status) if isinstance(status, int) and 100 <= status <= 599 else "---"
        since, lower_bound = (opened, False) if opened else seen.get(url, (None, False))
        known = (" " + ("≥" if lower_bound else "") + age((now - since).total_seconds())) if since else ""
        lines.append(ColoredLine(f"{code} {address}{known}", "1;31" if rank == 0 else "33"))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    problems, error, next_refresh = None, None, 0
    seen = FirstSeen()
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
                    seen.update(problems, datetime.now(timezone.utc))
                except FetchError as failure:
                    error = str(failure)
                next_refresh = time.monotonic() + REFRESH_SECONDS
            now = datetime.now(timezone.utc)
            lines = lines_for(problems, error, shutil.get_terminal_size().columns, now, seen.since)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if problems is not None:
                fitter.update(lines_for(problems, error, fit.UNWRAPPED, now, seen.since), lines)
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
