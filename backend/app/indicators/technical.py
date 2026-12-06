"""
Technical indicator calculations — all done in Python/Pandas/NumPy.
Groq is NEVER asked to calculate any value in this module.
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_last(series: pd.Series) -> Optional[float]:
    """Return the last non-NaN, non-None value of a series, or None."""
    try:
        valid = series.dropna()
        if valid.empty:
            return None
        val = valid.iloc[-1]
        return float(val) if val is not None else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Core Indicators
# ---------------------------------------------------------------------------

def calc_ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def calc_sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(window=period).mean()


def calc_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def calc_macd(
    series: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Returns (macd_line, signal_line, histogram)."""
    ema_fast = calc_ema(series, fast)
    ema_slow = calc_ema(series, slow)
    macd_line = ema_fast - ema_slow
    signal_line = calc_ema(macd_line, signal)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def calc_bollinger_bands(
    series: pd.Series,
    period: int = 20,
    std_dev: float = 2.0,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Returns (upper, middle, lower)."""
    middle = calc_sma(series, period)
    std = series.rolling(period).std()
    upper = middle + (std * std_dev)
    lower = middle - (std * std_dev)
    return upper, middle, lower


def calc_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high = df["high"]
    low = df["low"]
    prev_close = df["close"].shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(span=period, adjust=False).mean()


def calc_adx(df: pd.DataFrame, period: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Returns (ADX, +DI, -DI)."""
    high = df["high"]
    low = df["low"]
    close = df["close"]

    plus_dm = high.diff()
    minus_dm = -low.diff()

    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    atr = calc_atr(df, period)
    plus_di = 100 * (plus_dm.ewm(span=period, adjust=False).mean() / atr)
    minus_di = 100 * (minus_dm.ewm(span=period, adjust=False).mean() / atr)

    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
    adx = dx.ewm(span=period, adjust=False).mean()
    return adx, plus_di, minus_di


def calc_vwap(df: pd.DataFrame) -> pd.Series:
    """VWAP calculated cumulatively over the provided data."""
    typical_price = (df["high"] + df["low"] + df["close"]) / 3
    cum_vol = df["volume"].cumsum()
    cum_tpv = (typical_price * df["volume"]).cumsum()
    return cum_tpv / cum_vol.replace(0, np.nan)


def calc_momentum(series: pd.Series, period: int = 10) -> pd.Series:
    return series - series.shift(period)


def calc_volatility(series: pd.Series, period: int = 20) -> pd.Series:
    """Annualised historical volatility."""
    returns = series.pct_change()
    return returns.rolling(period).std() * (252 ** 0.5)


def calc_volume_ma(volume: pd.Series, period: int = 20) -> pd.Series:
    return volume.rolling(period).mean()


def calc_volume_ratio(volume: pd.Series, period: int = 20) -> pd.Series:
    vma = calc_volume_ma(volume, period)
    return volume / vma.replace(0, np.nan)


def calc_bb_position(close: pd.Series, upper: pd.Series, lower: pd.Series) -> pd.Series:
    """Position within Bollinger Bands: 0=lower, 1=upper."""
    band_width = upper - lower
    return (close - lower) / band_width.replace(0, np.nan)


# ---------------------------------------------------------------------------
# Support & Resistance
# ---------------------------------------------------------------------------

def find_swing_levels(df: pd.DataFrame, lookback: int = 20) -> dict:
    """Find recent swing highs and lows."""
    if len(df) < lookback * 2:
        return {"swing_high": None, "swing_low": None}

    recent = df.tail(lookback * 2)
    return {
        "swing_high": float(recent["high"].max()),
        "swing_low": float(recent["low"].min()),
    }


def find_support_resistance(df: pd.DataFrame, window: int = 10) -> dict:
    """
    Simple support/resistance using rolling pivot points.
    Returns nearest support below and resistance above current price.
    """
    if len(df) < window * 2:
        return {"support": None, "resistance": None}

    close = df["close"].iloc[-1]
    highs = df["high"].rolling(window).max().dropna()
    lows = df["low"].rolling(window).min().dropna()

    resistance_candidates = highs[highs > close].sort_values()
    support_candidates = lows[lows < close].sort_values(ascending=False)

    return {
        "resistance": float(resistance_candidates.iloc[0]) if not resistance_candidates.empty else None,
        "support": float(support_candidates.iloc[0]) if not support_candidates.empty else None,
    }


# ---------------------------------------------------------------------------
# All-in-one indicator calculator
# ---------------------------------------------------------------------------

def calculate_all_indicators(df: pd.DataFrame) -> dict:
    """
    Calculate all indicators on a OHLCV DataFrame.
    Returns a flat dict of latest values (or None if insufficient data).
    """
    if len(df) < 30:
        return {}

    close = df["close"]
    high = df["high"]
    low = df["low"]
    volume = df["volume"]

    # EMAs / SMAs
    ema9 = calc_ema(close, 9)
    ema21 = calc_ema(close, 21)
    sma20 = calc_sma(close, 20)
    sma50 = calc_sma(close, 50) if len(df) >= 50 else pd.Series([np.nan] * len(df))
    sma200 = calc_sma(close, 200) if len(df) >= 200 else pd.Series([np.nan] * len(df))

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

    # VWAP
    vwap = calc_vwap(df)

    # Volume — guard against zero-volume instruments (e.g. index candles)
    vol_ma = calc_volume_ma(volume)
    vol_ratio = calc_volume_ratio(volume)
    # If all volume is zero (common for index instruments), set vol_ratio to None
    if volume.sum() == 0:
        vol_ma = pd.Series([None] * len(df))
        vol_ratio = pd.Series([None] * len(df))

    # Momentum / Volatility
    momentum = calc_momentum(close)
    volatility = calc_volatility(close)

    # Support/Resistance
    sr = find_support_resistance(df)
    swings = find_swing_levels(df)

    # Returns (1-period and 5-period)
    ret_1 = close.pct_change(1)
    ret_5 = close.pct_change(5)

    ltp = _safe_last(close)

    return {
        "ltp": ltp,
        "rsi": _safe_last(rsi),
        "ema9": _safe_last(ema9),
        "ema21": _safe_last(ema21),
        "sma20": _safe_last(sma20),
        "sma50": _safe_last(sma50),
        "sma200": _safe_last(sma200),
        "macd": _safe_last(macd_line),
        "macd_signal": _safe_last(macd_signal),
        "macd_histogram": _safe_last(macd_hist),
        "bb_upper": _safe_last(bb_upper),
        "bb_middle": _safe_last(bb_middle),
        "bb_lower": _safe_last(bb_lower),
        "bb_position": _safe_last(bb_pos),
        "atr": _safe_last(atr),
        "adx": _safe_last(adx_series),
        "plus_di": _safe_last(plus_di),
        "minus_di": _safe_last(minus_di),
        "vwap": _safe_last(vwap),
        "volume_ma": _safe_last(vol_ma),
        "volume_ratio": _safe_last(vol_ratio),
        "momentum": _safe_last(momentum),
        "volatility": _safe_last(volatility),
        "support": sr["support"],
        "resistance": sr["resistance"],
        "swing_high": swings["swing_high"],
        "swing_low": swings["swing_low"],
        "ret_1": _safe_last(ret_1),
        "ret_5": _safe_last(ret_5),
        "price_vs_ema9": (ltp / _safe_last(ema9) - 1) * 100 if ltp and _safe_last(ema9) else None,
        "price_vs_ema21": (ltp / _safe_last(ema21) - 1) * 100 if ltp and _safe_last(ema21) else None,
        "price_vs_sma50": (ltp / _safe_last(sma50) - 1) * 100 if ltp and _safe_last(sma50) else None,
        "price_vs_sma200": (ltp / _safe_last(sma200) - 1) * 100 if ltp and _safe_last(sma200) else None,
    }


def derive_trend(indicators: dict) -> str:
    """
    Derive a simple trend label from indicator values.
    Returns: STRONG_BULLISH | BULLISH | NEUTRAL | BEARISH | STRONG_BEARISH
    """
    score = 0
    checks = 0

    ema9 = indicators.get("ema9")
    ema21 = indicators.get("ema21")
    sma50 = indicators.get("sma50")
    ltp = indicators.get("ltp")
    macd = indicators.get("macd")
    macd_signal = indicators.get("macd_signal")
    rsi = indicators.get("rsi")
    adx = indicators.get("adx")
    plus_di = indicators.get("plus_di")
    minus_di = indicators.get("minus_di")

    if ema9 and ema21:
        score += 1 if ema9 > ema21 else -1
        checks += 1

    if ltp and ema9:
        score += 1 if ltp > ema9 else -1
        checks += 1

    if ltp and sma50:
        score += 1 if ltp > sma50 else -1
        checks += 1

    if macd is not None and macd_signal is not None:
        score += 1 if macd > macd_signal else -1
        checks += 1

    if rsi:
        if rsi > 55:
            score += 1
        elif rsi < 45:
            score -= 1
        checks += 1

    if plus_di and minus_di:
        score += 1 if plus_di > minus_di else -1
        checks += 1

    if checks == 0:
        return "NEUTRAL"

    ratio = score / checks
    if ratio >= 0.67:
        return "STRONG_BULLISH" if (adx or 0) > 25 else "BULLISH"
    elif ratio >= 0.33:
        return "BULLISH"
    elif ratio <= -0.67:
        return "STRONG_BEARISH" if (adx or 0) > 25 else "BEARISH"
    elif ratio <= -0.33:
        return "BEARISH"
    else:
        return "NEUTRAL"
