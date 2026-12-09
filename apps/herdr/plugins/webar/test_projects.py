"""Offline tests for the active projects panel; uses only a temporary file."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import projects

TODO = """﻿# Global TODO

## Today
- [ ] TODO-20261209-A - [Trademax] Fix feed

## Att göra
- [ ] TODO-20261201-B - [Ignored] Not started

## Pågår
- [ ] TODO-20261208-C — [Acta] First
  continuation line - [Not a project] here
- [ ] TODO-20261208-D - [Acta] Second
- [x] TODO-20261208-E - [Done] Checked
- [ ] TODO-20261208-F - [Merx/HFN]  Spaced
- [ ] no id [Loose] item

## Klart
- [ ] TODO-20261101-G - [Old] Finished
"""


class ProjectsTests(unittest.TestCase):
    def test_open_items_in_active_sections_grouped_by_project(self):
        found = projects.active_projects(TODO.lstrip("﻿"))
        self.assertEqual(found, [(2, "Acta"), (1, "Merx/HFN"), (1, "Trademax")])
        self.assertEqual(projects.lines_for(found, None, 30), ["Acta", "Merx/HFN", "Trademax"])

    def test_reads_file_with_bom_and_reports_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "TODO.md"
            path.write_text(TODO, encoding="utf-8")
            self.assertEqual(projects.read_projects(path)[0], (2, "Acta"))
            with self.assertRaisesRegex(projects.ReadError, "not found"):
                projects.read_projects(Path(directory) / "missing.md")

    def test_settings_can_point_to_another_file(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "settings.json").write_text(json.dumps({"todo": "~/x/TODO.md"}), encoding="utf-8")
            with patch.dict(os.environ, {"HERDR_PLUGIN_CONFIG_DIR": directory}):
                self.assertEqual(projects.todo_path(), Path(os.path.expanduser("~/x/TODO.md")))
        with patch.dict(os.environ, {"HERDR_PLUGIN_CONFIG_DIR": ""}):
            self.assertEqual(projects.todo_path(), projects.DEFAULT_TODO)

    def test_empty_and_stale_states(self):
        self.assertEqual(projects.lines_for([], None, 30), ["No active projects"])
        lines = projects.lines_for([(1, "Acta")], "TODO.md unreadable", 40)
        self.assertEqual(lines[0], "! TODO.md unreadable · stale")
        self.assertEqual(projects.lines_for(None, None, 30), ["… Loading"])

    def test_projects_are_grouped_with_priority_first(self):
        categories = projects.parse_categories("""# Kategorier
Text.

## WSG
- wesports-data
- 🔥 Merx

## VTX
- Vartex
- 🔥 Outlook / Vartex
- Empty
""")
        self.assertEqual(categories[1], ("VTX", [("Vartex", False), ("Outlook / Vartex", True), ("Empty", False)]))
        lines = projects.lines_for([(2, "Acta")], None, 40, categories)
        self.assertEqual(lines, ["WSG", "🔥 Merx", "📁 wesports-data", "",
                                 "VTX", "🔥 Outlook / Vartex", "📁 Empty", "📁 Vartex"])
        self.assertEqual(lines[2].color, "90")
        self.assertEqual(lines[1].color, "1;33")
        self.assertEqual(lines[0].color, "1")

    def test_missing_categories_file_keeps_the_flat_list(self):
        self.assertEqual(projects.read_categories(Path(tempfile.gettempdir()) / "no-such-projects.md"), [])
        self.assertEqual(projects.lines_for([(1, "Acta")], None, 30, []), ["Acta"])

    def test_names_are_sanitized(self):
        found = projects.active_projects("## Pågår\n- [ ] TODO-1 - [A\x1b[2Jb] x\n")
        self.assertNotIn("\x1b", "".join(projects.lines_for(found, None, 30)))


if __name__ == "__main__":
    unittest.main()
