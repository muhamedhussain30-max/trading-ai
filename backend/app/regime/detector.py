"""
Market regime detection module.
Classifies market conditions to influence signal filtering and scoring.
"""
from __future__ import annotations

import logging
from typing import Optional

import pandas as pd

from app.indicators.technical import (
    calc_adx,
    calc_atr,
    calc_ema,
    calc_rsi,
    calc_sma,
    calc_volatility,
)

logger = logging.getLogger(__name__)

# Regime constants
STRONG_BULLISH = "STRONG_BULLISH"
BULLISH = "BULLISH"
SIDEWAYS = "SIDEWAYS"
BEARISH = "BEARISH"
STRONG_BEARISH = "STRONG_BEARISH"
HIGH_VOLATILITY = "HIGH_VOLATILITY"
LOW_VOLATILITY = "LOW_VOLATILITY"


class MarketRegimeDetector:
    """
    Detects the current market regime using multiple indicators.
    The regime is used to suppress or amplify signals in the signal engine.
    """

    def detect(self, df: pd.DataFrame) -> dict:
        """
        Analyse the provided OHLCV DataFrame and return regime classification.

        Returns:
            {
                regime: str,
                trend_strength: str,   # STRONG | MODERATE | WEAK
                volatility_level: str, # HIGH | NORMAL | LOW
                description: str,
                adx: float | None,
                components: dict,
            }
        """
        if len(df) < 50:
            return self._insufficient()

        close = df["close"]

        ema9 = close.ewm(span=9, adjust=False).mean()
        ema21 = close.ewm(span=21, adjust=False).mean()
        sma50 = calc_sma(close, 50) if len(df) >= 50 else pd.Series([float("nan")] * len(df))
        sma200 = calc_sma(close, 200) if len(df) >= 200 else pd.Series([float("nan")] * len(df))

        rsi_series = calc_rsi(close)
        adx_series, plus_di, minus_di = calc_adx(df)
        atr_series = calc_atr(df)
        volatility = calc_volatility(close)

        # Latest values
        def last(s: pd.Series) -> Optional[float]:
            v = s.dropna()
            return float(v.iloc[-1]) if not v.empty else None

        ltp = last(close)
        e9 = last(ema9)
        e21 = last(ema21)
        s50 = last(sma50)
        s200 = last(sma200)
        rsi = last(rsi_series)
        adx = last(adx_series)
        pdi = last(plus_di)
        mdi = last(minus_di)
        atr = last(atr_series)
        vol = last(volatility)

        components = {
            "ltp": ltp, "ema9": e9, "ema21": e21,
            "sma50": s50, "sma200": s200,
            "rsi": rsi, "adx": adx,
            "plus_di": pdi, "minus_di": mdi,
            "atr": atr, "volatility": vol,
        }

        # --- Volatility classification ---
        vol_level = "NORMAL"
        if vol is not None:
            if vol > 0.35:
                vol_level = "HIGH"
            elif vol < 0.12:
                vol_level = "LOW"

        # High volatility overrides everything
        if vol_level == "HIGH" and adx and adx < 20:
            return {
                "regime": HIGH_VOLATILITY,
                "trend_strength": "WEAK",
                "volatility_level": vol_level,
                "adx": adx,
                "description": "Market is in high-volatility, directionless mode. Avoid aggressive entries.",
                "components": components,
            }

        # --- Trend scoring ---
        bull_score = 0
        bear_score = 0

        if ltp and e9 and e21:
            if ltp > e9 > e21:
                bull_score += 2
            elif ltp < e9 < e21:
                bear_score += 2

        if ltp and s50:
            if ltp > s50:
                bull_score += 1
            else:
                bear_score += 1

        if ltp and s200:
            if ltp > s200:
                bull_score += 1
            else:
                bear_score += 1

        if pdi and mdi:
            if pdi > mdi:
                bull_score += 1
            else:
                bear_score += 1

        if rsi:
            if rsi > 55:
                bull_score += 1
            elif rsi < 45:
                bear_score += 1

        # --- ADX-based strength ---
        trend_strength = "WEAK"
        if adx:
            if adx > 30:
                trend_strength = "STRONG"
            elif adx > 20:
                trend_strength = "MODERATE"

        net = bull_score - bear_score
        total = bull_score + bear_score or 1

        # --- Regime classification ---
        if net >= 4 and trend_strength == "STRONG":
            regime = STRONG_BULLISH
            description = "Strong, confirmed bullish trend across multiple indicators."
        elif net >= 2:
            regime = BULLISH
            description = "Bullish bias; trend is developing or moderately confirmed."
        elif net <= -4 and trend_strength == "STRONG":
            regime = STRONG_BEARISH
            description = "Strong, confirmed bearish trend across multiple indicators."
        elif net <= -2:
            regime = BEARISH
            description = "Bearish bias; trend is developing or moderately confirmed."
        else:
            regime = SIDEWAYS
            description = "Market appears sideways or in consolidation. Wait for clearer direction."

        if vol_level == "LOW":
            regime = LOW_VOLATILITY
            description = "Market is in low-volatility consolidation. Breakout potential may be building."

        return {
            "regime": regime,
            "trend_strength": trend_strength,
            "volatility_level": vol_level,
            "adx": adx,
            "description": description,
            "components": components,
        }

    def _insufficient(self) -> dict:
        return {
            "regime": SIDEWAYS,
            "trend_strength": "WEAK",
            "volatility_level": "NORMAL",
            "adx": None,
            "description": "Insufficient data for regime detection.",
            "components": {},
        }

    def is_favorable_for_long(self, regime: str) -> bool:
        return regime in (STRONG_BULLISH, BULLISH)

    def is_favorable_for_short(self, regime: str) -> bool:
        return regime in (STRONG_BEARISH, BEARISH)

    def regime_score_multiplier(self, regime: str, signal: str) -> float:
        """
        Returns a multiplier (0.5 - 1.2) that adjusts opportunity score
        based on how well the regime matches the signal direction.
        """
        if signal == "BUY":
            return {
                STRONG_BULLISH: 1.15,
                BULLISH: 1.05,
                SIDEWAYS: 0.75,
                LOW_VOLATILITY: 0.80,
                BEARISH: 0.55,
                STRONG_BEARISH: 0.45,
                HIGH_VOLATILITY: 0.65,
            }.get(regime, 1.0)
        elif signal == "SELL":
            return {
                STRONG_BEARISH: 1.15,
                BEARISH: 1.05,
                SIDEWAYS: 0.75,
                LOW_VOLATILITY: 0.80,
                BULLISH: 0.55,
                STRONG_BULLISH: 0.45,
                HIGH_VOLATILITY: 0.65,
            }.get(regime, 1.0)
        return 1.0


# Singleton
regime_detector = MarketRegimeDetector()
