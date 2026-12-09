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
