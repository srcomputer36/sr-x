"""Offline tests for fx_signal. Run with: cd forex && python3 -m unittest test_fx_signal

No test touches the network. Provider HTTP calls are replaced with mocks.
"""
import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fx_signal as fx

from datetime import datetime, timedelta


def _hourly(n, start="2026-01-01 00:00:00", step=0.001):
    t0 = datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
    return [
        {
            "datetime": (t0 + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S"),
            "open": 1, "high": 1, "low": 1,
            "close": 1.0 + i * step,
        }
        for i in range(n)
    ]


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


class TwelveDataTests(unittest.TestCase):
    def test_parses_and_sorts_oldest_first(self):
        payload = {
            "status": "ok",
            "values": [
                {"datetime": "2026-12-08 02:00:00", "open": "1", "high": "1", "low": "1", "close": "1.2"},
                {"datetime": "2026-12-08 01:00:00", "open": "1", "high": "1", "low": "1", "close": "1.1"},
            ],
        }
        with mock.patch.object(fx, "_get_json", return_value=payload):
            candles = fx.fetch_twelvedata("EUR/USD", "1h", 2, "key")
        self.assertEqual(candles[0]["datetime"], "2026-12-08 01:00:00")
        self.assertEqual(candles[-1]["close"], 1.2)

    def test_api_error_raises(self):
        payload = {"status": "error", "code": 401, "message": "bad key"}
        with mock.patch.object(fx, "_get_json", return_value=payload):
            with self.assertRaises(fx.DataError):
                fx.fetch_twelvedata("EUR/USD", "1h", 2, "key")

    def test_missing_key_is_config_error(self):
        with self.assertRaises(fx.ConfigError):
            fx.fetch_twelvedata("EUR/USD", "1h", 2, "")


class YahooTests(unittest.TestCase):
    def _payload(self):
        return {
            "chart": {
                "error": None,
                "result": [
                    {
                        "timestamp": [1764554400, 1764558000, 1764561600],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [1.1, 1.2, None],
                                    "high": [1.3, 1.4, None],
                                    "low": [1.0, 1.1, None],
                                    "close": [1.2, 1.3, None],
                                }
                            ]
                        },
                    }
                ],
            }
        }

    def test_parses_skips_nulls_and_converts_time(self):
        with mock.patch.object(fx, "_get_json", return_value=self._payload()) as m:
            candles = fx.fetch_yahoo("EUR/USD", "1h")
        self.assertEqual(len(candles), 2)  # the null row is skipped
        self.assertEqual(candles[0]["datetime"], "2025-12-01 02:00:00")
        self.assertEqual(candles[-1]["close"], 1.3)
        url = m.call_args[0][0]
        self.assertIn("EURUSD%3DX", url)  # EURUSD=X, URL-encoded
        self.assertIn("interval=1h", url)

    def test_chart_error_raises(self):
        payload = {"chart": {"result": None, "error": {"code": "Not Found", "description": "no data"}}}
        with mock.patch.object(fx, "_get_json", return_value=payload):
            with self.assertRaises(fx.DataError):
                fx.fetch_yahoo("EUR/USD", "1h")

    def test_unsupported_interval_is_config_error(self):
        with self.assertRaises(fx.ConfigError):
            fx.fetch_yahoo("EUR/USD", "4h")


class ParseTests(unittest.TestCase):
    def test_empty_candles_raise(self):
        with self.assertRaises(fx.DataError):
            fx._sorted_candles([])


class LoggingTests(unittest.TestCase):
    def test_append_and_dedupe(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "signals.csv"
            self.assertFalse(fx.already_logged(path, "yahoo", "EUR/USD", "1h", "t1"))
            row = {k: "" for k in fx.FIELDS}
            row.update(provider="yahoo", symbol="EUR/USD", interval="1h", candle_time="t1", signal="HOLD")
            fx.append_row(path, row)
            self.assertTrue(fx.already_logged(path, "yahoo", "EUR/USD", "1h", "t1"))
            self.assertFalse(fx.already_logged(path, "yahoo", "EUR/USD", "1h", "t2"))
            self.assertFalse(fx.already_logged(path, "twelvedata", "EUR/USD", "1h", "t1"))
            self.assertFalse(fx.already_logged(path, "yahoo", "GBP/USD", "1h", "t1"))
            with path.open(newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 1)


class AnalyzeTests(unittest.TestCase):
    def test_too_few_candles(self):
        candles = [{"datetime": str(i), "close": 1.0} for i in range(10)]
        with self.assertRaises(fx.DataError):
            fx.analyze(candles, 20, 50, 14)

    def test_uptrend_gives_buy_or_hold(self):
        candles = _hourly(60)
        result = fx.analyze(candles, 20, 50, 14)
        self.assertEqual(result["candle_time"], "2026-01-03 11:00:00")
        self.assertIn(result["signal"], {"BUY", "HOLD"})


class MainTests(unittest.TestCase):
    def test_yahoo_end_to_end_with_mock(self):
        candles = _hourly(60)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "signals.csv"
            with mock.patch.object(fx, "fetch_yahoo", return_value=candles):
                self.assertEqual(fx.main(["--provider", "yahoo", "--out", str(out)]), 0)
                # Running again must not add a duplicate row.
                self.assertEqual(fx.main(["--provider", "yahoo", "--out", str(out)]), 0)
            with out.open(newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["provider"], "yahoo")

    def test_twelvedata_without_key_exits_2(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(fx.main(["--provider", "twelvedata"]), 2)


if __name__ == "__main__":
    unittest.main()
