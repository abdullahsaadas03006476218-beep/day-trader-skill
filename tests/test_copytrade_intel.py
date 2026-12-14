import unittest
from datetime import datetime, timedelta, timezone

from railway_app.copytrade_intel import assess_provider, evaluate_copy_consensus


class CopyTradeIntelligenceTests(unittest.TestCase):
    def provider(self, pid="p1", **changes):
        value = {
            "provider_id": pid, "verified_live": True, "track_record_days": 180,
            "closed_trades": 300, "profit_factor": 1.8, "max_drawdown_pct": 8,
            "avg_r_multiple": 0.35, "max_risk_per_trade_pct": 0.5,
            "martingale": False, "grid": False,
        }
        value.update(changes)
        return value

    def signal(self, pid, now, side="BUY"):
        entry, stop, target = (100, 99, 102) if side == "BUY" else (100, 101, 98)
        return {"provider_id": pid, "symbol": "BTCUSD", "side": side,
                "timestamp": now.isoformat(), "entry": entry,
                "stop_loss": stop, "take_profit": target}

    def test_provider_claims_are_never_source_verification(self):
        result = assess_provider(self.provider())
        self.assertTrue(result["quantitative_eligible"])
        self.assertFalse(result["source_verified"])
        self.assertEqual(result["verification_status"], "QUANTITATIVE_SCREEN_PASS_UNVERIFIED")
        self.assertEqual(result["source_evidence"]["platform_identity"], "NOT_VERIFIED")
        self.assertEqual(result["source_evidence"]["raw_trade_history"], "NOT_PROVIDED")

    def test_martingale_provider_is_rejected(self):
        result = assess_provider(self.provider(martingale=True))
        self.assertFalse(result["quantitative_eligible"])
        self.assertTrue(any("Martingale" in reason for reason in result["reasons"]))

    def test_short_history_and_high_drawdown_are_rejected(self):
        result = assess_provider(self.provider(track_record_days=30, max_drawdown_pct=30))
        self.assertFalse(result["quantitative_eligible"])

    def test_unverified_provider_claims_cannot_create_consensus(self):
        now = datetime.now(timezone.utc)
        result = evaluate_copy_consensus({
            "providers": [self.provider("p1"), self.provider("p2")],
            "signals": [self.signal("p1", now), self.signal("p2", now)],
        }, now=now)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIsNone(result["candidate_direction"])
        self.assertEqual(result["independently_verified_provider_count"], 0)
        self.assertEqual(result["copy_signal_status"], "UNVERIFIED_WAIT")

    def test_trusted_adapter_attestation_is_required_for_consensus(self):
        now = datetime.now(timezone.utc)
        result = evaluate_copy_consensus({
            "providers": [self.provider("p1"), self.provider("p2")],
            "signals": [self.signal("p1", now), self.signal("p2", now)],
        }, now=now, verified_provider_ids={"p1", "p2"})
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["candidate_direction"], "BUY")
        self.assertEqual(result["independently_verified_provider_count"], 2)
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["exness_access"], "not_used")

    def test_stale_signal_does_not_count(self):
        now = datetime.now(timezone.utc)
        old = now - timedelta(minutes=10)
        result = evaluate_copy_consensus({
            "providers": [self.provider("p1"), self.provider("p2")],
            "signals": [self.signal("p1", old), self.signal("p2", now)],
        }, now=now, verified_provider_ids={"p1", "p2"})
        self.assertEqual(result["decision"], "WAIT")

    def test_conflicting_consensus_returns_wait(self):
        now = datetime.now(timezone.utc)
        result = evaluate_copy_consensus({
            "providers": [self.provider("p1"), self.provider("p2"), self.provider("p3"), self.provider("p4")],
            "signals": [self.signal("p1", now, "BUY"), self.signal("p2", now, "BUY"),
                        self.signal("p3", now, "SELL"), self.signal("p4", now, "SELL")],
        }, now=now, verified_provider_ids={"p1", "p2", "p3", "p4"})
        self.assertEqual(result["decision"], "WAIT")
        self.assertIsNone(result["candidate_direction"])

    def test_bad_risk_reward_geometry_is_ignored(self):
        now = datetime.now(timezone.utc)
        bad = self.signal("p1", now)
        bad["take_profit"] = 100.5
        result = evaluate_copy_consensus({
            "providers": [self.provider("p1"), self.provider("p2")],
            "signals": [bad, self.signal("p2", now)],
        }, now=now, verified_provider_ids={"p1", "p2"})
        self.assertEqual(result["decision"], "WAIT")

    def test_invalid_payload_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_copy_consensus([])


if __name__ == "__main__":
    unittest.main()
