"""
Risk level calculator.
Computes entry, stop-loss and target levels from ATR and structure.
Groq never sets these values.
"""
from __future__ import annotations

import logging
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

DEFAULT_ATR_MULTIPLIER_SL = 1.5
DEFAULT_RR_TARGET1 = 1.5
DEFAULT_RR_TARGET2 = 2.5


def calculate_risk_levels(
    df: pd.DataFrame,
    signal: str,
    indicators: dict,
    atr_multiplier_sl: float = DEFAULT_ATR_MULTIPLIER_SL,
    rr_target1: float = DEFAULT_RR_TARGET1,
    rr_target2: float = DEFAULT_RR_TARGET2,
    is_option: bool = False,
) -> dict:
    """
    Compute entry / stop-loss / target levels.

    For equities/indices — levels are in the underlying's price.
    For options — levels are in the option premium price.

    Returns:
        {
            entry, stop_loss, target1, target2,
            risk_amount, reward_amount, risk_reward_ratio,
            atr_used, is_option
        }
    """
    ltp = indicators.get("ltp")
    atr = indicators.get("atr")
    support = indicators.get("support")
    resistance = indicators.get("resistance")
    swing_low = indicators.get("swing_low")
    swing_high = indicators.get("swing_high")

    if ltp is None:
        return _empty_levels(is_option)

    # If ATR is not available, estimate from recent candles
    if atr is None and len(df) >= 14:
        try:
            from app.indicators.technical import calc_atr
            atr_series = calc_atr(df)
            atr = float(atr_series.dropna().iloc[-1])
        except Exception:
            atr = ltp * 0.01  # 1% fallback

    if atr is None:
        atr = ltp * 0.01

    # --- BUY signal levels ---
    if signal == "BUY":
        entry = ltp

        # Stop-loss: below support or ATR-based, whichever is tighter
        sl_candidates = [entry - (atr * atr_multiplier_sl)]
        if swing_low and swing_low < entry:
            sl_candidates.append(swing_low * 0.995)
        if support and support < entry:
            sl_candidates.append(support * 0.998)

        stop_loss = max(sl_candidates)  # tightest stop above candidates

        risk = entry - stop_loss
        if risk <= 0:
            risk = atr * atr_multiplier_sl
            stop_loss = entry - risk

        target1 = entry + (risk * rr_target1)
        target2 = entry + (risk * rr_target2)

        # Cap targets at resistance if known
        if resistance and resistance > entry:
            target1 = min(target1, resistance * 0.998)
            target2 = min(target2, resistance * 1.01)

    # --- SELL signal levels ---
    elif signal == "SELL":
        entry = ltp

        sl_candidates = [entry + (atr * atr_multiplier_sl)]
        if swing_high and swing_high > entry:
            sl_candidates.append(swing_high * 1.005)
        if resistance and resistance > entry:
            sl_candidates.append(resistance * 1.002)

        stop_loss = min(sl_candidates)  # tightest stop below candidates

        risk = stop_loss - entry
        if risk <= 0:
            risk = atr * atr_multiplier_sl
            stop_loss = entry + risk

        target1 = entry - (risk * rr_target1)
        target2 = entry - (risk * rr_target2)

        # Cap at support if known
        if support and support < entry:
            target1 = max(target1, support * 1.002)
            target2 = max(target2, support * 0.999)

    else:
        return _empty_levels(is_option)

    risk_amount = abs(entry - stop_loss)
    reward_amount = abs(target1 - entry)
    rr = reward_amount / risk_amount if risk_amount > 0 else 0.0

    return {
        "entry": round(entry, 2),
        "stop_loss": round(stop_loss, 2),
        "target1": round(target1, 2),
        "target2": round(target2, 2),
        "risk_amount": round(risk_amount, 2),
        "reward_amount": round(reward_amount, 2),
        "risk_reward_ratio": round(rr, 2),
        "atr_used": round(atr, 2),
        "is_option": is_option,
    }


def _empty_levels(is_option: bool) -> dict:
    return {
        "entry": None,
        "stop_loss": None,
        "target1": None,
        "target2": None,
        "risk_amount": None,
        "reward_amount": None,
        "risk_reward_ratio": None,
        "atr_used": None,
        "is_option": is_option,
    }
