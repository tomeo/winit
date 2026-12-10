"""Offline tests for the Pulse panel; no network or wsg calls."""

import unittest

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
        self.assertEqual([str(line) for line in lines if not line.startswith("  ")],
                         ["× Sites", "? Garp", "Klarna degraded"])
        self.assertEqual((lines[-1].color, lines[-1].badge), ("90", "degraded"))
        self.assertIn("\033[1;97;41m degraded \033[0m", pulse.styled_line(lines[-1], 0, 40))
        self.assertIn("  2 of 9 brands need attention", lines)
        self.assertEqual(pulse.lines_for(data, None, pulse.fit.UNWRAPPED, titles_only=True),
                         ["× Sites", "? Garp", "Klarna degraded"])

    def test_services_one_per_item(self):
        self.assertEqual(pulse.services("Cloudflare (degraded), OpenAI"),
                         [("Cloudflare", "degraded"), ("OpenAI", "")])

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
