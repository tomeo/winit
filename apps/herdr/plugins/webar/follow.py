"""Move one shared panel set to the active Herdr tab using short event hooks.

Only plugin panes are moved. Existing terminals are never replaced or restarted.
State contains terminal IDs only; calendar/API data are not persisted.
"""

import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tomllib

import fit

PLUGIN_ID = "tomeo.webar"
PANES = {"today": "Meetings", "sites": "Site Watch", "pulse": "Vartex Pulse", "prs": "PRs", "projects": "Projects",
         "boarding": "On/Offboarding"}
ROOT = Path(__file__).resolve().parent
# Labels used by earlier versions; such panes are adopted and given the new label.
LEGACY = {"pulse": "Pulse"}


class Herdr:
    def __init__(self, session=None):
        self.command = [os.environ.get("HERDR_BIN_PATH") or "herdr"]
        if session:
            self.command += ["--session", session]
        self.plugin_id = os.environ.get("HERDR_PLUGIN_ID", PLUGIN_ID)
        self.root = Path(os.environ.get("HERDR_PLUGIN_ROOT", str(ROOT))).resolve()

    def call(self, *args):
        result = subprocess.run(self.command + list(args), capture_output=True,
                                text=True, encoding="utf-8", timeout=12)
        if result.returncode:
            raise RuntimeError("Herdr operation failed: " + " ".join(args[:2]))
        if args[:2] == ("pane", "run"):
            return {}
        payload = json.loads(result.stdout)
        if "error" in payload:
            raise RuntimeError("Herdr API rejected the operation")
        return payload["result"]

    def snapshot(self):
        return self.call("api", "snapshot")["snapshot"]


def same_root(value, root):
    try:
        return Path(value).resolve() == root
    except (OSError, TypeError):
        return False


def locate(snapshot, state, root):
    found = {}
    for key, label in PANES.items():
        known = [p for p in snapshot["panes"] if p.get("terminal_id") == state.get(key)]
        if known:
            found[key] = known[0]
            continue
        # Adopt restored panes only from this plugin's own directory and labels.
        candidates = [p for p in snapshot["panes"]
                      if p.get("label") in {label, LEGACY.get(key, label)} and same_root(p.get("cwd"), root)
                      and p.get("agent_status") == "unknown"]
        if len(candidates) == 1:
            found[key] = candidates[0]
    return found


def select_anchor(snapshot, target, owned, wanted=None):
    layout = next((v for v in snapshot["layouts"] if v["tab_id"] == target), None)
    if not layout or layout.get("zoomed"):
        return None
    candidates = [v for v in layout["panes"] if v["pane_id"] not in owned]
    if not candidates:
        return None
    # Prefer the full-height rightmost work pane, keeping existing work intact.
    candidates.sort(key=lambda v: (v["rect"]["x"] + v["rect"]["width"],
                                    v["rect"]["height"], -v["rect"]["y"]), reverse=True)
    anchor = candidates[0]
    total = layout["area"]["width"]
    desired = fit.target(total, wanted)
    ratio = max(0.1, min(0.9, 1 - desired / max(1, anchor["rect"]["width"])))
    return anchor["pane_id"], ratio


def reconcile(api, state, save=lambda: None, wanted=None):
    """Re-read state after each move and follow the latest focus, never old events."""
    for _ in range(6):
        snapshot = api.snapshot()
        target = snapshot.get("focused_tab_id")
        if not target:
            return "no-focus"
        panes = locate(snapshot, state, api.root)
        for key, pane in panes.items():
            state[key] = pane["terminal_id"]
            if key in LEGACY and pane.get("label") == LEGACY[key]:
                api.call("pane", "rename", pane["pane_id"], PANES[key])
                pane["label"] = PANES[key]
        save()
        if all(key in panes and panes[key]["tab_id"] == target for key in PANES):
            return "ready"
        source_tabs = {pane["tab_id"] for pane in panes.values()}
        if any(v.get("zoomed") for v in snapshot["layouts"] if v["tab_id"] in source_tabs | {target}):
            return "zoomed"
        anchor = select_anchor(snapshot, target, {v["pane_id"] for v in panes.values()}, wanted)
        if anchor is None:
            return "no-anchor"
        anchor_id, ratio = anchor
        order = list(PANES)
        for index, key in enumerate(order):
            existing = panes.get(key)
            if existing and existing["tab_id"] == target:
                anchor_id = existing["pane_id"]
                continue
            below = next((panes[k] for k in order[index + 1:]
                          if k in panes and panes[k]["tab_id"] == target), None)
            # The top panel goes above any panel already in the column; others
            # stack below the panel placed before them.
            place_above = index == 0 and below is not None
            if place_above:
                anchor_id, direction, split_ratio = below["pane_id"], "down", 0.5
            elif index == 0:
                direction, split_ratio = "right", ratio
            else:
                # The pane above keeps an equal share of what is left, so the
                # column ends up evenly divided instead of halving each time.
                direction, split_ratio = "down", 1 / (len(order) - index + 1)
            if existing:
                result = api.call("pane", "move", existing["pane_id"], "--tab", target,
                                  "--split", direction, "--target-pane", anchor_id,
                                  "--ratio", str(split_ratio), "--no-focus")
                move = result["move_result"]
                if not move.get("changed"):
                    return "deferred"
                pane = move["pane"]
            else:
                result = api.call("plugin", "pane", "open", "--plugin", api.plugin_id,
                                  "--entrypoint", key, "--placement", "split",
                                  "--target-pane", anchor_id, "--direction", direction, "--no-focus")
                pane = result["plugin_pane"]["pane"]
                if abs(split_ratio - 0.5) > 0.001:
                    grow, shrink = ("right", "left") if direction == "right" else ("down", "up")
                    api.call("pane", "resize", "--pane", pane["pane_id"], "--direction",
                             grow if split_ratio > 0.5 else shrink, "--amount", str(abs(split_ratio - 0.5)))
            state[key] = pane["terminal_id"]
            save()
            if place_above:
                api.call("pane", "swap", "--source-pane", pane["pane_id"],
                         "--target-pane", below["pane_id"])
            anchor_id = pane["pane_id"]
    return "focus-changed"


def shell_has_children(pid):
    """Windows foreground metadata may show only PowerShell even with a running child."""
    import ctypes
    from ctypes import wintypes
    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                    ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                    ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        return True  # Never submit commands when process state is uncertain.
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        valid = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while valid:
            if entry.parent == pid:
                return True
            valid = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        return False
    finally:
        kernel.CloseHandle(snapshot)


def resume_restored_panels(api, state):
    """Herdr restores plugin panes as shells after server restart; resume only idle ones."""
    snapshot = api.snapshot()
    panes = locate(snapshot, state, api.root)
    manifest = tomllib.loads((api.root / "herdr-plugin.toml").read_text(encoding="utf-8"))
    commands = {p["id"]: p["command"] for p in manifest["panes"]}
    for key, pane in panes.items():
        info = api.call("pane", "process-info", "--pane", pane["pane_id"])["process_info"]
        processes = info.get("foreground_processes", [])
        shell = info.get("shell_pid")
        if (len(processes) != 1 or processes[0].get("pid") != shell
                or processes[0].get("name", "").lower() not in ("powershell.exe", "pwsh.exe")
                or shell_has_children(shell)):
            continue
        def quote(value):
            return "'" + value.replace("'", "''") + "'"
        environment = []
        for name in ("HERDR_PLUGIN_ID", "HERDR_PLUGIN_ROOT", "HERDR_PLUGIN_CONFIG_DIR", "HERDR_PLUGIN_STATE_DIR"):
            if name in os.environ:
                environment.append("$env:" + name + " = " + quote(os.environ[name]))
        command = "& " + " ".join(quote(arg) for arg in commands[key])
        api.call("pane", "run", pane["pane_id"], "; ".join(environment + [command]))


@contextlib.contextmanager
def locked(path):
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        end = time.monotonic() + 20
        while True:
            try:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise RuntimeError("Panel reconciliation is busy")
                time.sleep(0.05)
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", help="Explicit isolated session for integration checks")
    args = parser.parse_args()
    if os.environ.get("HERDR_ENV") != "1":
        raise RuntimeError("Run from a Herdr pane or plugin hook")
    api = Herdr(args.session)
    directory = os.environ.get("HERDR_PLUGIN_STATE_DIR")
    if not directory:
        raise RuntimeError("Plugin state directory is missing")
    key = fit.session_key(args.session)
    path = Path(directory) / ("panels-" + key + ".json")
    with locked(path.with_suffix(".lock")):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        def save():
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(state), encoding="utf-8")
            temporary.replace(path)
        if os.environ.get("HERDR_PLUGIN_EVENT") == "startup":
            resume_restored_panels(api, state)
        result = reconcile(api, state, save, fit.wanted(args.session))
    print(result)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Never log external payloads, command arguments, or correspondence.
        print("Panel follow failed: " + type(error).__name__, file=sys.stderr)
        sys.exit(1)
