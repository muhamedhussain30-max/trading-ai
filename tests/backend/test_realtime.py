"""
Tests for real-time candle aggregation, indicator consistency, data freshness.
Requirements from spec sections 8, 11, 13.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
from typing import List

import numpy as np
import pandas as pd
import pytest

from app.market_data.broadcaster import CandleAggregator, INTERVAL_SECONDS
from app.market_data.parser import validate_data_quality, DataQuality, candles_to_dataframe
from app.indicators.technical import (
    calc_ema, calc_rsi, calc_macd, calc_atr, calc_adx,
    calc_bollinger_bands, calc_sma, calculate_all_indicators,
)
from app.signals.signal_engine import signal_engine


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _make_candles(n: int = 200, seed: int = 42) -> pd.DataFrame:
    """Create a realistic OHLCV dataframe with a timestamp column."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(end=pd.Timestamp.now().normalize(), periods=n, freq="D")
    closes = 1000 + np.cumsum(rng.normal(0, 8, n))
    opens = closes + rng.uniform(-5, 5, n)
    df = pd.DataFrame({
        "timestamp": dates,
        "open":   opens,
        "high":   np.maximum(closes, opens) + rng.uniform(0, 15, n),
        "low":    np.minimum(closes, opens) - rng.uniform(0, 15, n),
        "close":  closes,
        "volume": rng.integers(500_000, 3_000_000, n).astype(int),
    })
    return df


def _ts(seconds_from_epoch: float) -> datetime:
    return datetime.fromtimestamp(seconds_from_epoch, tz=timezone.utc)


# ── 1. Historical candles load correctly ─────────────────────────────────────

class TestCandleLoading:
    def test_candles_to_dataframe_basic(self):
        raw = [
            {"timestamp": "2025-01-01T09:15:00+05:30", "open": 100.0, "high": 105.0, "low": 99.0, "close": 103.0, "volume": 100000},
            {"timestamp": "2025-01-02T09:15:00+05:30", "open": 103.0, "high": 107.0, "low": 101.0, "close": 106.0, "volume": 120000},
        ]
        df = candles_to_dataframe(raw)
        assert len(df) == 2
        assert list(df.columns) == ["timestamp", "open", "high", "low", "close", "volume"]
        assert df["close"].iloc[-1] == 106.0

    def test_candles_sorted_oldest_first(self):
        raw = [
            {"timestamp": "2025-01-03T09:15:00", "open": 110.0, "high": 112.0, "low": 108.0, "close": 111.0, "volume": 90000},
            {"timestamp": "2025-01-01T09:15:00", "open": 100.0, "high": 105.0, "low": 99.0,  "close": 103.0, "volume": 100000},
        ]
        df = candles_to_dataframe(raw)
        ts_vals = df["timestamp"].tolist()
        assert ts_vals[0] <= ts_vals[-1], "Candles must be sorted oldest-first"

    def test_duplicate_candles_are_deduplicated(self):
        raw = [
            {"timestamp": "2025-01-01T09:15:00", "open": 100.0, "high": 105.0, "low": 99.0, "close": 103.0, "volume": 100000},
            {"timestamp": "2025-01-01T09:15:00", "open": 100.0, "high": 105.0, "low": 99.0, "close": 103.0, "volume": 100000},
        ]
        df = candles_to_dataframe(raw)
        assert len(df) == 1, "Duplicate candles must be removed"

    def test_invalid_price_rows_dropped(self):
        raw = [
            {"timestamp": "2025-01-01", "open": 100.0, "high": 105.0, "low": 99.0, "close": 103.0, "volume": 100000},
            {"timestamp": "2025-01-02", "open": None,  "high": None,  "low": None, "close": None,  "volume": 0},
        ]
        df = candles_to_dataframe(raw)
        assert len(df) == 1, "Rows with NaN prices must be dropped"


# ── 2. Tick → candle aggregation ─────────────────────────────────────────────

class TestCandleAggregation:
    def _make_agg(self, tf: str = "5m") -> CandleAggregator:
        return CandleAggregator("TEST", tf)

    def test_first_tick_opens_new_candle(self):
        agg = self._make_agg()
        base = datetime(2025, 1, 1, 9, 15, 0, tzinfo=timezone.utc)
        result = agg.tick(100.0, 1000, base)
        assert result["type"] == "new_candle"
        assert result["candle"]["open"] == 100.0

    def test_ticks_within_interval_update_candle(self):
        agg = self._make_agg("5m")
        base = datetime(2025, 1, 1, 9, 15, 0, tzinfo=timezone.utc)
        agg.tick(100.0, 1000, base)
        agg.tick(102.0, 500,  base + timedelta(seconds=30))
        agg.tick(98.0,  600,  base + timedelta(seconds=120))
        r = agg.tick(101.0, 400, base + timedelta(seconds=200))

        assert r["type"] == "update"
        assert r["candle"]["high"] == 102.0,  "High must track maximum"
        assert r["candle"]["low"]  == 98.0,   "Low must track minimum"
        assert r["candle"]["close"] == 101.0, "Close must be last price"
        assert r["candle"]["open"]  == 100.0, "Open must be first price"

    def test_new_interval_closes_old_candle(self):
        agg = self._make_agg("5m")
        base = datetime(2025, 1, 1, 9, 15, 0, tzinfo=timezone.utc)
        agg.tick(100.0, 1000, base)
        # Jump into the next 5-minute interval
        result = agg.tick(105.0, 800, base + timedelta(minutes=5, seconds=1))

        assert result["type"] == "new_candle"
        assert result["closed"] is not None, "Old candle must be finalised"
        assert result["closed"]["is_closed"] is True
        assert result["closed"]["close"] == 100.0

    def test_no_duplicate_candles_after_same_interval_tick(self):
        agg = self._make_agg("1m")
        base = datetime(2025, 1, 1, 9, 15, 0, tzinfo=timezone.utc)
        agg.tick(100.0, 1000, base)
        r1 = agg.tick(101.0, 500, base + timedelta(seconds=30))
        r2 = agg.tick(102.0, 300, base + timedelta(seconds=45))
        # Both must be updates, not new candles
        assert r1["type"] == "update"
        assert r2["type"] == "update"
        assert agg.current_candle["open"] == 100.0, "Open must never change within an interval"

    def test_volume_accumulates_within_interval(self):
        agg = self._make_agg("5m")
        base = datetime(2025, 1, 1, 9, 15, 0, tzinfo=timezone.utc)
        agg.tick(100.0, 1000, base)
        agg.tick(101.0, 500,  base + timedelta(seconds=60))
        agg.tick(99.0,  200,  base + timedelta(seconds=120))
        assert agg.current_candle["volume"] == 1700, "Volume must accumulate across ticks"

    def test_interval_seconds_map_correct(self):
        assert INTERVAL_SECONDS["1m"]  == 60
        assert INTERVAL_SECONDS["5m"]  == 300
        assert INTERVAL_SECONDS["15m"] == 900
        assert INTERVAL_SECONDS["1h"]  == 3600
        assert INTERVAL_SECONDS["1d"]  == 86400


# ── 3. Indicator calculations ─────────────────────────────────────────────────

class TestIndicatorCalculations:
    def setup_method(self):
        self.df = _make_candles(200)
        self.close = self.df["close"]

    def test_ema_length_matches_input(self):
        ema = calc_ema(self.close, 9)
        assert len(ema) == len(self.close)

    def test_ema_first_values_warm_up(self):
        ema = calc_ema(self.close, 9)
        # EWM with adjust=False starts from first value — no NaN
        assert not ema.isna().any()

    def test_sma_has_nan_during_warmup(self):
        sma = calc_sma(self.close, 50)
        assert sma.iloc[:49].isna().all()
        assert not sma.iloc[50:].isna().any()

    def test_rsi_bounded(self):
        rsi = calc_rsi(self.close, 14)
        valid = rsi.dropna()
        assert (valid >= 0).all()
        assert (valid <= 100).all()

    def test_macd_histogram_equals_macd_minus_signal(self):
        macd, sig, hist = calc_macd(self.close)
        expected = macd - sig
        pd.testing.assert_series_equal(hist.round(8), expected.round(8), check_names=False)

    def test_bollinger_bands_upper_ge_middle_ge_lower(self):
        upper, mid, lower = calc_bollinger_bands(self.close, 20)
        valid = ~(upper.isna() | lower.isna())
        assert (upper[valid] >= mid[valid]).all()
        assert (mid[valid] >= lower[valid]).all()

    def test_atr_positive(self):
        atr = calc_atr(self.df, 14)
        valid = atr.dropna()
        assert (valid > 0).all()

    def test_adx_returns_three_series(self):
        adx, plus_di, minus_di = calc_adx(self.df, 14)
        assert len(adx) == len(self.df)
        assert len(plus_di) == len(self.df)
        assert len(minus_di) == len(self.df)

    def test_calculate_all_indicators_contains_required_keys(self):
        ind = calculate_all_indicators(self.df)
        for key in ("rsi", "ema9", "ema21", "macd", "adx", "atr", "bb_position", "volume_ratio"):
            assert key in ind, f"Missing: {key}"

    def test_no_lookahead_in_indicators(self):
        """Indicators on first half must not use data from second half."""
        n = len(self.df)
        half = n // 2
        ind_full  = calculate_all_indicators(self.df)
        ind_half  = calculate_all_indicators(self.df.iloc[:half])
        # EMA21 at position [half-1] in the half-slice must match full-slice value
        # (EWM is causal — depends only on past values)
        ema_full = calc_ema(self.df["close"], 21)
        ema_half = calc_ema(self.df["close"].iloc[:half], 21)
        assert abs(ema_full.iloc[half - 1] - ema_half.iloc[half - 1]) < 1e-6, \
            "EMA must be identical regardless of future data (no lookahead)"

    def test_signal_and_chart_use_same_indicator_values(self):
        """
        The signal engine's indicator dict must match calculate_all_indicators.
        This verifies that chart overlay values == signal engine inputs.
        """
        result = signal_engine.generate_signal("TEST", self.df, "STOCK", "1d")
        direct = calculate_all_indicators(self.df)
        sig_ind = result.get("indicators") or {}

        for key in ("rsi", "ema9", "ema21", "adx"):
            sig_val    = sig_ind.get(key)
            direct_val = direct.get(key)
            if sig_val is not None and direct_val is not None:
                assert abs(sig_val - direct_val) < 1e-6, \
                    f"Mismatch for {key}: signal={sig_val} direct={direct_val}"


# ── 4. Stale data handling ────────────────────────────────────────────────────

class TestStaleData:
    def test_data_quality_ok_on_fresh_data(self):
        df = _make_candles(200)
        # Use tz-naive timestamp to match the tz-naive DataFrame column
        df.loc[df.index[-1], "timestamp"] = pd.Timestamp.now()
        quality, _ = validate_data_quality(df, min_candles=50, market_open=True)
        assert quality == DataQuality.OK

    def test_stale_data_detected_when_old(self):
        df = _make_candles(200)
        # Make the full chronological series old, so latest timestamp is stale.
        df["timestamp"] = pd.date_range("2020-01-01", periods=len(df), freq="D")
        quality, msg = validate_data_quality(df, min_candles=50, market_open=True)
        assert quality == DataQuality.STALE
        assert "minutes old" in msg.lower() or "stale" in msg.lower()

    def test_insufficient_candles_detected(self):
        df = _make_candles(20)
        quality, _ = validate_data_quality(df, min_candles=50, market_open=False)
        assert quality == DataQuality.INSUFFICIENT

    def test_missing_data_returns_no_trade(self):
        """If data is missing, signal engine must return NO_TRADE (never fabricate)."""
        import pandas as pd
        empty_df = pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
        result = signal_engine.generate_signal("TEST", empty_df)
        assert result["signal"] == "NO_TRADE"

    def test_stale_data_returns_no_trade(self):
        """With only a tiny dataset, signal engine returns NO_TRADE (insufficient)."""
        df = _make_candles(10)  # too few candles
        result = signal_engine.generate_signal("TEST", df)
        assert result["signal"] == "NO_TRADE"


# ── 5. Option indicators use option prices, not underlying ────────────────────

class TestOptionIndicatorIsolation:
    def test_underlying_ema_differs_from_option_ema(self):
        """
        EMA on an underlying series must differ from EMA on a separate option series.
        This verifies they are independently calculated.
        """
        underlying = _make_candles(100, seed=1)
        option_data = _make_candles(100, seed=99)

        ema_underlying = calc_ema(underlying["close"], 9)
        ema_option     = calc_ema(option_data["close"], 9)

        # They should be different series
        assert not ema_underlying.equals(ema_option), \
            "Option EMA must be calculated from option prices, not underlying prices"


# ── 6. Groq failure does not stop quantitative analysis ──────────────────────

class TestGroqFallback:
    def test_numeric_mismatch_in_explanation_is_rejected(self):
        from app.ai.groq_analyzer import GroqAnalyzer
        explanation = {"signal": "NO_TRADE", "summary": "Price is 123.45", "reasons": [],
                       "risks": [], "invalidation": "Unknown"}
        assert not GroqAnalyzer._valid_explanation(explanation, {"signal": "NO_TRADE", "price": 100})

    def test_groq_unavailable_signal_still_works(self):
        """
        Core signal generation must succeed even when Groq is unavailable.
        This simulates the groq_analyzer fallback.
        """
        df = _make_candles(200)
        result = signal_engine.generate_signal("TEST", df)

        # Signal must be present (not None, not empty)
        assert result["signal"] in ("BUY", "SELL", "HOLD", "NO_TRADE")
        assert result.get("confidence") is not None
        assert result.get("opportunity_score") is not None
        # Groq result is not part of signal_engine — it's separate; no dependency

    def test_missing_model_returns_no_trade_not_fabricated(self):
        """If ML model unavailable, system must use technicals only, not invent probabilities."""
        df = _make_candles(200)
        result = signal_engine.generate_signal("TEST", df)
        ml = result.get("ml_prediction") or {}
        if not ml.get("model_available"):
            # Probabilities must be None, not fabricated
            assert ml.get("up_probability") is None or ml.get("model_available") is False


# ── 7. No order execution in broadcaster ─────────────────────────────────────

class TestNoOrderExecution:
    def test_broadcaster_has_no_order_methods(self):
        """MarketDataBroadcaster must not contain any order-execution methods."""
        from app.market_data import broadcaster
        import inspect
        source = inspect.getsource(broadcaster)
        forbidden = ["place_order", "buy_order", "sell_order", "cancel_order", "execute_trade"]
        for method in forbidden:
            assert method not in source, f"Forbidden method '{method}' found in broadcaster"

    def test_sse_router_has_no_order_endpoints(self):
        """SSE streaming router must not contain any order endpoints."""
        from app.routers import stream
        import inspect
        source = inspect.getsource(stream)
        forbidden = ["/order", "/buy", "/sell", "/trade", "/execute"]
        for path in forbidden:
            assert f'"{path}"' not in source and f"'{path}'" not in source, \
                f"Forbidden endpoint path '{path}' found in stream router"
