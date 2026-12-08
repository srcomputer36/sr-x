#!/usr/bin/env python3
"""Fetch forex candles from Twelve Data, compute indicators and log a signal.

No AI/LLM API is used. Only the Python standard library is required.

Usage:
    export TWELVEDATA_API_KEY=your_key_here
    python3 fx_signal.py --symbol EUR/USD --interval 1h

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

API_URL = "https://api.twelvedata.com/time_series"
FIELDS = [
    "logged_at_utc",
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
    """Raised when the API returns an error or the data is unusable."""


# --------------------------------------------------------------------------- #
# Data fetching
# --------------------------------------------------------------------------- #
def fetch_payload(
    symbol: str,
    interval: str,
    outputsize: int,
    api_key: str,
    timeout: int = 20,
    retries: int = 3,
) -> dict:
    """Call the Twelve Data time_series endpoint and return the parsed JSON.

    The API key is never logged.
    """
    query = urllib.parse.urlencode(
        {
            "symbol": symbol,
            "interval": interval,
            "outputsize": outputsize,
            "format": "JSON",
            "apikey": api_key,
        }
    )
    url = f"{API_URL}?{query}"

    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = exc
            log.warning("request attempt %d/%d failed: %s", attempt, retries, exc)
            if attempt < retries:
                time.sleep(2**attempt)
    else:
        raise DataError(f"request failed after {retries} attempts: {last_err}")

    if payload.get("status") == "error":
        # Do not retry on API-level errors (bad key, bad symbol, rate limit, ...).
        raise DataError(f"API error {payload.get('code')}: {payload.get('message')}")
    return payload


def parse_candles(payload: dict) -> list[dict]:
    """Convert the API payload into a list of candles sorted oldest to newest."""
    values = payload.get("values")
    if not values:
        raise DataError("response has no 'values'")

    candles = []
    for v in values:
        try:
            candles.append(
                {
                    "datetime": v["datetime"],
                    "open": float(v["open"]),
                    "high": float(v["high"]),
                    "low": float(v["low"]),
                    "close": float(v["close"]),
                }
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise DataError(f"malformed candle {v!r}: {exc}") from exc

    # Datetimes are "YYYY-MM-DD HH:MM:SS", so string sorting is chronological.
    candles.sort(key=lambda c: c["datetime"])
    return candles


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


def already_logged(path: Path, symbol: str, interval: str, candle_time: str) -> bool:
    if not path.exists():
        return False
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if (
                row["symbol"] == symbol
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
    p.add_argument("--symbol", default="EUR/USD", help="e.g. EUR/USD, GBP/USD, USD/BDT")
    p.add_argument(
        "--interval",
        default="1h",
        help="Twelve Data interval, e.g. 1min, 5min, 15min, 1h, 4h, 1day",
    )
    p.add_argument("--outputsize", type=int, default=200, help="number of candles to fetch")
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

    api_key = os.environ.get("TWELVEDATA_API_KEY", "").strip()
    if not api_key:
        log.error("TWELVEDATA_API_KEY is not set")
        return 2
    if args.fast >= args.slow:
        log.error("--fast must be smaller than --slow")
        return 2

    try:
        payload = fetch_payload(args.symbol, args.interval, args.outputsize, api_key)
        candles = parse_candles(payload)
        if not args.include_forming and len(candles) > 1:
            # The newest candle is usually still forming, so drop it by default.
            candles = candles[:-1]
        result = analyze(candles, args.fast, args.slow, args.rsi_period)
    except DataError as exc:
        log.error("%s", exc)
        return 1

    if already_logged(args.out, args.symbol, args.interval, result["candle_time"]):
        log.info("candle %s already logged, nothing to do", result["candle_time"])
        return 0

    row = {
        "logged_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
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
        "%s %s @ %s close=%s signal=%s",
        args.symbol,
        args.interval,
        result["candle_time"],
        row["close"],
        row["signal"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
