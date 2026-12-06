"""
Market data parsing and validation utilities.
Catches stale, duplicate, or invalid candles before they reach analysis modules.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data quality flags
# ---------------------------------------------------------------------------

class DataQuality:
    OK = "OK"
    STALE = "STALE"
    MISSING = "MISSING"
    INSUFFICIENT = "INSUFFICIENT"
    INVALID = "INVALID"


def candles_to_dataframe(candles: List[Dict[str, Any]]) -> pd.DataFrame:
    """Convert list of candle dicts to a validated Pandas DataFrame."""
    if not candles:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    df = pd.DataFrame(candles)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").reset_index(drop=True)
    df = df.drop_duplicates(subset=["timestamp"])

    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(int)

    # Drop rows with NaN prices
    df = df.dropna(subset=["open", "high", "low", "close"])
    return df.reset_index(drop=True)


def validate_data_quality(
    df: pd.DataFrame,
    min_candles: int = 50,
    stale_minutes: int = 30,
    market_open: bool = True,
) -> Tuple[str, str]:
    """
    Return (quality_code, description).
    quality_code in {OK, STALE, MISSING, INSUFFICIENT, INVALID}
    """
    if df.empty:
        return DataQuality.MISSING, "No market data available."

    if len(df) < min_candles:
        return (
            DataQuality.INSUFFICIENT,
            f"Only {len(df)} candles available; need at least {min_candles}.",
        )

    # Check for NaN in key columns
    if df[["open", "high", "low", "close"]].isna().any().any():
        return DataQuality.INVALID, "Data contains invalid (NaN) price values."

    # Reject impossible OHLCV rows before persistence or training.
    invalid_rows = df[
        (df["low"] <= 0) | (df["open"] <= 0) | (df["close"] <= 0)
        | (df["high"] < df["low"])
        | (df["high"] < df[["open", "close"]].max(axis=1))
        | (df["low"] > df[["open", "close"]].min(axis=1))
        | (df["volume"] < 0)
    ]
    if not invalid_rows.empty:
        return DataQuality.INVALID, f"Data contains {len(invalid_rows)} invalid candle(s)."

    # Staleness check — only meaningful during market hours
    if market_open:
        # timestamp may be a column or the index (DatetimeIndex)
        if "timestamp" in df.columns:
            latest_ts = df["timestamp"].max()
        else:
            latest_ts = df.index.max()
        if pd.isna(latest_ts):
            return DataQuality.STALE, "Latest candle timestamp is missing."
        latest_aware = latest_ts.tz_localize("UTC") if latest_ts.tzinfo is None else latest_ts.astimezone(timezone.utc)
        age = datetime.now(timezone.utc) - latest_aware
        if age > timedelta(minutes=stale_minutes):
            return DataQuality.STALE, f"Latest candle is {int(age.total_seconds() // 60)} minutes old."

    return DataQuality.OK, "Data quality is acceptable."


def parse_quote(raw_quote: Dict[str, Any]) -> Dict[str, Any]:
    """
    Parse a raw Upstox quote response into a clean dict.
    Returns only fields that are actually present in the response.
    """
    result: Dict[str, Any] = {}

    if not raw_quote:
        return result

    # Upstox quote structure can vary; handle gracefully
    for key, raw_key in [
        ("ltp", "last_price"),
        ("open", "ohlc.open"),
        ("high", "ohlc.high"),
        ("low", "ohlc.low"),
        ("prev_close", "ohlc.close"),
        ("volume", "volume"),
        ("change", "net_change"),
    ]:
        # Dot-path accessor
        parts = raw_key.split(".")
        val = raw_quote
        for p in parts:
            if isinstance(val, dict):
                val = val.get(p)
            else:
                val = None
                break
        if val is not None:
            result[key] = val

    # Calculate change_pct if not provided
    if "ltp" in result and "prev_close" in result and result["prev_close"]:
        result["change_pct"] = (
            (result["ltp"] - result["prev_close"]) / result["prev_close"]
        ) * 100

    return result
