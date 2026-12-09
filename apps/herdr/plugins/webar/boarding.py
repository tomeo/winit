"""Compact, read-only list of open onboardings and offboardings.

Reads the open items (`- [ ] on|off YYYY-MM-DD Name [Company] note`) in
~/.codex/ONOFFBOARDING.md, or the file named by `boarding` in the plugin's
settings.json. Shows one line per person, dated ones first by date. Only the
direction, date and name are shown, and nothing is written to disk.
"""

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import sys
import textwrap
import time

import fit
from panel import ColoredLine, clean, draw

DEFAULT_FILE = Path.home() / ".codex" / "ONOFFBOARDING.md"
CHECK_SECONDS = 30
ITEM = re.compile(r"^- \[ \] (on|off)\s+(\d{4}-\d{2}-\d{2}|\?)\s+([^\[]+?)\s*(?:\[|$)", re.IGNORECASE)
COLORS = {"on": "36", "off": "33"}


class ReadError(Exception):
    """Fixed, safe UI error without file contents."""


def boarding_path():
    directory = os.environ.get("HERDR_PLUGIN_CONFIG_DIR")
    if directory:
        try:
            value = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8")).get("boarding")
            if isinstance(value, str) and value.strip():
                return Path(os.path.expanduser(value.strip()))
        except (OSError, ValueError, AttributeError):
            pass
    return DEFAULT_FILE


def open_items(text):
    """[(direction, date or None, name)], dated first by date, then by name."""
    items = []
    for line in text.splitlines():
        match = ITEM.match(line.strip())
        if not match:
            continue
        try:
            when = date.fromisoformat(match.group(2))
        except ValueError:
            when = None
        items.append((match.group(1).lower(), when, " ".join(match.group(3).split())))
    return sorted(items, key=lambda i: (i[1] is None, i[1] or date.min, i[2].lower()))


def read_items(path):
    try:
        return open_items(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ReadError("ONOFFBOARDING.md not found") from None
    except Exception:
        raise ReadError("ONOFFBOARDING.md unreadable") from None


def lines_for(items, error, width, today=None):
    width = max(10, width - 2)
    today = today or date.today()
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if items is not None else ""), width) + [""]
    if items is None:
        if not error:
            lines.append("… Loading")
        return lines
    if not items:
        lines.append("✓ Nobody starting or leaving")
    for direction, when, name in items:
        if when is None:
            shown = "  ?  "
        elif when.year == today.year:
            shown = when.strftime("%m-%d")
        else:
            shown = when.strftime("%y-%m-%d")
        lines.append(ColoredLine(f"{direction:<3} {shown} {clean(name)}", COLORS[direction]))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    items, error, seen, next_check = None, None, None, 0
    fitter = fit.Fitter("boarding")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            if time.monotonic() >= next_check:
                path = boarding_path()
                try:
                    stamp = (str(path), path.stat().st_mtime_ns)
                except OSError:
                    stamp = None
                if stamp is None or stamp != seen:
                    try:
                        items, error, seen = read_items(path), None, stamp
                    except ReadError as failure:
                        error, seen = str(failure), None
                next_check = time.monotonic() + CHECK_SECONDS
            lines = lines_for(items, error, shutil.get_terminal_size().columns)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if items is not None:
                fitter.update(lines_for(items, error, fit.UNWRAPPED), lines)
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
