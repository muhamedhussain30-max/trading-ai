"""
Signal generation engine.
Combines technical indicators, market regime, XGBoost predictions,
multi-timeframe confirmation, volume, and risk/reward into a single signal.

IMPORTANT: This engine generates analysis signals only.
It NEVER places, modifies, or cancels any order.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.indicators.technical import calculate_all_indicators, derive_trend
from app.market_data.parser import DataQuality, validate_data_quality
from app.market_data.freshness import active_session_age_seconds, freshness_limit_seconds
from app.models.prediction import predict_direction
from app.regime.detector import regime_detector
from app.risk.risk_manager import calculate_risk_levels

logger = logging.getLogger(__name__)

# Signal constants
BUY = "BUY"
SELL = "SELL"
HOLD = "HOLD"
NO_TRADE = "NO_TRADE"


class SignalEngine:
    """
    Core signal generation engine.
    Produces a single structured signal with confidence, opportunity score,
    entry, stop-loss, targets, and explanatory context.
    """

    def __init__(self) -> None:
        self._settings = get_settings()

    def generate_signal(
        self,
        symbol: str,
        df: pd.DataFrame,
        instrument_type: str = "STOCK",
        timeframe: str = "1d",
        option_context: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """
        Full signal generation pipeline for one instrument/timeframe.

        Returns a rich signal dict including confidence, opportunity score,
        entry/SL/targets, reasons, risks, and invalidation.
        """
        settings = self._settings

        data_as_of = None
        freshness_status = "UNKNOWN"
        if len(df.index):
            try:
                stamp = pd.Timestamp(df.iloc[-1].get("timestamp", df.index[-1]))
                stamp = stamp.tz_localize("Asia/Kolkata") if stamp.tzinfo is None else stamp.tz_convert("Asia/Kolkata")
                data_as_of = stamp.isoformat()
                now = datetime.now(ZoneInfo("Asia/Kolkata"))
                limit = freshness_limit_seconds("upstox_rest", timeframe)
                if limit is not None:
                    age = active_session_age_seconds(stamp.to_pydatetime(), now)
                    freshness_status = "STALE" if age > limit else "FRESH"
            except (TypeError, ValueError, OverflowError):
                freshness_status = "UNKNOWN"

        # --- 1. Data validation ---
        market_open = True  # caller should override if needed
        quality_code, quality_desc = validate_data_quality(df, min_candles=50)
        if quality_code in (DataQuality.MISSING, DataQuality.INVALID):
            return self._no_trade(
                symbol, instrument_type, timeframe,
                reason=f"Data quality: {quality_desc}",
                data_quality=quality_code,
            )

        # --- 2. Technical indicators ---
        indicators = calculate_all_indicators(df)
        if not indicators:
            return self._no_trade(
                symbol, instrument_type, timeframe,
                reason="Could not calculate technical indicators.",
                data_quality=DataQuality.INSUFFICIENT,
            )

        # --- 3. Market regime ---
        regime_info = regime_detector.detect(df)
        regime = regime_info["regime"]

        # --- 4. ML prediction ---
        ml_pred = predict_direction(symbol, df, timeframe=timeframe)
        model_available = ml_pred.get("model_available", False)
        validation_status = ml_pred.get("validation_status", "UNVALIDATED - research only")
        failed_conditions = []
        if not (ml_pred.get("promoted") is True and ml_pred.get("pnl_gate_passed") is True):
            failed_conditions.append("model is not promoted with a passed P&L gate")
        calibrated_probability = ml_pred.get("calibrated_probability")
        expected_net_return = ml_pred.get("expected_net_return")
        if not isinstance(calibrated_probability, (int, float)) or calibrated_probability < settings.min_calibrated_probability:
            failed_conditions.append(f"calibrated probability is below {settings.min_calibrated_probability:.0%} or unavailable")
        if not isinstance(expected_net_return, (int, float)) or expected_net_return <= settings.min_expected_net_return:
            failed_conditions.append(f"expected net return does not exceed {settings.min_expected_net_return:g} or is unavailable")
        failed_conditions.append("multi-timeframe agreement is unavailable")
        if freshness_status != "FRESH":
            failed_conditions.append(f"market data freshness is {freshness_status.lower()}")

        # If model is unavailable, we require very strong technical confluence
        if not model_available:
            ml_up = None
            ml_down = None
        else:
            ml_up = ml_pred.get("up_probability", 0.0) or 0.0
            ml_down = ml_pred.get("down_probability", 0.0) or 0.0

        # --- 5. Trend derivation ---
        trend = derive_trend(indicators)

        # --- 6. Signal logic ---
        signal, reasons, risks = self._determine_signal(
            indicators, trend, regime, ml_up, ml_down, model_available, option_context
        )
        # Inference artifacts do not currently carry an auditable promotion/P&L
        # gate or calibrated net-return contract, so they cannot be actionable.
        if failed_conditions:
            signal = NO_TRADE
            reasons.extend(reason for reason in failed_conditions if reason not in reasons)

        # --- 7. Confidence score ---
        confidence = self._calculate_confidence(
            signal, indicators, trend, regime, ml_up, ml_down, model_available
        )

        # --- 8. Risk levels ---
        risk_levels = calculate_risk_levels(
            df, signal, indicators,
            is_option=(instrument_type == "OPTION")
        )

        # --- 9. Apply minimum filters ---
        rr = risk_levels.get("risk_reward_ratio") or 0.0
        # Keep original signal for display even if downgraded
        original_signal = signal
        no_trade_reason = None
        if signal in (BUY, SELL):
            if confidence < settings.min_signal_confidence:
                signal = NO_TRADE
                no_trade_reason = (
                    f"Confidence {confidence:.1f}% is below the minimum "
                    f"threshold of {settings.min_signal_confidence}%."
                )
                reasons.append(no_trade_reason)
            elif rr < settings.min_risk_reward:
                signal = NO_TRADE
                no_trade_reason = (
                    f"Risk/Reward ratio {rr:.1f} is below the minimum of {settings.min_risk_reward}."
                )
                reasons.append(no_trade_reason)

        # --- 10. Opportunity score ---
        # Score is calculated against the original (pre-filter) signal so partial
        # setups show meaningful scores even when the final output is NO_TRADE.
        opp_score = self._calculate_opportunity_score(
            original_signal, confidence, indicators, trend, regime, ml_up, ml_down,
            model_available, rr, quality_code
        )
        # Zero out score when the final signal is NO_TRADE (not just borderline)
        if signal == NO_TRADE and original_signal == NO_TRADE:
            opp_score = 0.0

        # --- 11. Invalidation level ---
        invalidation = self._derive_invalidation(signal, indicators)

        return {
            "symbol": symbol,
            "instrument_type": instrument_type,
            "timeframe": timeframe,
            "signal": signal,
            "original_signal": original_signal,
            "confidence": round(confidence, 1),
            "opportunity_score": round(opp_score, 1),
            "trend": trend,
            "regime": regime,
            "regime_info": regime_info,
            "indicators": indicators,
            "ml_prediction": ml_pred,
            "risk_levels": risk_levels,
            "reasons": reasons,
            "risks": risks,
            "invalidation": invalidation,
            "data_quality": quality_code,
            "model_available": model_available,
            "model_id": ml_pred.get("model_name"),
            "model_version": ml_pred.get("model_version"),
            "training_date_range": ml_pred.get("training_date_range"),
            "oos_metrics": ml_pred.get("oos_metrics"),
            "calibration_summary": ml_pred.get("calibration_summary"),
            "validation_status": validation_status,
            "data_as_of": data_as_of,
            "freshness_status": freshness_status,
            "timeframe_votes": {timeframe: signal},
            "sample_size": len(df),
            "failed_conditions": failed_conditions if signal == NO_TRADE else [],
            "no_trade_reason": no_trade_reason,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    # ------------------------------------------------------------------
    # Signal determination
    # ------------------------------------------------------------------

    def _determine_signal(
        self,
        ind: dict,
        trend: str,
        regime: str,
        ml_up: Optional[float],
        ml_down: Optional[float],
        model_available: bool,
        option_ctx: Optional[Dict],
    ) -> Tuple[str, List[str], List[str]]:
        reasons = []
        risks = []
        bull_points = 0
        bear_points = 0

        rsi = ind.get("rsi")
        ema9 = ind.get("ema9")
        ema21 = ind.get("ema21")
        sma50 = ind.get("sma50")
        macd = ind.get("macd")
        macd_sig = ind.get("macd_signal")
        macd_hist = ind.get("macd_histogram")
        adx = ind.get("adx")
        plus_di = ind.get("plus_di")
        minus_di = ind.get("minus_di")
        vol_ratio = ind.get("volume_ratio")
        ltp = ind.get("ltp")
        bb_pos = ind.get("bb_position")
        resistance = ind.get("resistance")
        support = ind.get("support")

        # --- EMA alignment ---
        if ema9 and ema21 and ltp:
            if ltp > ema9 > ema21:
                bull_points += 2
                reasons.append("Price above EMA9 and EMA21 — bullish alignment.")
            elif ltp < ema9 < ema21:
                bear_points += 2
                reasons.append("Price below EMA9 and EMA21 — bearish alignment.")

        # --- SMA50 ---
        if sma50 and ltp:
            if ltp > sma50:
                bull_points += 1
                reasons.append("Price above SMA50.")
            else:
                bear_points += 1
                risks.append("Price below SMA50.")

        # --- RSI ---
        if rsi:
            if 55 <= rsi <= 75:
                bull_points += 1
                reasons.append(f"RSI {rsi:.1f} supports bullish momentum.")
            elif rsi > 80:
                risks.append(f"RSI {rsi:.1f} is overbought — pullback risk.")
                bull_points += 0  # No point added — overbought
            elif 25 <= rsi <= 45:
                bear_points += 1
                reasons.append(f"RSI {rsi:.1f} supports bearish momentum.")
            elif rsi < 20:
                risks.append(f"RSI {rsi:.1f} is oversold — bounce risk.")

        # --- MACD ---
        if macd is not None and macd_sig is not None:
            if macd > macd_sig and (macd_hist or 0) > 0:
                bull_points += 2
                reasons.append("MACD is above signal line with positive histogram.")
            elif macd < macd_sig and (macd_hist or 0) < 0:
                bear_points += 2
                reasons.append("MACD is below signal line with negative histogram.")

        # --- ADX ---
        if adx and plus_di and minus_di:
            if adx > 20:
                if plus_di > minus_di:
                    bull_points += 1
                    reasons.append(f"ADX {adx:.1f} confirms bullish trend strength.")
                else:
                    bear_points += 1
                    reasons.append(f"ADX {adx:.1f} confirms bearish trend strength.")
            else:
                risks.append(f"ADX {adx:.1f} — trend is weak or absent.")

        # --- Volume ---
        if vol_ratio:
            if vol_ratio >= 1.2:
                reasons.append(f"Volume is {vol_ratio:.1f}x the 20-period average — above-average activity.")
                if bull_points > bear_points:
                    bull_points += 1
                else:
                    bear_points += 1
            elif vol_ratio < 0.7:
                risks.append("Volume is below average — lower conviction.")

        # --- Bollinger ---
        if bb_pos is not None:
            if bb_pos > 0.8:
                risks.append("Price is near Bollinger Band upper — potential reversal zone.")
            elif bb_pos < 0.2:
                risks.append("Price is near Bollinger Band lower — potential support.")

        # --- Resistance proximity ---
        if resistance and ltp:
            dist_to_res = (resistance - ltp) / ltp * 100
            if 0 < dist_to_res < 1.5:
                risks.append(f"Price is {dist_to_res:.1f}% from resistance at {resistance:.2f}.")

        # --- ML Prediction ---
        if model_available and ml_up is not None and ml_down is not None:
            if ml_up > 0.60:
                bull_points += 3
                reasons.append(f"XGBoost model favours upward movement ({ml_up*100:.0f}%).")
            elif ml_up > 0.50:
                bull_points += 1
                reasons.append(f"XGBoost model slightly favours upward movement ({ml_up*100:.0f}%).")
            elif ml_down > 0.60:
                bear_points += 3
                reasons.append(f"XGBoost model favours downward movement ({ml_down*100:.0f}%).")
            elif ml_down > 0.50:
                bear_points += 1

            # Conflicting ML
            if abs(ml_up - ml_down) < 0.10:
                risks.append("XGBoost model probabilities are close — uncertain direction.")

        # --- Market regime ---
        from app.regime.detector import STRONG_BULLISH, BULLISH, SIDEWAYS, BEARISH, STRONG_BEARISH, HIGH_VOLATILITY
        if regime in (BEARISH, STRONG_BEARISH):
            risks.append(f"Market regime is {regime.replace('_', ' ').lower()} — higher risk for long entries.")
        if regime == HIGH_VOLATILITY:
            risks.append("Market is in high-volatility mode — wider price swings expected.")
        if regime == SIDEWAYS:
            risks.append("Market is sideways — breakout direction not confirmed.")

        # --- Final decision ---
        net = bull_points - bear_points
        total = bull_points + bear_points or 1

        if net >= 5:
            return BUY, reasons, risks
        elif net <= -5:
            return SELL, reasons, risks
        elif net >= 3:
            return BUY, reasons, risks
        elif net <= -3:
            return SELL, reasons, risks
        elif abs(net) <= 2:
            # Conflicting — hold or no trade
            if abs(net) == 2:
                return HOLD, reasons, risks
            reasons.append("Indicators are conflicting or insufficient — no clear directional signal.")
            return NO_TRADE, reasons, risks
        else:
            return NO_TRADE, reasons, risks

    # ------------------------------------------------------------------
    # Confidence scoring
    # ------------------------------------------------------------------

    def _calculate_confidence(
        self,
        signal: str,
        ind: dict,
        trend: str,
        regime: str,
        ml_up: Optional[float],
        ml_down: Optional[float],
        model_available: bool,
    ) -> float:
        if signal == NO_TRADE:
            return 0.0

        score = 50.0

        # ML contribution (up to ±25)
        if model_available and ml_up is not None and ml_down is not None:
            if signal == BUY:
                score += (ml_up - 0.33) * 75  # max +50 at ml_up=1.0
            elif signal == SELL:
                score += (ml_down - 0.33) * 75

        # Trend agreement (up to ±15)
        trend_map = {
            (BUY, "STRONG_BULLISH"): 15,
            (BUY, "BULLISH"): 10,
            (BUY, "NEUTRAL"): 0,
            (BUY, "BEARISH"): -10,
            (BUY, "STRONG_BEARISH"): -15,
            (SELL, "STRONG_BEARISH"): 15,
            (SELL, "BEARISH"): 10,
            (SELL, "NEUTRAL"): 0,
            (SELL, "BULLISH"): -10,
            (SELL, "STRONG_BULLISH"): -15,
        }
        score += trend_map.get((signal, trend), 0)

        # Regime bonus/penalty (up to ±10)
        multiplier = regime_detector.regime_score_multiplier(regime, signal)
        score *= multiplier

        # Volume
        vol_ratio = ind.get("volume_ratio")
        if vol_ratio and vol_ratio >= 1.3:
            score += 5

        # ADX strength
        adx = ind.get("adx")
        if adx and adx > 30:
            score += 5
        elif adx and adx < 15:
            score -= 5

        return max(0.0, min(100.0, score))

    # ------------------------------------------------------------------
    # Opportunity score
    # ------------------------------------------------------------------

    def _calculate_opportunity_score(
        self,
        signal: str,
        confidence: float,
        ind: dict,
        trend: str,
        regime: str,
        ml_up: Optional[float],
        ml_down: Optional[float],
        model_available: bool,
        rr: float,
        data_quality: str,
    ) -> float:
        """
        Weighted opportunity score (0-100).
        Configurable weights aligned with spec section 19.
        """
        if signal == NO_TRADE:
            return 0.0

        weights = {
            "ml_evidence": 0.25,
            "technical_agreement": 0.20,
            "mtf_confirmation": 0.15,
            "regime_strength": 0.15,
            "risk_reward": 0.10,
            "volume": 0.05,
            "liquidity": 0.05,
            "data_quality": 0.05,
        }

        # ML evidence component (0-100)
        if model_available and ml_up is not None:
            ml_val = (ml_up if signal == BUY else ml_down or 0.0) * 100
        else:
            ml_val = confidence * 0.7  # degraded without model

        # Technical agreement (0-100)
        tech_score = confidence  # confidence already incorporates technicals

        # Regime strength (0-100)
        regime_score_map = {
            "STRONG_BULLISH": 90, "BULLISH": 75, "SIDEWAYS": 40,
            "BEARISH": 30, "STRONG_BEARISH": 20,
            "HIGH_VOLATILITY": 35, "LOW_VOLATILITY": 50,
        }
        regime_val = regime_score_map.get(regime, 50)

        # Risk/reward (0-100 mapped from RR ratio)
        rr_val = min(100, rr * 33.3)  # 3:1 = 100

        # Volume (0-100)
        vol_ratio = ind.get("volume_ratio") or 1.0
        vol_val = min(100, vol_ratio * 50)

        # Data quality
        dq_map = {DataQuality.OK: 100, DataQuality.STALE: 50, DataQuality.INSUFFICIENT: 20}
        dq_val = dq_map.get(data_quality, 100)

        raw = (
            weights["ml_evidence"] * ml_val
            + weights["technical_agreement"] * tech_score
            + weights["mtf_confirmation"] * tech_score * 0.8  # MTF estimated
            + weights["regime_strength"] * regime_val
            + weights["risk_reward"] * rr_val
            + weights["volume"] * vol_val
            + weights["liquidity"] * 75  # default; options analyzer overrides
            + weights["data_quality"] * dq_val
        )

        return max(0.0, min(100.0, raw))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _derive_invalidation(self, signal: str, ind: dict) -> str:
        ema21 = ind.get("ema21")
        ema9 = ind.get("ema9")
        support = ind.get("support")
        resistance = ind.get("resistance")
        swing_low = ind.get("swing_low")
        swing_high = ind.get("swing_high")

        if signal == BUY:
            levels = [l for l in [support, swing_low, ema21, ema9] if l]
            if levels:
                lvl = max(levels)
                return f"Setup becomes invalid on a close below {lvl:.2f}."
        elif signal == SELL:
            levels = [l for l in [resistance, swing_high, ema21, ema9] if l]
            if levels:
                lvl = min(levels)
                return f"Setup becomes invalid on a close above {lvl:.2f}."

        return "No specific invalidation level determined."

    def _no_trade(
        self,
        symbol: str,
        instrument_type: str,
        timeframe: str,
        reason: str,
        data_quality: str = DataQuality.OK,
    ) -> Dict[str, Any]:
        return {
            "symbol": symbol,
            "instrument_type": instrument_type,
            "timeframe": timeframe,
            "signal": NO_TRADE,
            "original_signal": NO_TRADE,
            "confidence": 0.0,
            "opportunity_score": 0.0,
            "trend": "NEUTRAL",
            "regime": "SIDEWAYS",
            "regime_info": {},
            "indicators": {},
            "ml_prediction": {"model_available": False},
            "risk_levels": {},
            "reasons": [reason],
            "risks": [],
            "invalidation": "N/A",
            "data_quality": data_quality,
            "model_available": False,
            "model_id": None, "model_version": None, "training_date_range": None,
            "oos_metrics": None, "calibration_summary": None,
            "validation_status": "UNVALIDATED - research only", "data_as_of": None,
            "freshness_status": "UNKNOWN", "timeframe_votes": {timeframe: NO_TRADE},
            "sample_size": 0, "failed_conditions": [reason],
            "no_trade_reason": reason,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }


# Singleton
signal_engine = SignalEngine()
