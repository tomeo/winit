"""Keep the webar column only as wide, and each panel only as tall, as needed.

Each panel records the width of its longest unwrapped line and the rows it
draws (two integers per panel, no content). The column is resized to the widest
of them, capped so a long title or URL wraps instead of taking over the tab.
The top panel then divides the column's height: a panel that needs less than an
even share gets just what it needs, and the rest is shared by the others.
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
MIN_ROWS = 3
MIN_RATIO = 0.1
UNWRAPPED = 10_000
LABELS = {"today": "Meetings", "sites": "Site Watch", "pulse": "Vartex Pulse", "prs": "PRs", "projects": "Projects",
          "boarding": "On/Offboarding"}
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


def rows(session=None, keys=tuple(LABELS)):
    """Rows each panel has asked for, by key; panels that have not are left out."""
    found = {}
    for key in keys:
        path = _path("rows-" + key, session)
        if path is None:
            return {}
        try:
            found[key] = int(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return found


def heights(total, needs, spare=-1):
    """Split total rows: small panels get their need, the others share the rest.

    needs holds rows per panel from top to bottom, None where unknown. When every
    panel fits, the panel at index spare takes what is left over.
    """
    needs = [None if n is None else max(MIN_ROWS, n) for n in needs]
    result = [None] * len(needs)
    remaining, open_ = total, list(range(len(needs)))
    while open_:
        share = remaining / len(open_)
        small = [i for i in open_ if needs[i] is not None and needs[i] <= share]
        if not small:
            break
        for i in small:
            result[i] = needs[i]
            remaining -= needs[i]
            open_.remove(i)
    if open_:
        base, extra = divmod(remaining, len(open_))
        for order, i in enumerate(open_):
            result[i] = base + (1 if order < extra else 0)
    elif result:
        result[spare] += remaining
    return result


def column(layout, pane_id):
    """Panes stacked in pane_id's column, top to bottom, and the splits between them."""
    rect = next((p["rect"] for p in layout["panes"] if p["pane_id"] == pane_id), None)
    if rect is None:
        return [], []
    same = lambda box: box["x"] == rect["x"] and box["width"] == rect["width"]
    panes = sorted((p for p in layout["panes"] if same(p["rect"])), key=lambda p: p["rect"]["y"])
    splits = sorted((s for s in layout.get("splits", [])
                     if s["direction"] == "down" and same(s["rect"])), key=lambda s: s["rect"]["y"])
    return panes, splits


def height_steps(snapshot, pane_id, wanted_rows):
    """(pane, direction, amount) resizes that give each panel its share of the column.

    Only the top panel of the column divides it, so panels never fight. Every
    border sits in its own split: "down" on the pane above moves it down and
    "up" on the pane below moves it up, by a share of that split.
    """
    layout = next((v for v in snapshot["layouts"]
                   if any(p["pane_id"] == pane_id for p in v["panes"])), None)
    if not layout or layout.get("zoomed"):
        return []
    panes, splits = column(layout, pane_id)
    if len(panes) < 2 or panes[0]["pane_id"] != pane_id or len(splits) != len(panes) - 1:
        return []
    keys = {p["pane_id"]: p.get("label") for p in snapshot["panes"]}
    by_label = {label: key for key, label in LABELS.items()}
    labels = [keys.get(p["pane_id"]) for p in panes]
    if any(label not in by_label for label in labels):
        return []
    needs = [wanted_rows.get(by_label[label]) for label in labels]
    # Projects takes the rows nobody needs; it is the panel most worth scrolling.
    spare = labels.index(LABELS["projects"]) if LABELS["projects"] in labels else -1
    steps, remaining = [], sum(p["rect"]["height"] for p in panes)
    for index, split in enumerate(splits):
        # Herdr keeps every split between 10% and 90%. A panel held taller by
        # that limit takes rows from the rest, so plan what is left each time.
        rest = spare - index if spare >= index else -1
        share = heights(remaining, needs[index:], rest)[0]
        desired = max(MIN_RATIO, min(1 - MIN_RATIO, share / max(1, remaining)))
        remaining -= round(desired * remaining)
        delta = desired - split["ratio"]
        if abs(delta) * split["rect"]["height"] < 0.5:
            continue
        if delta > 0:
            steps.append((panes[index]["pane_id"], "down", round(delta, 6)))
        else:
            steps.append((panes[index + 1]["pane_id"], "up", round(-delta, 6)))
    return steps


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
        self.recorded_rows = None
        self.next_check = 0

    def _herdr(self, *args):
        result = subprocess.run([self.binary] + list(args), capture_output=True,
                                text=True, encoding="utf-8", timeout=10)
        if result.returncode:
            raise RuntimeError("Herdr operation failed")
        return result.stdout

    def update(self, lines, shown=None):
        """lines measure the width; shown are the lines drawn, which set the height."""
        if not self.pane_id or os.environ.get("HERDR_ENV") != "1":
            return
        try:
            own = need(lines)
            size = shutil.get_terminal_size()
            columns = size.columns
            seen = (own, size, wanted(), None if shown is None else len(shown), tuple(sorted(rows().items())))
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
            if shown is not None and rect:
                # draw() keeps one row free below the last line.
                tall = len(shown) + 1 + max(0, min(3, rect["height"] - size.lines))
                if tall != self.recorded_rows:
                    record("rows-" + self.key, tall)
                    self.recorded_rows = tall
            step = resize_step(snapshot, pane_id, wanted())
            if step:
                self._herdr("pane", "resize", "--pane", pane_id,
                            "--direction", step[0], "--amount", str(step[1]))
                snapshot = json.loads(self._herdr("api", "snapshot"))["result"]["snapshot"]
            for pane, direction, amount in height_steps(snapshot, pane_id, rows()):
                self._herdr("pane", "resize", "--pane", pane,
                            "--direction", direction, "--amount", str(amount))
        except Exception:
            # Fitting is cosmetic; a failure must never stop the panel. The
            # recheck interval still applies, so a broken Herdr is not polled.
            pass
