"""Compact, read-only list of active projects from the global work TODO.

Reads the open items (`- [ ] ID - [Project] title`) under `## Today` and
`## Pågår` in ~/.codex/TODO.md, or the file named by `todo` in the plugin's
settings.json. Shows one line per project with the number of open items, most
first. The private TODO is never read, and nothing is written to disk.

Projects are grouped under the `## Category` headings of ~/.codex/PROJECTS.md
(or `categories` in settings.json): each `- name` line there claims the projects
whose tag is that name or starts with it, the longest name winning, and shows
them as one line under that name. A name written `- 🔥 name` marks a priority
project, shown first with the flame. Unclaimed projects go under Other as tagged.
Tags claimed under `## Inte projekt` are todos rather than projects and are not
shown at all.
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
DEFAULT_CATEGORIES = Path.home() / ".codex" / "PROJECTS.md"
PRIORITY = "🔥"
OTHER = "Other"
HIDDEN = "inte projekt"
SECTIONS = {"Today", "Pågår"}
CHECK_SECONDS = 30
ITEM = re.compile(r"^- \[ \] TODO-\S+\s+\S*\s*\[([^\]]+)\]")


class ReadError(Exception):
    """Fixed, safe UI error without file contents."""


def setting_path(name, default):
    directory = os.environ.get("HERDR_PLUGIN_CONFIG_DIR")
    if directory:
        try:
            value = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8")).get(name)
            if isinstance(value, str) and value.strip():
                return Path(os.path.expanduser(value.strip()))
        except (OSError, ValueError, AttributeError):
            pass
    return default


def todo_path():
    return setting_path("todo", DEFAULT_TODO)


def categories_path():
    return setting_path("categories", DEFAULT_CATEGORIES)


def key(name):
    """Compare tags loosely: case, spacing and spaces around slashes do not matter."""
    return re.sub(r"\s*/\s*", "/", " ".join(name.split())).lower()


def parse_categories(text):
    """[(category, [(name, priority)])] in file order."""
    categories = []
    for line in text.splitlines():
        if line.startswith("## "):
            categories.append((line[3:].strip(), []))
        elif categories and line.startswith("- "):
            name = line[2:].strip()
            priority = name.startswith(PRIORITY)
            name = name.removeprefix(PRIORITY).strip()
            if name:
                categories[-1][1].append((name, priority))
    return categories


def read_categories(path):
    """Categories, or [] when the file is missing; grouping is optional."""
    try:
        return parse_categories(path.read_text(encoding="utf-8-sig"))
    except OSError:
        return []


def grouped(projects, categories):
    """[(category, [(count, name, priority)])]: priority first, empty groups left out.

    Claimed tags are counted under the claiming name, so `Libellus / retursystem`
    and `Libellus/Zendesk` both count as Libellus.
    """
    claims = []
    for category, names in categories:
        claims += [(key(name), category, priority, name) for name, priority in names]
    claims.sort(key=lambda c: -len(c[0]))
    groups = {category: {} for category, _ in categories}
    groups.setdefault(OTHER, {})
    for count, name in projects:
        tag = key(name)
        claim = next((c for c in claims if tag == c[0] or tag.startswith((c[0] + "/", c[0] + " "))), None)
        category, priority, shown = (claim[1], claim[2], claim[3]) if claim else (OTHER, False, name)
        total = groups[category].get(shown, (0, priority))[0]
        groups[category][shown] = (total + count, priority)
    return [(category, sorted(((n, name, p) for name, (n, p) in rows.items()),
                              key=lambda r: (not r[2], -r[0], r[1].lower())))
            for category, rows in groups.items() if rows and category.lower() != HIDDEN]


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


def lines_for(projects, error, width, categories=()):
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
    if not categories:
        for count, name in projects:
            lines.append(ColoredLine(f"{count} {clean(name)}", "36"))
        return lines
    for category, rows in grouped(projects, categories):
        if lines:
            lines.append("")
        lines.append(ColoredLine(clean(category), "1"))
        for count, name, priority in rows:
            if priority:
                lines.append(ColoredLine(f"{PRIORITY}{count} {clean(name)}", "1;33"))
            else:
                lines.append(ColoredLine(f"{count} {clean(name)}", "36"))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Print a single snapshot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    projects, categories, error, seen, next_check = None, [], None, None, 0
    fitter = fit.Fitter("projects")
    if not args.once:
        sys.stdout.write("\033[?1049h\033[?25l")
    try:
        while True:
            if time.monotonic() >= next_check:
                path, grouping = todo_path(), categories_path()
                try:
                    stamp = (str(path), path.stat().st_mtime_ns, str(grouping),
                             grouping.stat().st_mtime_ns if grouping.exists() else None)
                except OSError:
                    stamp = None
                # The file is large; reread it only when it has changed.
                if stamp is None or stamp != seen:
                    categories = read_categories(grouping)
                    try:
                        projects, error, seen = read_projects(path), None, stamp
                    except ReadError as failure:
                        error, seen = str(failure), None
                next_check = time.monotonic() + CHECK_SECONDS
            lines = lines_for(projects, error, shutil.get_terminal_size().columns, categories)
            if args.once:
                print("\n".join(lines))
                return 1 if error else 0
            draw(lines)
            if projects is not None:
                fitter.update(lines_for(projects, error, fit.UNWRAPPED, categories), lines)
            time.sleep(1)
    except KeyboardInterrupt:
        return 0
    finally:
        if not args.once:
            sys.stdout.write("\033[?25h\033[?1049l")
            sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())
