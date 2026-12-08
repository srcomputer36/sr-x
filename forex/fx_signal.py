#!/usr/bin/env python3
"""Fetch forex candles, compute indicators and log a rule-based signal.

Providers:
    yahoo       Yahoo Finance chart endpoint (no API key needed, default)
    twelvedata  Twelve Data time_series endpoint (needs TWELVEDATA_API_KEY)

No AI/LLM API is used. Only the Python standard library is required.

Usage:
    python3 fx_signal.py --provider yahoo --symbol EUR/USD --interval 1h
    export TWELVEDATA_API_KEY=your_key_here
    python3 fx_signal.py --provider twelvedata --symbol EUR/USD --interval 1h

Signal rules (simple trend-following with an RSI filter, for illustration only):
    BUY  : SMA(fast) > SMA(slow) and RSI < 70
    SELL : SMA(fast) < SMA(slow) and RSI > 30
    HOLD : otherwise

This is not financial advice.

Exit codes: 0 = success, 1 = data/API error, 2 = configuration error.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

TWELVEDATA_URL = "https://api.twelvedata.com/time_series"
YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
USER_AGENT = "Mozilla/5.0 (fx_signal; +https://github.com/srcomputer36/sr-x)"

# Twelve Data uses its own interval names. Map them to Yahoo's names.
YAHOO_INTERVALS = {
    "1min": "1m",
    "5min": "5m",
    "15min": "15m",
    "30min": "30m",
    "1h": "1h",
    "1day": "1d",
}
# How much history to request from Yahoo for each interval.
YAHOO_RANGES = {
    "1m": "5d",  # Yahoo keeps 1m data for only about 7 days
    "5m": "1mo",
    "15m": "1mo",
    "30m": "1mo",
    "1h": "6mo",
    "1d": "2y",
}

FIELDS = [
    "logged_at_utc",
    "provider",
    "symbol",
    "interval",
    "candle_time",
    "close",
    "sma_fast",
    "sma_slow",
    "rsi",
    "signal",
]

log = logging.getLogger("fx_signal")


class DataError(RuntimeError):
    """The provider failed or returned unusable data (exit code 1)."""


class ConfigError(RuntimeError):
    """Bad arguments or missing configuration (exit code 2)."""


# --------------------------------------------------------------------------- #
# HTTP helper
# --------------------------------------------------------------------------- #
def _get_json(url: str, timeout: int = 20, retries: int = 3) -> dict:
    """GET a URL and return parsed JSON. Retries network errors, 429 and 5xx.

    The URL may contain an API key, so it is never logged.
    """
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    last_err: Optional[Exception] = None

    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and exc.code < 500:
                # Client errors such as 401, 403 or 404 will not succeed on retry.
                raise DataError(f"HTTP {exc.code} from provider") from exc
            last_err = exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc

        log.warning("request attempt %d/%d failed: %s", attempt, retries, last_err)
        if attempt < retries:
            time.sleep(2**attempt)

    raise DataError(f"request failed after {retries} attempts: {last_err}")


# --------------------------------------------------------------------------- #
# Candle helpers
# --------------------------------------------------------------------------- #
def _make_candle(dt: str, o, h, l, c) -> dict:
    return {
        "datetime": dt,
        "open": float(o),
        "high": float(h),
        "low": float(l),
        "close": float(c),
    }


def _sorted_candles(candles: list[dict]) -> list[dict]:
    if not candles:
        raise DataError("provider returned no candles")
    # Datetimes are "YYYY-MM-DD HH:MM:SS" in UTC, so string sorting is chronological.
    candles.sort(key=lambda c: c["datetime"])
    return candles


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #
def fetch_twelvedata(symbol: str, interval: str, outputsize: int, api_key: str) -> list[dict]:
    if not api_key:
        raise ConfigError("TWELVEDATA_API_KEY is not set")

    query = urllib.parse.urlencode(
        {
            "symbol": symbol,
            "interval": interval,
            "outputsize": outputsize,
            "format": "JSON",
            "apikey": api_key,
        }
    )
    payload = _get_json(f"{TWELVEDATA_URL}?{query}")

    if payload.get("status") == "error":
        raise DataError(f"Twelve Data error {payload.get('code')}: {payload.get('message')}")

    values = payload.get("values")
    if not values:
        raise DataError("Twelve Data: response has no 'values'")

    candles = []
    for v in values:
        try:
            candles.append(_make_candle(v["datetime"], v["open"], v["high"], v["low"], v["close"]))
        except (KeyError, ValueError, TypeError) as exc:
            raise DataError(f"Twelve Data: malformed candle {v!r}: {exc}") from exc
    return _sorted_candles(candles)


def fetch_yahoo(symbol: str, interval: str, range_: Optional[str] = None) -> list[dict]:
    if interval not in YAHOO_INTERVALS:
        raise ConfigError(
            f"interval {interval!r} is not supported for Yahoo; "
            f"choose one of {sorted(YAHOO_INTERVALS)}"
        )
    yahoo_interval = YAHOO_INTERVALS[interval]
    yahoo_range = range_ or YAHOO_RANGES[yahoo_interval]

    # Yahoo forex tickers look like EURUSD=X.
    ticker = symbol.replace("/", "").upper() + "=X"
    url = YAHOO_URL.format(ticker=urllib.parse.quote(ticker)) + "?" + urllib.parse.urlencode(
        {"interval": yahoo_interval, "range": yahoo_range}
    )
    payload = _get_json(url)

    chart = payload.get("chart") or {}
    if chart.get("error"):
        err = chart["error"]
        raise DataError(f"Yahoo error: {err.get('description', err)}")

    results = chart.get("result") or []
    if not results:
        raise DataError("Yahoo: response has no result (check the symbol)")

    result = results[0]
    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []

    candles = []
    for i, ts in enumerate(timestamps):
        try:
            o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        except IndexError:
            continue
        if None in (o, h, l, c):
            # Yahoo returns null for gaps, so skip those candles.
            continue
        dt = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        candles.append(_make_candle(dt, o, h, l, c))
    return _sorted_candles(candles)


def fetch_candles(
    provider: str,
    symbol: str,
    interval: str,
    outputsize: int,
    yahoo_range: Optional[str],
    api_key: str,
) -> list[dict]:
    if provider == "yahoo":
        return fetch_yahoo(symbol, interval, yahoo_range)
    if provider == "twelvedata":
        return fetch_twelvedata(symbol, interval, outputsize, api_key)
    raise ConfigError(f"unknown provider {provider!r}")


# --------------------------------------------------------------------------- #
# Indicators (pure Python, no numpy/pandas needed)
# --------------------------------------------------------------------------- #
def sma(values: Sequence[float], period: int) -> list[Optional[float]]:
    """Simple moving average. Entries before the first full window are None."""
    out: list[Optional[float]] = [None] * len(values)
    for i in range(period - 1, len(values)):
        out[i] = sum(values[i - period + 1 : i + 1]) / period
    return out


def rsi(values: Sequence[float], period: int = 14) -> list[Optional[float]]:
    """Relative Strength Index using Wilder's smoothing."""
    out: list[Optional[float]] = [None] * len(values)
    if len(values) <= period:
        return out

    deltas = [values[i] - values[i - 1] for i in range(1, len(values))]

    avg_gain = sum(max(d, 0.0) for d in deltas[:period]) / period
    avg_loss = sum(max(-d, 0.0) for d in deltas[:period]) / period

    def _rsi_value(ag: float, al: float) -> float:
        if al == 0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + ag / al)

    out[period] = _rsi_value(avg_gain, avg_loss)
    for i in range(period, len(deltas)):
        d = deltas[i]
        avg_gain = (avg_gain * (period - 1) + max(d, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-d, 0.0)) / period
        out[i + 1] = _rsi_value(avg_gain, avg_loss)
    return out


def decide(
    sma_fast: Optional[float],
    sma_slow: Optional[float],
    rsi_value: Optional[float],
) -> str:
    """Return BUY, SELL or HOLD from the latest indicator values."""
    if sma_fast is None or sma_slow is None or rsi_value is None:
        return "HOLD"
    if sma_fast > sma_slow and rsi_value < 70:
        return "BUY"
    if sma_fast < sma_slow and rsi_value > 30:
        return "SELL"
    return "HOLD"


def analyze(
    candles: list[dict],
    fast: int = 20,
    slow: int = 50,
    rsi_period: int = 14,
) -> dict:
    """Compute indicators for the latest candle and return a result row."""
    needed = max(slow, rsi_period + 1)
    if len(candles) < needed:
        raise DataError(f"need at least {needed} candles, got {len(candles)}")

    closes = [c["close"] for c in candles]
    fast_ma = sma(closes, fast)
    slow_ma = sma(closes, slow)
    rsi_vals = rsi(closes, rsi_period)

    last = candles[-1]
    return {
        "candle_time": last["datetime"],
        "close": last["close"],
        "sma_fast": fast_ma[-1],
        "sma_slow": slow_ma[-1],
        "rsi": rsi_vals[-1],
        "signal": decide(fast_ma[-1], slow_ma[-1], rsi_vals[-1]),
    }


# --------------------------------------------------------------------------- #
# CSV logging with de-duplication
# --------------------------------------------------------------------------- #
def _round(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 6)


def already_logged(
    path: Path, provider: str, symbol: str, interval: str, candle_time: str
) -> bool:
    if not path.exists():
        return False
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if (
                row["provider"] == provider
                and row["symbol"] == symbol
                and row["interval"] == interval
                and row["candle_time"] == candle_time
            ):
                return True
    return False


def append_row(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    with path.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerow(row)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Forex rule-based signal logger.")
    p.add_argument(
        "--provider",
        choices=["yahoo", "twelvedata"],
        default="yahoo",
        help="data source (default: yahoo, no API key needed)",
    )
    p.add_argument("--symbol", default="EUR/USD", help="e.g. EUR/USD, GBP/USD, USD/JPY")
    p.add_argument(
        "--interval",
        default="1h",
        help="1min, 5min, 15min, 30min, 1h, 1day (Yahoo also accepts the same names)",
    )
    p.add_argument(
        "--range",
        dest="yahoo_range",
        default=None,
        help="Yahoo only: history length, e.g. 5d, 1mo, 6mo, 2y (default depends on interval)",
    )
    p.add_argument(
        "--outputsize", type=int, default=200, help="Twelve Data only: number of candles"
    )
    p.add_argument("--fast", type=int, default=20, help="fast SMA period")
    p.add_argument("--slow", type=int, default=50, help="slow SMA period")
    p.add_argument("--rsi-period", type=int, default=14)
    p.add_argument(
        "--include-forming",
        action="store_true",
        help="also use the latest, still-forming candle (default: closed candles only)",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=Path("data/signals.csv"),
        help="CSV file to append results to",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )

    if args.fast >= args.slow:
        log.error("--fast must be smaller than --slow")
        return 2

    api_key = os.environ.get("TWELVEDATA_API_KEY", "").strip()

    try:
        candles = fetch_candles(
            args.provider,
            args.symbol,
            args.interval,
            args.outputsize,
            args.yahoo_range,
            api_key,
        )
        if not args.include_forming and len(candles) > 1:
            # The newest candle is usually still forming, so drop it by default.
            candles = candles[:-1]
        result = analyze(candles, args.fast, args.slow, args.rsi_period)
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    except DataError as exc:
        log.error("%s", exc)
        return 1

    if already_logged(
        args.out, args.provider, args.symbol, args.interval, result["candle_time"]
    ):
        log.info("candle %s already logged, nothing to do", result["candle_time"])
        return 0

    row = {
        "logged_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "provider": args.provider,
        "symbol": args.symbol,
        "interval": args.interval,
        "candle_time": result["candle_time"],
        "close": _round(result["close"]),
        "sma_fast": _round(result["sma_fast"]),
        "sma_slow": _round(result["sma_slow"]),
        "rsi": _round(result["rsi"]),
        "signal": result["signal"],
    }
    append_row(args.out, row)
    log.info(
        "%s %s %s @ %s close=%s signal=%s",
        args.provider,
        args.symbol,
        args.interval,
        result["candle_time"],
        row["close"],
        row["signal"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
