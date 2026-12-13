"""Tests for scheduled runner source-failure isolation."""
import unittest

from railway_app.runner import optional_source_unavailable


class OptionalSourceOutageTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
