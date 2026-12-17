"""Compact, read-only Vartex Pulse verdict for a Herdr terminal pane.

Reads pulse.vartex.se/api/summary with the existing wsg Arena sign-in as a
bearer token. Shows one green line when every area is within limits, otherwise
one line per area that needs attention. Nothing is written to disk and requests
never start an interactive sign-in.
"""

import argparse
import json
import os
from datetime import datetime
from pathlib import Path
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
SYNC_URL = "https://pulse.vartex.se/api/sync-apps"
SINCE_FILE = "pulse-since.json"
# Pulse's process checks (src/shared/syncApps.ts): id, job name, panel, kind.
SYNC_APPS = [
    ("e37-outdoor", "E37SVC$wesportsoutdoor", "imports", "service"),
    ("e37-fitness", "E37SVC$träningsmaskiner", "imports", "service"),
    ("garp-split", "SplitGarpE37Service", "imports", "service"),
    ("garp-e37", "GarpE37Service", "imports", "service"),
    ("garp-zid", "GarpZidE37Service", "imports", "service"),
    ("ongoing-main", "Ongoing_Hästveda", "transfer", "task"),
    ("ongoing-b2b", "Ongoing_Hästveda_B2B", "transfer", "task"),
    ("ongoing-incoming", "Ongoing_Hästveda_INCOMING", "feedback", "task"),
    ("ongoing-returns", "Ongoing_Hästveda_RETURNS", "feedback", "task"),
]
FRESH_SECONDS = 15 * 60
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


def get_json(url, token):
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        body = response.read(1_048_577)
    if len(body) > 1_048_576:
        raise FetchError("Pulse unavailable")
    return json.loads(body)


def fetch_summary():
    try:
        token = arena_token()
        data = get_json(SUMMARY_URL, token)
        if not isinstance(data, dict) or not isinstance(data.get("panels"), list):
            raise FetchError("Pulse unavailable")
        try:
            # Process detail is best effort: without it the summary line stays.
            data["sync"] = get_json(SYNC_URL, token)
        except Exception:
            data["sync"] = None
        return data
    except urllib.error.HTTPError as failure:
        raise FetchError("Pulse access denied" if failure.code in (401, 403) else "Pulse unavailable") from None
    except subprocess.TimeoutExpired:
        raise FetchError("Timeout") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("Pulse unavailable") from None


def parse_time(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def sync_problems(sync, now):
    """(panel, id, name, state, last_run) for every process check that is not OK.

    Mirrors syncChecks in Pulse so the panel names the same processes Pulse counts.
    """
    hosts = {h.get("host"): h for h in (sync or {}).get("hosts") or [] if isinstance(h, dict)}
    host_of = {"service": "erp", "task": "integration"}
    result = []
    for app_id, name, panel, kind in SYNC_APPS:
        report = hosts.get(host_of[kind]) or {}
        row = next((c for c in report.get("components") or [] if isinstance(c, dict) and c.get("id") == app_id), None)
        seen, received = parse_time(report.get("observedAt")), parse_time(report.get("receivedAt"))
        state, last = "unknown", None
        if row and seen and received and abs(now - seen) <= FRESH_SECONDS and abs(now - received) <= FRESH_SECONDS:
            status = row.get("state")
            if kind == "service":
                state = "ok" if status == "Running" else "issue" if status == "Stopped" else "unknown"
            else:
                last, limit, code = parse_time(row.get("lastRunAt")), row.get("runLimitSeconds"), row.get("result")
                if row.get("enabled") is False or status == "Disabled":
                    state = "issue"
                elif row.get("enabled") is not True or last is None or last - now > 60:
                    state = "unknown"
                elif status == "Running" and limit and seen - last > limit:
                    state = "issue"
                elif status == "Running":
                    state = "ok"
                elif code not in (None, 0):
                    state = "issue"
                elif status == "Ready" and code == 0:
                    state = "ok"
        if state != "ok":
            result.append((panel, app_id, name, state, last))
    return result


def track(found, now, path=None):
    """{id: since}: when each failing process was first seen failing.

    Pulse keeps no history, so the panel remembers it. A failed task counts
    from its last run; anything else from the first time it was seen.
    """
    known = {}
    if path:
        try:
            known = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
    since = {}
    for _panel, app_id, _name, _state, last in found:
        old = known.get(app_id)
        since[app_id] = old if isinstance(old, (int, float)) else min(now, last) if last else now
    if path and since != known:
        try:
            Path(path).write_text(json.dumps(since), encoding="utf-8")
        except OSError:
            pass
    return since


def age(seconds):
    minutes = max(0, int(seconds // 60))
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 48 * 60:
        return f"{minutes // 60}h"
    return f"{minutes // 1440}d"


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
        rows.append((rank, mark, color, clean(panel.get("title") or "?"), clean(panel.get("summary") or ""),
                     panel.get("id"), panel.get("details")))
    return [row[1:] for row in sorted(rows, key=lambda row: row[0])]


def services(summary):
    """'Cloudflare (degraded), OpenAI' -> [('Cloudflare', 'degraded'), ('OpenAI', '')]."""
    result = []
    for part in re.split(r",\s*(?![^()]*\))", summary):
        match = re.fullmatch(r"\s*(.*?)\s*(?:\(([^)]*)\))?\s*", part)
        if match and match.group(1):
            result.append((match.group(1), (match.group(2) or "").strip()))
    return result


def lines_for(data, error, width, titles_only=False, now=None):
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
    now = time.time() if now is None else now
    details = data.get("details") or {}
    for mark, color, title, summary, panel_id, checks in rows:
        processes = [row for row in details.get("found", []) if row[0] == panel_id]
        if processes:
            # Name each failing process and how long it has failed, not a count.
            for _panel, app_id, name, _state, _last in processes:
                since = details.get("since", {}).get(app_id)
                badge = age(now - since) if since else "?"
                lines.append(ColoredLine(f"{badge} {name}", "0", badge, STATUS_BADGE))
            continue
        if isinstance(checks, list) and checks:
            for check in checks:
                if not isinstance(check, dict):
                    continue
                name = clean(check.get("name") or "Unknown instance")
                check_mark, check_color = MARKS.get(check.get("state"), MARKS["unknown"])
                lines.append(ColoredLine(f"{check_mark} {title}: {name}", check_color))
                reason = clean(check.get("reason") or "")
                if reason and not titles_only:
                    lines += ["  " + part for part in textwrap.wrap(reason, max(1, width - 2))]
            continue
        if mark == "!":
            # Third parties: no heading, one short grey line per service,
            # set apart by a blank line when other problems are listed above.
            if lines and lines[-1] != "":
                lines.append("")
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
                    found = sync_problems(data.get("sync"), time.time())
                    state = fit.state_dir()
                    data["details"] = {"found": found,
                                       "since": track(found, time.time(), state / SINCE_FILE if state else None)}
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
