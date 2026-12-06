"""
Unit tests for technical indicator calculations.
"""
import numpy as np
import pandas as pd
import pytest

from app.indicators.technical import (
    calc_adx,
    calc_atr,
    calc_bollinger_bands,
    calc_ema,
    calc_macd,
    calc_rsi,
    calc_sma,
    calculate_all_indicators,
    derive_trend,
    find_support_resistance,
)


def make_df(n=200, seed=42) -> pd.DataFrame:
    rng = np.random.RandomState(seed)
    closes = 1000 + np.cumsum(rng.randn(n) * 10)
    df = pd.DataFrame({
        "open": closes - rng.uniform(0, 5, n),
        "high": closes + rng.uniform(0, 10, n),
        "low": closes - rng.uniform(0, 10, n),
        "close": closes,
        "volume": rng.randint(100_000, 1_000_000, n).astype(int),
    })
    df.index = pd.date_range("2023-01-01", periods=n, freq="D")
    return df


def test_ema_length():
    df = make_df()
    ema = calc_ema(df["close"], 9)
    assert len(ema) == len(df)


def test_sma_nan_at_start():
    df = make_df()
    sma = calc_sma(df["close"], 50)
    assert sma.iloc[:49].isna().all()
    assert not sma.iloc[49:].isna().any()


def test_rsi_bounds():
    df = make_df()
    rsi = calc_rsi(df["close"])
    valid = rsi.dropna()
    assert (valid >= 0).all()
    assert (valid <= 100).all()


def test_macd_returns_three_series():
    df = make_df()
    macd, signal, hist = calc_macd(df["close"])
    assert len(macd) == len(df)
    assert len(signal) == len(df)
    assert len(hist) == len(df)


def test_bollinger_bands_upper_gt_lower():
    df = make_df()
    upper, middle, lower = calc_bollinger_bands(df["close"])
    valid = ~(upper.isna() | lower.isna())
    assert (upper[valid] >= lower[valid]).all()
    assert (upper[valid] >= middle[valid]).all()
    assert (middle[valid] >= lower[valid]).all()


def test_atr_positive():
    df = make_df()
    atr = calc_atr(df)
    valid = atr.dropna()
    assert (valid > 0).all()


def test_adx_returns_three():
    df = make_df()
    adx, pdi, mdi = calc_adx(df)
    assert len(adx) == len(df)


def test_calculate_all_indicators_keys():
    df = make_df()
    ind = calculate_all_indicators(df)
    for key in ("rsi", "ema9", "ema21", "macd", "adx", "atr", "volume_ratio"):
        assert key in ind, f"Missing indicator: {key}"


def test_derive_trend_returns_valid_string():
    df = make_df()
    ind = calculate_all_indicators(df)
    trend = derive_trend(ind)
    assert trend in ("STRONG_BULLISH", "BULLISH", "NEUTRAL", "BEARISH", "STRONG_BEARISH")


def test_support_resistance_ordering():
    df = make_df()
    sr = find_support_resistance(df)
    close = float(df["close"].iloc[-1])
    if sr["support"] is not None:
        assert sr["support"] < close
    if sr["resistance"] is not None:
        assert sr["resistance"] > close
