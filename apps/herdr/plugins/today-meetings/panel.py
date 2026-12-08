"""Read-only Outlook agenda for a Herdr terminal pane, using existing wsg auth.

Windows local time must be Stockholm time, as configured by winit. Graph values
are requested in UTC; Windows supplies local DST rules without a tzdata package.
Calendar data and credentials stay in memory and are never written to disk.
"""

import argparse
from datetime import datetime, time as wall_time, timedelta, timezone
import json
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

GRAPH = "https://graph.microsoft.com/v1.0"
REFRESH_SECONDS = 60
BLOCK_TITLES = {"🔒 Upptagen", "🚗 Restid"}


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
        raise FetchError("Kalendern gav ett oväntat tidsformat")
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
                           clean(event.get("subject") or "(utan ämne)")))
    return sorted(result)


def read_json(url, token, deadline):
    # Pagination must not forward the bearer token to another host.
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "graph.microsoft.com":
        raise FetchError("Kalendern gav en oväntad svarslänk")
    budget = deadline - time.monotonic()
    if budget <= 0:
        raise FetchError("Hämtningen tog för lång tid")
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
        raise FetchError("Kalenderkontot behöver konfigureras")
    try:
        account = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))["account"]
        if not isinstance(account, str) or "@" not in account:
            raise ValueError("Invalid account")
        return account.strip().lower()
    except Exception:
        raise FetchError("Kalenderkontot behöver konfigureras") from None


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
            raise FetchError("Kalenderinloggningen behöver kontrolleras")
        account = configured_account()
        token = credentials.stdout.strip()
        profile = read_json(GRAPH + "/me?$select=mail,userPrincipalName", token, deadline)
        identities = {str(profile.get(k) or "").lower() for k in ("mail", "userPrincipalName")}
        if account not in identities:
            raise FetchError("Kalenderkopplingen använder ett annat konto")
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
                raise FetchError("Kalendern gav ett oväntat svar")
            events.extend(page)
            url = data.get("@odata.nextLink")
            if not url:
                # Validate before replacing the previous successful snapshot.
                remaining(events, now)
                return events
        raise FetchError("För många kalenderposter för att visa hela dagen")
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise FetchError("Kalenderinloggningen behöver kontrolleras") from None
        raise FetchError("Kunde inte hämta kalendern") from None
    except (TimeoutError, subprocess.TimeoutExpired):
        raise FetchError("Hämtningen tog för lång tid") from None
    except FetchError:
        raise
    except Exception:
        raise FetchError("Kunde inte hämta kalendern") from None


def lines_for(events, now, updated, error, width, loading=False):
    width = max(10, width - 2)
    lines = ["DAGENS MÖTEN", now.strftime("%Y-%m-%d  ·  %H:%M"), ""]
    if loading:
        lines += ["Hämtar kalendern…", ""]
    if error:
        lines += textwrap.wrap("⚠ " + error, width) + [""]
    if updated is None:
        lines += ["Ingen hämtad kalenderdata ännu."]
    else:
        meetings = remaining(events, now)
        if error:
            lines += ["Visar senast hämtade uppgifter.", ""]
        lines += [f"{len(meetings)} möten kvar i dag", ""]
        if not meetings:
            lines += ["Inga fler möten i dag."]
        for start, end, subject in meetings:
            state = "PÅGÅR" if start <= now else ""
            lines.append(f"{start:%H:%M}–{end:%H:%M}  {state}".rstrip())
            lines += textwrap.wrap(subject, width, break_long_words=True) or ["(utan ämne)"]
            lines.append("")
    lines += ["", "Uppdaterad: " + (updated.strftime("%H:%M:%S") if updated else "—"),
              "Uppdateras varje minut", "Ctrl+C stänger panelen"]
    return lines


def draw(lines):
    size = shutil.get_terminal_size((42, 40))
    available = max(1, size.lines - 1)
    if len(lines) > available:
        lines = lines[:max(0, available - 1)] + ["… öka panelhöjden för mer"]
    # Leave a margin for wide glyphs; clean() removes embedded terminal controls.
    output = "\n".join(clean(line)[:max(1, size.columns - 2)] for line in lines)
    sys.stdout.write("\033[H\033[2J" + output)
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    events, updated, error, fetched_date = [], None, None, None
    next_refresh = 0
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
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
