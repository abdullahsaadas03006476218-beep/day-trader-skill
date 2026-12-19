from pathlib import Path
import unittest


class TradingViewMTFStrategyContractTests(unittest.TestCase):
    def setUp(self):
        self.source = Path("tradingview/AB_ALVI_MTF_Confluence_v1.pine").read_text()

    def test_strategy_is_15m_with_confirmed_4h_and_1h_context(self):
        self.assertIn('timeframe.multiplier == 15', self.source)
        self.assertIn('TF_TREND = "240"', self.source)
        self.assertIn('TF_MOMENTUM = "60"', self.source)
        self.assertIn('close[1], lookahead=barmerge.lookahead_on', self.source)
        self.assertIn('ta.ema(close, emaLength)[1]', self.source)

    def test_risk_is_hard_capped_at_half_percent(self):
        self.assertIn('maxval=0.50', self.source)
        self.assertIn('riskCash = strategy.equity * riskPct / 100.0', self.source)

    def test_long_short_confirmation_and_three_targets_exist(self):
        for token in (
            'momentumLong', 'momentumShort', 'close > high[1]',
            'close < low[1]', '"L-TP1"', '"L-TP2"', '"L-TP3"',
            '"S-TP1"', '"S-TP2"', '"S-TP3"',
        ):
            self.assertIn(token, self.source)

    def test_no_live_execution_integration(self):
        self.assertIn('no broker connector, webhook, or live execution capability', self.source)
        self.assertIn('informational only', self.source.lower())


if __name__ == "__main__":
    unittest.main()
