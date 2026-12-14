"""Tests for scheduled runner source-failure isolation."""
import unittest

from railway_app.runner import optional_source_unavailable, is_expected_orb_session_noop, build_skill_health


class OptionalSourceOutageTests(unittest.TestCase):

    def test_orb_after_entry_cutoff_is_expected_noop(self):
        self.assertTrue(is_expected_orb_session_noop(
            "It is 3:46 PM ET, after 15:30, your last time for new entries (no_entries_after)."
        ))

    def test_orb_market_closed_is_expected_noop(self):
        self.assertTrue(is_expected_orb_session_noop("Market closed: no session on this date."))

    def test_orb_unrelated_runtime_error_is_not_noop(self):
        self.assertFalse(is_expected_orb_session_noop("HTTP 500: invalid response schema"))

    def test_sec_network_outage_is_nonfatal_source_state(self):
        self.assertTrue(optional_source_unavailable(
            "trader-analyst",
            "facts: could not reach https://www.sec.gov/files/company_tickers.json: [Errno 101] Network is unreachable",
        ))

    def test_sec_transient_http_errors_are_source_outages(self):
        for code in (408, 425, 429, 500, 502, 503, 504):
            with self.subTest(code=code):
                self.assertTrue(optional_source_unavailable("trader-analyst", "HTTP %s for SEC" % code))

    def test_sec_timeout_is_an_optional_source_outage(self):
        self.assertTrue(optional_source_unavailable("trader-analyst", "Timed out"))

    def test_sec_not_found_is_not_silently_ignored(self):
        self.assertFalse(optional_source_unavailable("trader-analyst", "HTTP 404 for SEC"))

    def test_other_skill_failures_remain_fatal(self):
        self.assertFalse(optional_source_unavailable("trader-scanner", "Network is unreachable"))

    def test_unrelated_sec_errors_remain_fatal(self):
        self.assertFalse(optional_source_unavailable("trader-analyst", "invalid SEC User-Agent"))


class SkillHealthAuditTests(unittest.TestCase):

    def setUp(self):
        self.conditions = {
            "has_watchlist": False, "has_entry": False, "has_plan": False,
            "has_config": False, "has_orders": False, "alerts_enabled": False,
            "analyst_configured": False,
        }

    def test_audit_reports_all_eleven_skills(self):
        audit = build_skill_health([], self.conditions)
        self.assertEqual(len(audit["skills"]), 11)
        self.assertEqual(audit["execution"], "analysis_only_no_broker_orders")

    def test_smoke_check_is_not_misreported_as_live_execution(self):
        result = {"skill": "trader-risk", "command": ["check.py", "--help"],
                  "status": "success", "finished_at": "2026-12-15T00:00:00Z"}
        audit = build_skill_health([result], self.conditions)
        risk = next(item for item in audit["skills"] if item["module"] == "trader-risk")
        self.assertEqual(risk["runtime_status"], "waiting_for_input")
        self.assertEqual(risk["smoke_status"], "success")

    def test_live_no_signal_is_a_successful_runtime_state(self):
        result = {"skill": "trader-entry", "command": ["entry.py", "watchlist"],
                  "status": "no_signal", "finished_at": "2026-12-15T00:00:00Z"}
        audit = build_skill_health([result], self.conditions)
        entry = next(item for item in audit["skills"] if item["module"] == "trader-entry")
        self.assertEqual(entry["runtime_status"], "running_no_signal")

    def test_alerts_are_explicitly_waiting_for_rules(self):
        audit = build_skill_health([], self.conditions)
        alerts = next(item for item in audit["skills"] if item["module"] == "trader-alerts")
        self.assertEqual(alerts["runtime_status"], "waiting_for_input")
        self.assertIn("alert rules", alerts["reason"])


if __name__ == "__main__":
    unittest.main()


class ContinuousWorkerTests(unittest.TestCase):

    def test_worker_waits_only_for_remaining_cycle_interval(self):
        from railway_app.worker import next_delay
        self.assertEqual(next_delay(900, 12.5), 887.5)

    def test_worker_never_overlaps_a_slow_cycle(self):
        from railway_app.worker import next_delay
        self.assertEqual(next_delay(900, 950), 0.0)


