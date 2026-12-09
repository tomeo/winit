"""Keep the webar column only as wide as its content needs.

Each panel records the width of its longest unwrapped line (a single integer per
panel, no content) and resizes the shared column to the widest of them. The
column is capped so a long title or URL wraps instead of taking over the tab.
"""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import json
import time
import unicodedata

MIN_COLUMNS = 16
MAX_COLUMNS = 48
MAX_SHARE = 0.4
DEFAULT_COLUMNS = 24
PADDING = 2
RECHECK_SECONDS = 30
UNWRAPPED = 10_000
LABELS = {"today": "Meetings", "sites": "Site Watch", "pulse": "Vartex Pulse", "prs": "PRs", "projects": "Projects"}
ROOT = Path(__file__).resolve().parent


def cells(text):
    """Terminal cells for a line: wide glyphs take two, combining marks none."""
    total = 0
    for char in str(text):
        if unicodedata.combining(char) or unicodedata.category(char).startswith("C"):
            continue
        total += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return total


def need(lines):
    longest = max((cells(" ".join(str(line).split())) for line in lines), default=0)
    return max(MIN_COLUMNS, longest + PADDING)


def target(total, wanted=None):
    cap = max(MIN_COLUMNS, min(MAX_COLUMNS, int(total * MAX_SHARE)))
    return max(MIN_COLUMNS, min(cap, wanted or DEFAULT_COLUMNS))


def state_dir():
    directory = os.environ.get("HERDR_PLUGIN_STATE_DIR")
    return Path(directory) if directory else None


def session_key(session=None):
    seed = session or os.environ.get("HERDR_SOCKET_PATH", "default")
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def _path(key, session=None):
    directory = state_dir()
    return directory / ("width-" + session_key(session) + "-" + key) if directory else None


def record(key, columns):
    path = _path(key)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(str(int(columns)), encoding="utf-8")
    temporary.replace(path)


def wanted(session=None, keys=tuple(LABELS)):
    values = []
    for key in keys:
        path = _path(key, session)
        if path is None:
            return None
        try:
            values.append(int(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return max(values) if values else None


def column_split(layout, pane_id):
    """The left/right split whose right side is the column holding pane_id."""
    rect = next((p["rect"] for p in layout["panes"] if p["pane_id"] == pane_id), None)
    if rect is None:
        return None
    for split in layout.get("splits", []):
        box = split["rect"]
        border = box["x"] + round(split["ratio"] * box["width"])
        if (split["direction"] == "right" and abs(border - rect["x"]) <= 1
                and box["x"] + box["width"] == rect["x"] + rect["width"]
                and box["y"] <= rect["y"] < box["y"] + box["height"]):
            return split
    return None


def own_pane(snapshot, key, fallback=None):
    """Pane ids change when follow.py moves the pair, so look it up by label."""
    def same_root(value):
        try:
            return Path(value).resolve() == ROOT
        except (OSError, TypeError):
            return False
    matches = [p["pane_id"] for p in snapshot["panes"]
               if p.get("label") == LABELS.get(key) and same_root(p.get("cwd"))]
    return matches[0] if len(matches) == 1 else fallback


def resize_step(snapshot, pane_id, wanted_columns):
    """Return (direction, amount) to fit the column, or None if it already fits."""
    layout = next((v for v in snapshot["layouts"]
                   if any(p["pane_id"] == pane_id for p in v["panes"])), None)
    if not layout or layout.get("zoomed"):
        return None
    split = column_split(layout, pane_id)
    if split is None:
        return None
    width = split["rect"]["width"]
    columns = target(layout["area"]["width"], wanted_columns)
    desired = (width - columns) / max(1, width)
    delta = split["ratio"] - desired
    if abs(delta) * width < 0.5:
        return None
    return ("left" if delta > 0 else "right"), round(abs(delta), 6)


class Fitter:
    """Called from a panel's draw loop; touches Herdr only when something changed."""

    def __init__(self, key):
        self.key = key
        self.pane_id = os.environ.get("HERDR_PANE_ID")
        self.binary = os.environ.get("HERDR_BIN_PATH") or "herdr"
        self.seen = None
        self.recorded = None
        self.next_check = 0

    def _herdr(self, *args):
        result = subprocess.run([self.binary] + list(args), capture_output=True,
                                text=True, encoding="utf-8", timeout=10)
        if result.returncode:
            raise RuntimeError("Herdr operation failed")
        return result.stdout

    def update(self, lines):
        if not self.pane_id or os.environ.get("HERDR_ENV") != "1":
            return
        try:
            own = need(lines)
            columns = shutil.get_terminal_size().columns
            seen = (own, columns, wanted())
            if seen == self.seen and time.monotonic() < self.next_check:
                return
            self.seen, self.next_check = seen, time.monotonic() + RECHECK_SECONDS
            snapshot = json.loads(self._herdr("api", "snapshot"))["result"]["snapshot"]
            pane_id = own_pane(snapshot, self.key, self.pane_id)
            # The pane's rect includes Herdr's frame; the terminal inside is narrower.
            rect = next((p["rect"] for v in snapshot["layouts"] for p in v["panes"]
                         if p["pane_id"] == pane_id), None)
            frame = max(0, min(4, rect["width"] - columns)) if rect else 0
            if own + frame != self.recorded:
                record(self.key, own + frame)
                self.recorded = own + frame
            step = resize_step(snapshot, pane_id, wanted())
            if step:
                self._herdr("pane", "resize", "--pane", pane_id,
                            "--direction", step[0], "--amount", str(step[1]))
        except Exception:
            # Fitting is cosmetic; a failure must never stop the panel. The
            # recheck interval still applies, so a broken Herdr is not polled.
            pass
