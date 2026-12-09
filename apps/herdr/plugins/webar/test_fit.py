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


def column_snapshot(heights, ratios):
    labels = list(fit.LABELS.values())[:len(heights)]
    panes, y = [], 0
    for index, height in enumerate(heights):
        panes.append({"pane_id": f"p{index}", "rect": {"x": 135, "y": y, "width": 28, "height": height}})
        y += height
    splits = [{"direction": "right", "ratio": 0.83, "rect": {"x": 0, "y": 0, "width": 163, "height": y}}]
    for index, ratio in enumerate(ratios):
        top = panes[index]["rect"]["y"]
        splits.append({"direction": "down", "ratio": ratio,
                       "rect": {"x": 135, "y": top, "width": 28, "height": y - top}})
    layout = {"tab_id": "t", "area": {"x": 0, "y": 0, "width": 163, "height": y},
              "panes": [{"pane_id": "work", "rect": {"x": 0, "y": 0, "width": 135, "height": y}}] + panes,
              "splits": splits}
    return {"layouts": [layout],
            "panes": [{"pane_id": p["pane_id"], "label": label} for p, label in zip(panes, labels)]}


class HeightTests(unittest.TestCase):
    def test_small_panels_get_what_they_need(self):
        self.assertEqual(fit.heights(50, [5, 30, 4, 30, 3]), [5, 19, 4, 19, 3])

    def test_leftover_goes_to_the_bottom_panel_when_all_fit(self):
        self.assertEqual(fit.heights(50, [5, 6, 4, 7, 3]), [5, 6, 4, 7, 28])

    def test_unknown_needs_share_the_rest_and_tiny_needs_get_a_minimum(self):
        self.assertEqual(fit.heights(30, [1, None, None]), [3, 14, 13])

    def test_top_panel_divides_the_column(self):
        snapshot = column_snapshot([10, 10, 10], [1 / 3, 0.5])
        needs = {"today": 4, "sites": 4, "pulse": 30}
        steps = fit.height_steps(snapshot, "p0", needs)
        self.assertEqual(steps, [("p1", "up", round(1 / 3 - 4 / 30, 6)), ("p2", "up", round(0.5 - 4 / 26, 6))])
        self.assertEqual(fit.height_steps(snapshot, "p1", needs), [])

    def test_a_column_that_fits_is_left_alone(self):
        snapshot = column_snapshot([4, 4, 22], [4 / 30, 4 / 26])
        self.assertEqual(fit.height_steps(snapshot, "p0", {"today": 4, "sites": 4, "pulse": 30}), [])

    def test_splits_stay_within_herdrs_limits(self):
        snapshot = column_snapshot([5, 5, 9, 6, 28], [0.1, 0.1, 0.209, 0.176])
        needs = {"today": 4, "sites": 4, "pulse": 9, "prs": 6, "projects": 17}
        self.assertEqual(fit.height_steps(snapshot, "p0", needs), [])

    def test_projects_takes_the_spare_rows_even_when_not_at_the_bottom(self):
        self.assertEqual(fit.heights(50, [5, 6, 4, 7, 3, 4], spare=4), [5, 6, 4, 7, 24, 4])

    def test_rows_lost_to_herdrs_limit_come_from_the_spare_panel(self):
        snapshot = column_snapshot([5, 5, 9, 6, 24, 4], [0.1, 0.1, 0.209, 0.176, 0.857])
        needs = {"today": 4, "sites": 4, "pulse": 9, "prs": 6, "projects": 17, "boarding": 6}
        self.assertEqual(fit.height_steps(snapshot, "p0", needs), [("p5", "up", round(0.857 - 22 / 28, 6))])

    def test_recorded_rows_are_read_back(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, {"HERDR_PLUGIN_STATE_DIR": directory}):
            fit.record("rows-prs", 7)
            self.assertEqual(fit.rows(), {"prs": 7})


if __name__ == "__main__":
    unittest.main()
