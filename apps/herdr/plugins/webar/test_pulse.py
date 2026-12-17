"""Offline tests for the Pulse panel; no network or wsg calls."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pulse


def panel(title, state, summary="", advisory=False):
    return {"id": title, "title": title, "state": state, "summary": summary, "advisory": advisory}


class PulseTests(unittest.TestCase):
    def test_all_ok_is_one_green_line(self):
        data = {"panels": [panel("Sites", "ok"), panel("Garp", "ok")], "exceptions": []}
        self.assertEqual(pulse.lines_for(data, None, 40), ["✓ Order flow OK"])

    def test_problems_are_listed_worst_first(self):
        data = {"panels": [panel("Third parties", "issue", "Klarna (degraded)", True),
                           panel("Garp", "unknown", "Observations unavailable"),
                           panel("Sites", "issue", "2 of 9 brands need attention")],
                "exceptions": [panel("Addnature order matching", "ok")]}
        lines = pulse.lines_for(data, None, 40)
        self.assertEqual([str(line) for line in lines if line and not line.startswith("  ")],
                         ["× Sites", "? Garp", "DEG Klarna"])
        self.assertEqual((lines[-1].color, lines[-1].badge), ("90", "DEG"))
        self.assertIn("\033[1;97;41m DEG \033[0m", pulse.styled_line(lines[-1], 0, 40))
        self.assertEqual(lines[-2], "")
        self.assertIn("  2 of 9 brands need attention", lines)
        self.assertEqual(pulse.lines_for(data, None, pulse.fit.UNWRAPPED, titles_only=True),
                         ["× Sites", "? Garp", "", "DEG Klarna"])

    def test_failing_process_is_named_with_its_age(self):
        now = 1_800_000_000
        stamp = lambda seconds: datetime.fromtimestamp(now - seconds, timezone.utc).isoformat()
        task = {"id": "ongoing-main", "state": "Ready", "enabled": True, "lastRunAt": stamp(780),
                "nextRunAt": None, "result": 267014, "runLimitSeconds": 3600}
        ok = dict(task, id="ongoing-b2b", result=0)
        sync = {"hosts": [{"host": "integration", "observedAt": stamp(60), "receivedAt": stamp(60),
                           "components": [task, ok]}]}
        found = [row for row in pulse.sync_problems(sync, now) if row[0] == "transfer"]
        self.assertEqual([row[2] for row in found], ["Ongoing_Hästveda"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "since.json"
            since = pulse.track(found, now, path)
            self.assertEqual(pulse.track(found, now + 3600, path), since)
            self.assertEqual(pulse.track([], now, path), {})
        data = {"panels": [panel("Garp to Ongoing", "issue", "1 of 2 process checks need attention")],
                "details": {"found": found, "since": since}}
        data["panels"][0]["id"] = "transfer"
        self.assertEqual(pulse.lines_for(data, None, 40, now=now), ["13m Ongoing_Hästveda"])
        self.assertEqual(pulse.lines_for(data, None, 40, now=now)[0].badge, "13m")

    def test_services_one_per_item(self):
        self.assertEqual(pulse.services("Cloudflare (degraded), OpenAI"),
                         [("Cloudflare", "degraded"), ("OpenAI", "")])

    def test_order_attention_names_the_instance_and_reason(self):
        order = panel("Order channels", "issue", "1 of 3 instances need attention")
        order["details"] = [{"name": "Fitness", "state": "issue",
                             "reason": "Latest webshop order is older than the active limit."}]
        data = {"panels": [order]}
        lines = pulse.lines_for(data, None, 36)
        self.assertEqual(lines[0], "× Order channels: Fitness")
        self.assertIn("older than the active limit.", " ".join(str(line).strip() for line in lines))
        self.assertNotIn("1 of 3", " ".join(lines))
        self.assertEqual(pulse.lines_for(data, None, pulse.fit.UNWRAPPED, titles_only=True),
                         ["× Order channels: Fitness"])
        order["details"][0].update(name="MC\x1b[2J", state="unknown", reason="Snapshot missing")
        lines = pulse.lines_for(data, None, 40)
        self.assertTrue(lines[0].startswith("? Order channels: MC"))
        self.assertNotIn("\x1b", "".join(lines))

    def test_single_order_exceptions_are_not_shown(self):
        data = {"panels": [panel("Sites", "ok")], "exceptions": [panel("Rull order matching", "issue", "late")]}
        self.assertEqual(pulse.lines_for(data, None, 40), ["✓ Order flow OK"])

    def test_error_keeps_last_result_marked_stale(self):
        data = {"panels": [panel("Sites", "ok")]}
        lines = pulse.lines_for(data, "Pulse unavailable", 40)
        self.assertEqual(lines[0], "! Pulse unavailable · stale")
        self.assertEqual(lines[-1], "✓ Order flow OK")
        self.assertEqual(pulse.lines_for(None, None, 40), ["… Loading"])

    def test_external_text_is_sanitized(self):
        data = {"panels": [panel("Sites\x1b[2J", "issue", "bad\x07")]}
        self.assertNotIn("\x1b", "".join(pulse.lines_for(data, None, 40)))


if __name__ == "__main__":
    unittest.main()
