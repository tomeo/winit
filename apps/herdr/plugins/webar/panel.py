"""Read-only Outlook agenda for a Herdr terminal pane, using existing wsg auth.

Windows local time must be Stockholm time, as configured by winit. Graph values
are requested in UTC; Windows supplies local DST rules without a tzdata package.
Calendar data and credentials stay in memory and are never written to disk.
"""

import argparse
from datetime import datetime, time as wall_time, timedelta, timezone
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import fit

GRAPH = "https://graph.microsoft.com/v1.0"
REFRESH_SECONDS = 60
BLOCK_TITLES = {"🔒 Upptagen", "🚗 Restid"}
# The countdown bar is full an hour or more before the next meeting and empties
# as it approaches; amber in the last five minutes.
COUNTDOWN_SECONDS = 3600
COUNTDOWN_WARN_SECONDS = 300
FIT_BAR_CELLS = 6


class FetchError(Exception):
    """A fixed, safe message that can be displayed in the panel."""


def clean(value):
    text = " ".join(str(value).split())
    return "".join(c for c in text if not unicodedata.category(c).startswith("C"))


def day_bounds(now):
    # Convert each midnight separately so a DST day can contain 23 or 25 hours.
    start = datetime.combine(now.date(), wall_time.min).astimezone()
    end = datetime.combine(now.date() + timedelta(days=1), wall_time.min).astimezone()
    return start, end


def parse_time(value):
    if value.get("timeZone") not in ("UTC", "Etc/UTC"):
        raise FetchError("Invalid calendar data")
    instant = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    return instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant


def remaining(events, now):
    start_of_day, end_of_day = day_bounds(now)
    result = []
    for event in events:
        if (event.get("isCancelled") or event.get("isAllDay")
                or event.get("showAs") == "free"
                or (event.get("responseStatus") or {}).get("response") == "declined"
                or (event.get("subject") in BLOCK_TITLES
                    and event.get("type") != "singleInstance")):
            continue
        start, end = parse_time(event["start"]), parse_time(event["end"])
        if end > now and start < end_of_day and end > start_of_day:
            result.append((start.astimezone(), end.astimezone(),
                           clean(event.get("subject") or "(no subject)")))
    return sorted(result)


def read_json(url, token, deadline):
    # Pagination must not forward the bearer token to another host.
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com":
        raise FetchError("Invalid calendar link")
    budget = deadline - time.monotonic()
    if budget <= 0:
        raise FetchError("Timeout")
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Prefer": 'outlook.timezone="UTC"',
    })
    with urllib.request.urlopen(request, timeout=min(8, budget)) as response:
        return json.load(response)


def configured_account():
    """Keep the intended account in user-owned plugin config, outside Git."""
    directory = os.environ.get("HERDR_PLUGIN_CONFIG_DIR")
    if not directory:
        raise FetchError("Setup required")
    try:
        account = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))["account"]
        if not isinstance(account, str) or "@" not in account:
            raise ValueError("Invalid account")
        return account.strip().lower()
    except Exception:
        raise FetchError("Setup required") from None


def fetch_events(now):
    deadline = time.monotonic() + 25
    try:
        credentials = subprocess.run(
            ["wsg", "token", "--scopes", "Calendars.ReadWrite"],
            capture_output=True, text=True, timeout=8,
            stdin=subprocess.DEVNULL,
            env=dict(os.environ, WSG_ARENA_NO_RELOGIN="1"),
        )
        if credentials.returncode or not credentials.stdout.strip():
            raise FetchError("Sign-in required")
        account = configured_account()
        token = credentials.stdout.strip()
        profile = read_json(GRAPH + "/me?$select=mail,userPrincipalName", token, deadline)
        identities = {str(profile.get(k) or "").lower() for k in ("mail", "userPrincipalName")}
        if account not in identities:
            raise FetchError("Wrong account")
        start, end = day_bounds(now)
        query = urllib.parse.urlencode({
            "startDateTime": start.isoformat(), "endDateTime": end.isoformat(),
            "$select": "subject,start,end,isAllDay,isCancelled,showAs,type,responseStatus",
            "$orderby": "start/dateTime", "$top": "100",
        })
        url = GRAPH + "/me/calendarView?" + query
        events = []
        for _ in range(10):
            data = read_json(url, token, deadline)
            page = data["value"]
            if not isinstance(page, list):
                raise FetchError("Invalid calendar data")
            events.extend(page)
            url = data.get("@odata.nextLink")
            if not url:
                # Validate before replacing the previous successful snapshot.
                remaining(events, now)
                return events
        raise FetchError("Too many events")
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise FetchError("Sign-in required") from None
        raise FetchError("Calendar unavailable") from None
    except (TimeoutError, subprocess.TimeoutExpired):
        raise FetchError("Timeout") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("Calendar unavailable") from None


def countdown(meetings, now, width):
    """A bar counting down to the next meeting, hidden while one is ongoing."""
    if any(start <= now < end for start, end, _ in meetings):
        return []
    upcoming = [start for start, _, _ in meetings if start > now]
    if not upcoming:
        return []
    seconds = (upcoming[0] - now).total_seconds()
    minutes = math.ceil(seconds / 60)
    label = f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m"
    # When measuring the column width the bar must not decide it.
    cells = FIT_BAR_CELLS if width >= fit.UNWRAPPED else max(4, width - len(label) - 1)
    filled = round(cells * min(1.0, seconds / COUNTDOWN_SECONDS))
    color = "1;33" if seconds <= COUNTDOWN_WARN_SECONDS else "36"
    return [ColoredLine(f"{label} " + "█" * filled + "░" * (cells - filled), color), ""]


def lines_for(events, now, updated, error, width, loading=False):
    measuring = width >= fit.UNWRAPPED
    width = max(10, width - 2)
    meetings = remaining(events, now) if updated is not None else []
    lines = []
    if error:
        warning = "! " + error + (" · stale" if updated is not None else "")
        lines += textwrap.wrap(warning, width) + [""]
    if updated is None:
        if not error:
            lines.append("… Loading")
        return lines
    lines += countdown(meetings, now, fit.UNWRAPPED if measuring else width)
    if not meetings:
        lines.append("No saved meetings" if error else "✓ All done")
    for start, end, subject in meetings:
        state = " NOW" if start <= now else ""
        lines.append(f"{start:%H:%M}–{end:%H:%M}{state}")
        lines += textwrap.wrap(subject, width, break_long_words=True) or ["(no subject)"]
        lines.append("")
    return lines


class ColoredLine(str):
    """Plain display text with a trusted color selected by its provider."""

    def __new__(cls, text, color, badge="", badge_color=""):
        # badge: a trusted prefix of text drawn in its own color.
        value = super().__new__(cls, text)
        value.color, value.badge, value.badge_color = color, badge, badge_color
        return value


def styled_line(line, index, width):
    # Sanitize external titles before adding our own trusted ANSI sequences.
    text = clean(line)[:max(1, width - 2)]
    if isinstance(line, ColoredLine):
        color = line.color
        if line.badge and text.startswith(line.badge):
            rest = text[len(line.badge):]
            return f"\033[{line.badge_color}m {line.badge} \033[0m\033[{color}m{rest}\033[0m"
    elif text.startswith("×"):
        color = "1;31"
    elif text.startswith("!"):
        color = "33"
    elif text.startswith("✓") or (text.endswith(" NOW") and text[:2].isdigit()):
        color = "1;32"
    elif len(text) >= 11 and text[2] == ":" and text[5] == "–":
        color = "36"
    elif text.startswith("…") or text == "No saved meetings":
        color = "2"
    else:
        return text
    return f"\033[{color}m{text}\033[0m"


def draw(lines):
    size = shutil.get_terminal_size((42, 40))
    available = max(1, size.lines - 1)
    if len(lines) > available:
        lines = lines[:max(0, available - 1)] + ["… more below"]
    output = "\n".join(styled_line(line, index, size.columns)
                       for index, line in enumerate(lines))
    sys.stdout.write("\033[H\033[2J" + output)
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    events, updated, error, fetched_date = [], None, None, None
    next_refresh = 0
    fitter = fit.Fitter("today")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            now = datetime.now().astimezone()
            if fetched_date != now.date():
                events, updated, error = [], None, None
                next_refresh = 0
                fetched_date = now.date()
            if time.monotonic() >= next_refresh:
                if not args.once:
                    draw(lines_for(events, now, updated, error,
                                   shutil.get_terminal_size().columns, loading=True))
                try:
                    events = fetch_events(now)
                    updated, error = datetime.now().astimezone(), None
                except FetchError as failure:
                    error = str(failure)
                next_refresh = time.monotonic() + REFRESH_SECONDS
            now = datetime.now().astimezone()
            lines = lines_for(events, now, updated, error, shutil.get_terminal_size().columns)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if updated is not None:
                fitter.update(lines_for(events, now, updated, error, fit.UNWRAPPED), lines)
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
