"""Offline regression tests for the daily agenda. No live calendar is queried."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("panel", Path(__file__).with_name("panel.py"))
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)


def event(now, start_hours=1, end_hours=2, **changes):
    result = {
        "subject": "Planning", "type": "singleInstance", "showAs": "busy",
        "start": {"dateTime": (now + timedelta(hours=start_hours)).astimezone(timezone.utc).isoformat(), "timeZone": "UTC"},
        "end": {"dateTime": (now + timedelta(hours=end_hours)).astimezone(timezone.utc).isoformat(), "timeZone": "UTC"},
    }
    result.update(changes)
    return result


class AgendaTests(unittest.TestCase):
    def setUp(self):
        account = patch.object(panel, "configured_account", return_value="test@example.com")
        account.start()
        self.addCleanup(account.stop)
        self.now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)

    def test_only_ongoing_and_remaining_today_in_order(self):
        events = [event(self.now, 2, 3, subject="Later"),
                  event(self.now, -1, 1, subject="Ongoing"),
                  event(self.now, -2, 0), event(self.now, 24, 25)]
        self.assertEqual([x[2] for x in panel.remaining(events, self.now)], ["Ongoing", "Later"])

    def test_hidden_events(self):
        variants = [dict(isCancelled=True), dict(isAllDay=True), dict(showAs="free"),
                    dict(responseStatus={"response": "declined"}),
                    dict(subject="🔒 Upptagen", type="occurrence"),
                    dict(subject="🚗 Restid", type="occurrence")]
        self.assertEqual(panel.remaining([event(self.now, **v) for v in variants], self.now), [])
        self.assertEqual(len(panel.remaining([event(self.now, subject="🔒 Upptagen")], self.now)), 1)

    def test_utc_response_without_offset(self):
        parsed = panel.parse_time({"dateTime": "2026-12-08T13:00:00.0000000", "timeZone": "UTC"})
        self.assertEqual(parsed, datetime(2026, 12, 8, 13, tzinfo=timezone.utc))

    def test_unexpected_zone_is_an_error(self):
        with self.assertRaises(panel.FetchError):
            panel.parse_time({"dateTime": "2026-12-08T13:00:00", "timeZone": "unknown"})

    def test_day_bounds_at_swedish_dst_transitions(self):
        # This plugin deliberately uses the verified Stockholm Windows timezone.
        for date, expected_hours in [(datetime(2026, 3, 29, 12), 23), (datetime(2026, 10, 25, 12), 25)]:
            start, end = panel.day_bounds(date.astimezone())
            self.assertEqual((end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds() / 3600, expected_hours)

    def test_pagination_and_account_verification(self):
        credentials = type("Token", (), {"returncode": 0, "stdout": "test-token"})()
        responses = [{"mail": "test@example.com"},
                     {"value": [event(self.now)], "@odata.nextLink": panel.GRAPH + "/next"},
                     {"value": [event(self.now, 2, 3)]}]
        with patch.object(panel.subprocess, "run", return_value=credentials), patch.object(panel, "read_json", side_effect=responses) as read:
            result = panel.fetch_events(self.now)
        self.assertEqual(len(result), 2)
        self.assertIn("endDateTime=", read.call_args_list[1].args[0])

    def test_other_account_is_not_displayed(self):
        credentials = type("Token", (), {"returncode": 0, "stdout": "test-token"})()
        with patch.object(panel.subprocess, "run", return_value=credentials), patch.object(panel, "read_json", return_value={"mail": "other@example.com"}):
            with self.assertRaisesRegex(panel.FetchError, "Wrong account"):
                panel.fetch_events(self.now)

    def test_pagination_never_leaks_bearer_to_other_host(self):
        with patch.object(panel.urllib.request, "urlopen") as request:
            with self.assertRaises(panel.FetchError):
                panel.read_json("https://example.com/next", "test-token", float("inf"))
            request.assert_not_called()

    def test_no_data_and_stale_data_are_distinct(self):
        empty = "\n".join(panel.lines_for([], self.now, self.now, None, 45))
        error = "\n".join(panel.lines_for([], self.now, None, "Fetch failed", 45))
        stale = "\n".join(panel.lines_for([event(self.now)], self.now, self.now, "Fetch failed", 45))
        self.assertIn("✓ All done", empty)
        self.assertNotIn("✓ All done", error)
        self.assertIn("! Fetch failed", error)
        self.assertIn("stale", stale)

    def test_countdown_bar_to_next_meeting(self):
        events = [event(self.now, -1, 0, subject="Done"), event(self.now, 0.5, 1, subject="Next")]
        lines = panel.lines_for(events, self.now, self.now, None, 22)
        self.assertEqual(lines[0], "30m " + "█" * 8 + "░" * 8)
        self.assertEqual(lines[0].color, "36")
        self.assertEqual(lines[1], "")
        soon = panel.lines_for([event(self.now, 2 / 60, 1)], self.now, self.now, None, 22)[0]
        self.assertTrue(soon.startswith("2m █░"))
        self.assertEqual(soon.color, "1;33")
        far = panel.lines_for([event(self.now, 1.5, 2)], self.now, self.now, None, 22)[0]
        self.assertEqual(far, "1h 30m " + "█" * 13)

    def test_countdown_does_not_widen_the_column(self):
        lines = panel.lines_for([event(self.now, 0.5, 1)], self.now, self.now, None, panel.fit.UNWRAPPED)
        self.assertEqual(lines[0], "30m " + "█" * 3 + "░" * 3)

    def test_no_countdown_during_a_meeting(self):
        events = [event(self.now, -0.5, 0.5, subject="Ongoing"), event(self.now, 1, 2, subject="Next")]
        lines = panel.lines_for(events, self.now, self.now, None, 22)
        self.assertTrue(lines[0].endswith(" NOW"))

    def test_no_countdown_without_upcoming_meeting(self):
        lines = panel.lines_for([event(self.now, -0.5, 0.5)], self.now, self.now, None, 22)
        self.assertTrue(lines[0][0].isdigit() and ":" in lines[0])

    def test_terminal_controls_are_removed(self):
        title = panel.clean("Meeting\x1b[2J\n\x07title")
        self.assertNotIn("\x1b", title)
        self.assertNotIn("\x07", title)
        self.assertNotIn("\n", title)


if __name__ == "__main__":
    unittest.main()
