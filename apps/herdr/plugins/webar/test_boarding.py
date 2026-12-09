"""Offline tests for the onboarding/offboarding panel; uses only a temporary file."""

from datetime import date
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import boarding

TEXT = """﻿# On- och offboarding

Format: `- [ ] on|off ÅÅÅÅ-MM-DD Namn [Bolag] fritext`

## Pågår
- [ ] on 2027-02-08 Åsa Exempel [Co] TODO-1
- [ ] off ? Bo Exempel [Co] waiting
- [ ] on 2026-11-30 Cia Exempel [Co] TODO-2
- [x] off 2026-11-01 Done Person [Co]
- [ ] OFF 2026-12-20 No Company
- [ ] maybe 2026-12-01 Not An Item
"""


class BoardingTests(unittest.TestCase):
    def test_open_items_sorted_by_date_with_unknown_last(self):
        found = boarding.open_items(TEXT.lstrip("﻿"))
        self.assertEqual(found, [("on", date(2026, 11, 30), "Cia Exempel"),
                                 ("off", date(2026, 12, 20), "No Company"),
                                 ("on", date(2027, 2, 8), "Åsa Exempel"),
                                 ("off", None, "Bo Exempel")])
        lines = boarding.lines_for(found, None, 40, today=date(2026, 12, 9))
        self.assertEqual(lines, ["on  11-30 Cia Exempel", "off 12-20 No Company",
                                 "on  27-02-08 Åsa Exempel", "off   ?   Bo Exempel"])
        self.assertEqual(lines[0].color, "36")
        self.assertEqual(lines[1].color, "33")

    def test_reads_file_with_bom_and_reports_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ONOFFBOARDING.md"
            path.write_text(TEXT, encoding="utf-8")
            self.assertEqual(boarding.read_items(path)[0][2], "Cia Exempel")
            with self.assertRaisesRegex(boarding.ReadError, "not found"):
                boarding.read_items(Path(directory) / "missing.md")

    def test_settings_can_point_to_another_file(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "settings.json").write_text(json.dumps({"boarding": "~/x/B.md"}), encoding="utf-8")
            with patch.dict(os.environ, {"HERDR_PLUGIN_CONFIG_DIR": directory}):
                self.assertEqual(boarding.boarding_path(), Path(os.path.expanduser("~/x/B.md")))
        with patch.dict(os.environ, {"HERDR_PLUGIN_CONFIG_DIR": ""}):
            self.assertEqual(boarding.boarding_path(), boarding.DEFAULT_FILE)

    def test_empty_and_stale_states(self):
        self.assertEqual(boarding.lines_for([], None, 30), ["✓ Nobody starting or leaving"])
        lines = boarding.lines_for([], "ONOFFBOARDING.md unreadable", 60)
        self.assertEqual(lines[0], "! ONOFFBOARDING.md unreadable · stale")
        self.assertEqual(boarding.lines_for(None, None, 30), ["… Loading"])

    def test_names_are_sanitized(self):
        found = boarding.open_items("- [ ] on ? A\x1b[2Jb [X]\n")
        self.assertNotIn("\x1b", "".join(boarding.lines_for(found, None, 30)))


if __name__ == "__main__":
    unittest.main()
