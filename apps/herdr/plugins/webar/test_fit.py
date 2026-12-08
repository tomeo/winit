"""Offline tests for fitting the column to its content; no live Herdr calls."""

import os
import tempfile
import unittest
from unittest.mock import patch

import fit


def layout(ratio, total=146):
    left = round(ratio * total)
    return {"layouts": [{
        "tab_id": "w:t", "zoomed": False, "area": {"width": total, "height": 48},
        "splits": [{"direction": "right", "ratio": ratio,
                    "rect": {"x": 0, "y": 0, "width": total, "height": 48}},
                   {"direction": "down", "ratio": 0.5,
                    "rect": {"x": left, "y": 0, "width": total - left, "height": 48}}],
        "panes": [{"pane_id": "w:main", "rect": {"x": 0, "y": 0, "width": left, "height": 48}},
                  {"pane_id": "w:today", "rect": {"x": left, "y": 0, "width": total - left, "height": 24}},
                  {"pane_id": "w:sites", "rect": {"x": left, "y": 24, "width": total - left, "height": 24}}]}]}


class FitTests(unittest.TestCase):
    def test_need_measures_longest_line_in_cells(self):
        self.assertEqual(fit.need(["09:00–10:00 NOW", "short"]), 17)
        self.assertEqual(fit.need(["ok"]), fit.MIN_COLUMNS)
        self.assertEqual(fit.need(["x" * 30]), 32)
        self.assertEqual(fit.need(["会議" * 10]), 42)

    def test_target_is_clamped(self):
        self.assertEqual(fit.target(146, 5), fit.MIN_COLUMNS)
        self.assertEqual(fit.target(146, 30), 30)
        self.assertEqual(fit.target(146, 500), 48)
        self.assertEqual(fit.target(80, 500), 32)
        self.assertEqual(fit.target(146), fit.DEFAULT_COLUMNS)

    def test_shrinks_wide_column(self):
        direction, amount = fit.resize_step(layout(0.75), "w:sites", 20)
        self.assertEqual(direction, "right")
        self.assertAlmostEqual(0.75 + amount, (146 - 20) / 146, places=5)

    def test_grows_narrow_column(self):
        direction, amount = fit.resize_step(layout(0.9), "w:today", 30)
        self.assertEqual(direction, "left")
        self.assertAlmostEqual(0.9 - amount, (146 - 30) / 146, places=5)

    def test_fitting_column_is_left_alone(self):
        self.assertIsNone(fit.resize_step(layout((146 - 30) / 146), "w:today", 30))

    def test_zoomed_tab_is_left_alone(self):
        snap = layout(0.75); snap["layouts"][0]["zoomed"] = True
        self.assertIsNone(fit.resize_step(snap, "w:today", 20))

    def test_own_pane_is_found_after_a_move(self):
        snap = {"panes": [{"pane_id": "w9:p4", "label": "Site Watch", "cwd": str(fit.ROOT)},
                          {"pane_id": "w9:p1", "label": "Site Watch", "cwd": "C:/elsewhere"}]}
        self.assertEqual(fit.own_pane(snap, "sites", "w1:old"), "w9:p4")
        self.assertEqual(fit.own_pane(snap, "today", "w1:old"), "w1:old")

    def test_recorded_widths_take_the_widest_panel(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, {"HERDR_PLUGIN_STATE_DIR": directory}):
            self.assertIsNone(fit.wanted())
            fit.record("today", 22)
            fit.record("sites", 35)
            self.assertEqual(fit.wanted(), 35)
            fit.record("sites", 18)
            self.assertEqual(fit.wanted(), 22)


if __name__ == "__main__":
    unittest.main()
