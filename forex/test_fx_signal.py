"""Offline tests for fx_signal. Run with: cd forex && python3 -m unittest test_fx_signal

These tests do not touch the network.
"""
import csv
import tempfile
import unittest
from pathlib import Path

import fx_signal as fx


class IndicatorTests(unittest.TestCase):
    def test_sma(self):
        out = fx.sma([1, 2, 3, 4, 5], 3)
        self.assertEqual(out[:2], [None, None])
        self.assertAlmostEqual(out[2], 2.0)
        self.assertAlmostEqual(out[4], 4.0)

    def test_rsi_all_gains_is_100(self):
        vals = [float(i) for i in range(1, 30)]
        self.assertAlmostEqual(fx.rsi(vals, 14)[-1], 100.0)

    def test_rsi_all_losses_is_0(self):
        vals = [float(100 - i) for i in range(30)]
        self.assertAlmostEqual(fx.rsi(vals, 14)[-1], 0.0)

    def test_rsi_flat_is_100_by_convention(self):
        # No losses at all -> RSI 100 in this implementation.
        self.assertAlmostEqual(fx.rsi([1.0] * 30, 14)[-1], 100.0)

    def test_rsi_short_input_returns_none(self):
        self.assertEqual(fx.rsi([1.0, 2.0], 14), [None, None])


class DecisionTests(unittest.TestCase):
    def test_buy(self):
        self.assertEqual(fx.decide(1.2, 1.1, 50), "BUY")

    def test_sell(self):
        self.assertEqual(fx.decide(1.1, 1.2, 50), "SELL")

    def test_buy_blocked_when_overbought(self):
        self.assertEqual(fx.decide(1.2, 1.1, 75), "HOLD")

    def test_sell_blocked_when_oversold(self):
        self.assertEqual(fx.decide(1.1, 1.2, 20), "HOLD")

    def test_missing_values_hold(self):
        self.assertEqual(fx.decide(None, 1.1, 50), "HOLD")


class ParseTests(unittest.TestCase):
    def test_parse_sorts_oldest_first(self):
        payload = {
            "values": [
                {"datetime": "2026-12-08 02:00:00", "open": "1", "high": "1", "low": "1", "close": "1.2"},
                {"datetime": "2026-12-08 01:00:00", "open": "1", "high": "1", "low": "1", "close": "1.1"},
            ]
        }
        candles = fx.parse_candles(payload)
        self.assertEqual(candles[0]["datetime"], "2026-12-08 01:00:00")
        self.assertEqual(candles[-1]["close"], 1.2)

    def test_error_payload_raises(self):
        with self.assertRaises(fx.DataError):
            fx.parse_candles({"status": "error"})


class LoggingTests(unittest.TestCase):
    def test_append_and_dedupe(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "signals.csv"
            self.assertFalse(fx.already_logged(path, "EUR/USD", "1h", "t1"))
            row = {k: "" for k in fx.FIELDS}
            row.update(symbol="EUR/USD", interval="1h", candle_time="t1", signal="HOLD")
            fx.append_row(path, row)
            self.assertTrue(fx.already_logged(path, "EUR/USD", "1h", "t1"))
            self.assertFalse(fx.already_logged(path, "EUR/USD", "1h", "t2"))
            self.assertFalse(fx.already_logged(path, "GBP/USD", "1h", "t1"))
            with path.open(newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 1)


class AnalyzeTests(unittest.TestCase):
    def test_too_few_candles(self):
        candles = [{"datetime": str(i), "close": 1.0} for i in range(10)]
        with self.assertRaises(fx.DataError):
            fx.analyze(candles, 20, 50, 14)

    def test_uptrend_gives_buy_or_hold(self):
        candles = [
            {"datetime": f"2026-01-01 {i:02d}:00:00", "close": 1.0 + i * 0.001}
            for i in range(60)
        ]
        result = fx.analyze(candles, 20, 50, 14)
        self.assertEqual(result["candle_time"], "2026-01-01 59:00:00")
        self.assertIn(result["signal"], {"BUY", "HOLD"})


if __name__ == "__main__":
    unittest.main()
