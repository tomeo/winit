"""Compact, read-only list of active projects from the global work TODO.

Reads the open items (`- [ ] ID - [Project] title`) under `## Today` and
`## Pågår` in ~/.codex/TODO.md, or the file named by `todo` in the plugin's
settings.json. Shows one line per project with the number of open items, most
first. The private TODO is never read, and nothing is written to disk.
"""

import argparse
from collections import Counter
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

DEFAULT_TODO = Path.home() / ".codex" / "TODO.md"
SECTIONS = {"Today", "Pågår"}
CHECK_SECONDS = 30
ITEM = re.compile(r"^- \[ \] TODO-\S+\s+\S*\s*\[([^\]]+)\]")


class ReadError(Exception):
    """Fixed, safe UI error without file contents."""


def todo_path():
    directory = os.environ.get("HERDR_PLUGIN_CONFIG_DIR")
    if directory:
        try:
            value = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8")).get("todo")
            if isinstance(value, str) and value.strip():
                return Path(os.path.expanduser(value.strip()))
        except (OSError, ValueError, AttributeError):
            pass
    return DEFAULT_TODO


def active_projects(text):
    """[(count, project)] for open items in the active sections, most first."""
    section, counts = None, Counter()
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif section in SECTIONS:
            match = ITEM.match(line)
            if match:
                counts[" ".join(match.group(1).split())] += 1
    return sorted(((n, name) for name, n in counts.items()), key=lambda r: (-r[0], r[1].lower()))


def read_projects(path):
    try:
        return active_projects(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ReadError("TODO.md not found") from None
    except Exception:
        raise ReadError("TODO.md unreadable") from None


def lines_for(projects, error, width):
    width = max(10, width - 2)
    lines = []
    if error:
        lines += textwrap.wrap("! " + error + (" · stale" if projects is not None else ""), width) + [""]
    if projects is None:
        if not error:
            lines.append("… Loading")
        return lines
    if not projects:
        lines.append("No active projects")
    for count, name in projects:
        lines.append(ColoredLine(f"{count} {clean(name)}", "36"))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    projects, error, seen, next_check = None, None, None, 0
    fitter = fit.Fitter("projects")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            if time.monotonic() >= next_check:
                path = todo_path()
                try:
                    stamp = (str(path), path.stat().st_mtime_ns)
                except OSError:
                    stamp = None
                # The file is large; reread it only when it has changed.
                if stamp is None or stamp != seen:
                    try:
                        projects, error, seen = read_projects(path), None, stamp
                    except ReadError as failure:
                        error, seen = str(failure), None
                next_check = time.monotonic() + CHECK_SECONDS
            lines = lines_for(projects, error, shutil.get_terminal_size().columns)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if projects is not None:
                fitter.update(lines_for(projects, error, fit.UNWRAPPED), lines)
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
