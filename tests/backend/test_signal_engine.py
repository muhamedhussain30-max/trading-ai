"""
Tests for the signal engine, regime detector, and opportunity ranker.
"""
import numpy as np
import pandas as pd
import pytest

from app.market_data.parser import validate_data_quality, DataQuality
from app.regime.detector import regime_detector
from app.signals.signal_engine import BUY, NO_TRADE, SELL, signal_engine


def make_bullish_df() -> pd.DataFrame:
    """DataFrame with clear uptrend — includes timestamp column."""
    n = 200
    dates = pd.date_range("2023-01-01", periods=n, freq="D")
    closes = np.linspace(1000, 1500, n) + np.random.default_rng(1).normal(0, 5, n)
    df = pd.DataFrame({
        "timestamp": dates,
        "open": closes - 2, "high": closes + 8, "low": closes - 8,
        "close": closes, "volume": np.full(n, 500_000),
    })
    return df


def make_sideways_df() -> pd.DataFrame:
    """DataFrame with flat/sideways price action."""
    n = 200
    rng = np.random.default_rng(2)
    closes = 1000 + rng.normal(0, 5, n)
    dates = pd.date_range("2023-01-01", periods=n, freq="D")
    df = pd.DataFrame({
        "timestamp": dates,
        "open": closes - 2, "high": closes + 5, "low": closes - 5,
        "close": closes, "volume": np.full(n, 500_000),
    })
    return df


class TestSignalEngine:
    def test_signal_returns_required_keys(self):
        df = make_bullish_df()
        result = signal_engine.generate_signal("TEST", df, "STOCK", "1d")
        for key in ("signal", "confidence", "opportunity_score", "regime", "trend", "reasons", "risks"):
            assert key in result

    def test_signal_value_is_valid(self):
        df = make_bullish_df()
        result = signal_engine.generate_signal("TEST", df)
        assert result["signal"] in ("BUY", "SELL", "HOLD", "NO_TRADE")

    def test_confidence_in_bounds(self):
        df = make_bullish_df()
        result = signal_engine.generate_signal("TEST", df)
        assert 0 <= result["confidence"] <= 100

    def test_opportunity_score_in_bounds(self):
        df = make_bullish_df()
        result = signal_engine.generate_signal("TEST", df)
        assert 0 <= result["opportunity_score"] <= 100

    def test_no_trade_on_empty_df(self):
        df = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        result = signal_engine.generate_signal("TEST", df)
        assert result["signal"] == NO_TRADE

    def test_no_trade_on_tiny_df(self):
        df = make_bullish_df().iloc[:10]
        result = signal_engine.generate_signal("TEST", df)
        assert result["signal"] == NO_TRADE

    def test_signal_includes_validation_and_provenance(self):
        result = signal_engine.generate_signal("TEST", make_bullish_df())
        assert all(key in result for key in (
            "model_id", "model_version", "training_date_range", "oos_metrics",
            "calibration_summary", "validation_status", "data_as_of", "freshness_status",
            "regime", "timeframe_votes", "risk_levels", "sample_size",
        ))
        assert result["signal"] == NO_TRADE
        assert result["validation_status"] == "UNVALIDATED - research only"

    def test_stale_data_forces_no_trade(self):
        result = signal_engine.generate_signal("TEST", make_bullish_df())
        assert result["freshness_status"] == "STALE"
        assert result["signal"] == NO_TRADE
        assert any("freshness" in reason for reason in result["failed_conditions"])


class TestRegimeDetector:
    def test_regime_on_bullish_data(self):
        df = make_bullish_df()
        info = regime_detector.detect(df)
        # Bullish uptrend should not produce a bearish regime
        assert info["regime"] not in ("STRONG_BEARISH", "BEARISH")

    def test_regime_returns_required_fields(self):
        df = make_bullish_df()
        info = regime_detector.detect(df)
        for key in ("regime", "trend_strength", "volatility_level", "description"):
            assert key in info

    def test_regime_insufficient_data(self):
        df = make_bullish_df().iloc[:10]
        info = regime_detector.detect(df)
        assert "regime" in info


class TestDataQuality:
    def test_ok_on_valid_data(self):
        df = make_bullish_df()
        quality, _ = validate_data_quality(df, min_candles=50, market_open=False)
        assert quality == DataQuality.OK

    def test_insufficient_on_small_df(self):
        df = make_bullish_df().iloc[:20]
        quality, msg = validate_data_quality(df, min_candles=50, market_open=False)
        assert quality == DataQuality.INSUFFICIENT

    def test_missing_on_empty_df(self):
        df = pd.DataFrame()
        quality, _ = validate_data_quality(df, market_open=False)
        assert quality == DataQuality.MISSING
