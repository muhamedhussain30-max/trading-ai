"""
Feature engineering for XGBoost model.
Converts raw OHLCV + indicators into a flat feature vector.
No look-ahead bias — only uses data available at each candle's close.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from app.indicators.technical import (
    calc_adx,
    calc_atr,
    calc_bollinger_bands,
    calc_bb_position,
    calc_ema,
    calc_macd,
    calc_momentum,
    calc_rsi,
    calc_sma,
    calc_volatility,
    calc_volume_ma,
    calc_volume_ratio,
)

logger = logging.getLogger(__name__)

# Feature column names — must match training order
FEATURE_COLUMNS = [
    "rsi",
    "ema9_close_ratio",
    "ema21_close_ratio",
    "ema9_ema21_ratio",
    "sma20_close_ratio",
    "sma50_close_ratio",
    "macd_histogram",
    "macd_signal_ratio",
    "bb_position",
    "atr_pct",
    "adx",
    "plus_di",
    "minus_di",
    "volume_ratio",
    "ret_1",
    "ret_5",
    "ret_10",
    "momentum_5",
    "volatility_20",
    "high_low_range_pct",
    "candle_body_pct",
    "upper_shadow_pct",
    "lower_shadow_pct",
]


def build_feature_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """
    Build a full feature DataFrame from OHLCV data.
    Each row represents one candle; features use only prior data (no lookahead).
    """
    if len(df) < 50:
        return pd.DataFrame(columns=FEATURE_COLUMNS)

    close = df["close"]
    high = df["high"]
    low = df["low"]
    open_ = df["open"]
    volume = df["volume"]

    # Moving averages
    ema9 = calc_ema(close, 9)
    ema21 = calc_ema(close, 21)
    sma20 = calc_sma(close, 20)
    sma50 = calc_sma(close, 50) if len(df) >= 50 else pd.Series([np.nan] * len(df))

    # RSI
    rsi = calc_rsi(close)

    # MACD
    macd_line, macd_signal, macd_hist = calc_macd(close)

    # Bollinger
    bb_upper, bb_middle, bb_lower = calc_bollinger_bands(close)
    bb_pos = calc_bb_position(close, bb_upper, bb_lower)

    # ATR / ADX
    atr = calc_atr(df)
    adx_series, plus_di, minus_di = calc_adx(df)

    # Volume
    vol_ratio = calc_volume_ratio(volume)

    # Returns
    ret_1 = close.pct_change(1)
    ret_5 = close.pct_change(5)
    ret_10 = close.pct_change(10)
    momentum_5 = calc_momentum(close, 5)

    # Volatility
    volatility = calc_volatility(close)

    # Candle anatomy
    candle_range = high - low
    candle_body = (close - open_).abs()
    upper_shadow = high - pd.concat([close, open_], axis=1).max(axis=1)
    lower_shadow = pd.concat([close, open_], axis=1).min(axis=1) - low

    features = pd.DataFrame({
        "rsi": rsi,
        "ema9_close_ratio": (ema9 / close.replace(0, np.nan) - 1) * 100,
        "ema21_close_ratio": (ema21 / close.replace(0, np.nan) - 1) * 100,
        "ema9_ema21_ratio": (ema9 / ema21.replace(0, np.nan) - 1) * 100,
        "sma20_close_ratio": (sma20 / close.replace(0, np.nan) - 1) * 100,
        "sma50_close_ratio": (sma50 / close.replace(0, np.nan) - 1) * 100,
        "macd_histogram": macd_hist,
        "macd_signal_ratio": macd_line / macd_signal.replace(0, np.nan),
        "bb_position": bb_pos,
        "atr_pct": (atr / close.replace(0, np.nan)) * 100,
        "adx": adx_series,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "volume_ratio": vol_ratio.fillna(1.0),  # 1.0 = neutral when no volume data
        "ret_1": ret_1 * 100,
        "ret_5": ret_5 * 100,
        "ret_10": ret_10 * 100,
        "momentum_5": momentum_5,
        "volatility_20": volatility * 100,
        "high_low_range_pct": (candle_range / close.replace(0, np.nan)) * 100,
        "candle_body_pct": (candle_body / close.replace(0, np.nan)) * 100,
        "upper_shadow_pct": (upper_shadow / close.replace(0, np.nan)) * 100,
        "lower_shadow_pct": (lower_shadow / close.replace(0, np.nan)) * 100,
    })

    return features[FEATURE_COLUMNS]


def build_target(
    df: pd.DataFrame,
    forward_periods: int = 5,
    threshold_pct: float = 0.5,
    threshold_mode: str = "fixed",
    atr_k: float = 0.5,
) -> pd.Series:
    """
    Build classification target (no lookahead — used only for training, not live prediction).
    0=DOWN, 1=NEUTRAL, 2=UP

    Uses future return > threshold_pct as UP, < -threshold_pct as DOWN.
    NOTE: This function is only called during offline training. It must NEVER be called
    on live data for prediction purposes.
    """
    future_close = df["close"].shift(-forward_periods)
    future_return = (future_close / df["close"] - 1) * 100

    if threshold_mode == "fixed":
        threshold = pd.Series(float(threshold_pct), index=df.index)
    elif threshold_mode == "atr":
        threshold = (calc_atr(df) / df["close"].replace(0, np.nan)) * 100 * float(atr_k)
    else:
        raise ValueError("threshold_mode must be 'fixed' or 'atr'.")

    target = pd.Series(1.0, index=df.index)  # NEUTRAL
    target[future_return > threshold] = 2  # UP
    target[future_return < -threshold] = 0  # DOWN
    target[future_return.isna()] = np.nan  # Future labels are unavailable; never treat them as NEUTRAL.

    return target


def get_latest_features(df: pd.DataFrame) -> Optional[Dict[str, float]]:
    """
    Extract the most recent feature row for live prediction.
    Returns None if insufficient data.
    """
    feature_df = build_feature_dataframe(df)
    if feature_df.empty:
        return None

    last_row = feature_df.iloc[-1]
    if last_row.isna().any():
        # Fill remaining NaN with 0 cautiously
        last_row = last_row.fillna(0.0)

    return last_row.to_dict()
