"""Offline tests for problem selection, safe URLs and stale Site Watch data."""

from datetime import datetime, timedelta, timezone
import subprocess
import unittest
from unittest.mock import patch

import site_watch as watch


def target(**changes):
    row = {"domain": "shop.example.com", "path": "/", "state": "active",
           "lastOutcome": "ok", "lastStatus": 200, "incidentStatus": None}
    row.update(changes)
    return row


class SiteWatchTests(unittest.TestCase):
    def test_healthy_and_muted_targets_are_hidden(self):
        rows = [target(), target(lastOutcome="blocked", state="muted"),
                target(lastOutcome="unreachable", inMaintenance=True),
                target(lastOutcome="content_fail", mutedUntil="2999-01-01 00:00:00")]
        self.assertEqual(watch.select_problems(rows), [])

    def test_blocked_is_hidden_unless_an_incident_is_open(self):
        self.assertEqual(watch.select_problems([target(lastOutcome="blocked", lastStatus=429)]), [])
        row = watch.select_problems([target(lastOutcome="blocked", lastStatus=429,
                                            incidentStatus="open", incidentSeverity="acute")])[0]
        self.assertEqual(row[2], "× ACUTE · 429")

    def test_all_problem_outcomes_and_open_incidents_are_visible(self):
        for outcome in watch.OUTCOMES:
            with self.subTest(outcome=outcome):
                self.assertEqual(len(watch.select_problems([target(lastOutcome=outcome)])), 1)
        for status in ("open", "acknowledged"):
            self.assertEqual(len(watch.select_problems([target(lastOutcome=None, incidentStatus=status, incidentSeverity="watch")])), 1)
        self.assertEqual(watch.select_problems([target(incidentStatus="open", incidentSeverity="watch")]), [])
        self.assertEqual(watch.select_problems([target(incidentStatus="resolved")]), [])

    def test_worst_status_wins_for_duplicate_urls(self):
        rows = watch.select_problems([target(lastOutcome="blocked"), target(lastOutcome="unreachable")])
        self.assertEqual(len(rows), 1)
        self.assertIn("UNREACHABLE", rows[0][2])

    def test_incident_start_gives_the_age(self):
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        opened = watch.opened_by_target([
            {"targetId": "t1", "status": "open", "openedAt": "2026-12-09 09:30:00"},
            {"targetId": "t1", "status": "resolved", "openedAt": "2026-12-01 00:00:00"},
            {"targetId": None, "status": "open", "openedAt": "2026-12-09 11:00:00"}])
        rows = watch.select_problems([target(targetId="t1", lastOutcome="unreachable", lastStatus=520)], now, opened)
        self.assertEqual(watch.lines_for(rows, None, 60, now), ["520 shop.example.com 2h"])

    def test_without_incident_the_panel_counts_from_first_sight(self):
        start = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        seen = watch.FirstSeen()
        old = watch.select_problems([target(lastOutcome="degraded", lastStatus=503)], start)
        seen.update(old, start)
        later = start + timedelta(minutes=10)
        new = watch.select_problems([target(lastOutcome="degraded", lastStatus=503),
                                     target(domain="b.example.com", lastOutcome="unreachable", lastStatus=None)], later)
        seen.update(new, later)
        lines = watch.lines_for(new, None, 60, later + timedelta(minutes=5), seen.since)
        self.assertEqual(lines, ["--- b.example.com 5m", "503 shop.example.com ≥15m"])
        seen.update([], later)
        self.assertEqual(seen.since, {})

    def test_age_units(self):
        self.assertEqual([watch.age(s) for s in (30, 600, 7200, 3 * 86400)], ["<1m", "10m", "2h", "3d"])

    def test_urls_preserve_paths_without_queries_or_fragments(self):
        url = watch.target_url(target(path="/checkout?a=secret#fragment"))
        self.assertEqual(url, "https://shop.example.com/checkout")
        for domain in ("user:password@example.com", "bad.example/path", "bad domain", ""):
            with self.assertRaises(ValueError):
                watch.target_url(target(domain=domain))

    def test_expired_mute_is_visible(self):
        now = datetime.now(timezone.utc)
        row = target(lastOutcome="degraded", mutedUntil=(now-timedelta(hours=1)).isoformat())
        self.assertEqual(len(watch.select_problems([row], now)), 1)

    def test_failure_never_looks_like_all_clear(self):
        self.assertIn("✓ All clear", watch.lines_for([], None, 36))
        failed = "\n".join(watch.lines_for(None, "Timeout", 36))
        stale = "\n".join(watch.lines_for([], "Timeout", 36))
        self.assertNotIn("All clear", failed)
        self.assertNotIn("All clear", stale)
        self.assertIn("stale", stale)

    def test_invalid_payload_is_a_failure(self):
        response = type("Response", (), {"returncode": 0, "stdout": '{}'})()
        with patch.object(watch.subprocess, "run", return_value=response):
            with self.assertRaises(watch.FetchError):
                watch.fetch_problems()

    def test_timeout_and_api_errors_are_safe(self):
        with patch.object(watch.subprocess, "run", side_effect=subprocess.TimeoutExpired("wsg",12)):
            with self.assertRaisesRegex(watch.FetchError,"Timeout"):
                watch.fetch_problems()
        response = type("Response", (), {"returncode": 1, "stdout": 'private data'})()
        with patch.object(watch.subprocess, "run", return_value=response):
            with self.assertRaisesRegex(watch.FetchError,"Site Watch unavailable"):
                watch.fetch_problems()


if __name__ == "__main__":
    unittest.main()
