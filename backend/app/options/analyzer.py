"""
Options analysis module.
Evaluates option contracts based on underlying trend, option-specific metrics,
liquidity, IV, moneyness, and time-to-expiry.

IMPORTANT: This module generates analysis signals only.
It does NOT place, modify, or cancel any order.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import httpx

from app.config import get_settings
from app.indicators.technical import calculate_all_indicators, derive_trend
from app.market_data.instruments import registry
from app.market_data.parser import candles_to_dataframe
from app.market_data.freshness import freshness_limit_seconds
from app.market_data.upstox import get_upstox_client
from app.regime.detector import regime_detector
from app.signals.signal_engine import NO_TRADE, BUY, SELL, signal_engine

logger = logging.getLogger(__name__)


def days_to_expiry(expiry_str: str) -> int:
    """Return calendar days from today to expiry."""
    try:
        exp = datetime.strptime(expiry_str, "%Y-%m-%d").date()
        return (exp - date.today()).days
    except Exception:
        return 999


def intrinsic_value(ltp_underlying: float, strike: float, option_type: str) -> float:
    if option_type == "CE":
        return max(0.0, ltp_underlying - strike)
    else:
        return max(0.0, strike - ltp_underlying)


def time_value(option_premium: float, iv_val: float) -> float:
    return max(0.0, option_premium - iv_val)


def moneyness(ltp_underlying: float, strike: float, option_type: str) -> str:
    """Return ATM / ITM / OTM."""
    pct = abs(ltp_underlying - strike) / ltp_underlying * 100
    if pct < 0.5:
        return "ATM"
    if option_type == "CE":
        return "ITM" if ltp_underlying > strike else "OTM"
    else:
        return "ITM" if ltp_underlying < strike else "OTM"


class OptionsAnalyzer:
    """
    Full options analysis pipeline:
    - Chain fetch (live Upstox API)
    - Individual contract evaluation
    - Best CE/PE setup ranking
    - Full option signal with underlying confirmation
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._upstox = get_upstox_client()

    # ------------------------------------------------------------------
    # Chain
    # ------------------------------------------------------------------

    async def get_option_chain(
        self,
        underlying: str,
        expiry: str,
    ) -> Dict[str, Any]:
        """Return a structured option chain for the given underlying + expiry."""
        settings = self._settings
        underlying_ltp = await self._get_underlying_ltp(underlying)

        chain_rows = []
        is_live = False

        if settings.is_upstox_configured:
            ikey = registry.get_instrument_key(underlying)
            if ikey:
                raw = await self._fetch_chain_from_upstox(ikey, expiry)
                if raw:
                    chain_rows = self._parse_chain_v2(raw, underlying, expiry)
                    is_live = True
                    # Use spot price from chain response if available
                    if raw and isinstance(raw[0], dict):
                        spot = raw[0].get("underlying_spot_price")
                        if spot:
                            underlying_ltp = float(spot)

        if not chain_rows:
            # No live data — return empty chain with clear indicator
            return {
                "underlying": underlying,
                "underlying_ltp": underlying_ltp,
                "expiry": expiry,
                "chain": [],
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "is_synthetic": False,
                "error": f"No live option chain data available for {underlying} expiry {expiry}. "
                         "Ensure Upstox access token is valid and the expiry date is correct.",
            }

        return {
            "underlying": underlying,
            "underlying_ltp": underlying_ltp,
            "expiry": expiry,
            "chain": chain_rows,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "is_synthetic": False,
        }

    async def _fetch_chain_from_upstox(
        self, instrument_key: str, expiry: str
    ) -> List[Dict]:
        """
        Fetch option chain from Upstox v2 API.
        The v2 chain endpoint returns rows with call_options / put_options nested.
        """
        try:
            rows = await self._upstox.get_option_contracts(instrument_key, expiry)
            return rows
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                raise
            logger.warning("Chain fetch failed %s %s: %s", instrument_key, expiry, e)
            return []
        except Exception as e:
            logger.warning("Chain fetch failed %s %s: %s", instrument_key, expiry, e)
            return []

    def _parse_chain_v2(
        self, raw: List[Dict], underlying: str, expiry: str
    ) -> List[Dict]:
        """
        Parse Upstox v2 option chain response.

        Each row has structure:
        {
            "strike_price": 22400.0,
            "expiry": "2026-10-13",
            "underlying_spot_price": 22447.05,
            "call_options": {
                "instrument_key": "...",
                "market_data": {
                    "ltp": 84.4, "volume": ..., "oi": ...,
                    "bid_price": ..., "ask_price": ..., "close_price": ...
                },
                "option_greeks": {"iv": ..., "delta": ..., "gamma": ..., "theta": ..., "vega": ...}
            },
            "put_options": { ... same structure ... }
        }
        """
        chain_rows = []
        for row in raw:
            strike = float(row.get("strike_price", 0))
            if strike == 0:
                continue

            def _parse_leg(leg: Dict, opt_type: str) -> Optional[Dict]:
                if not leg or not isinstance(leg, dict):
                    return None
                md = leg.get("market_data") or {}
                greeks = leg.get("option_greeks") or {}
                # A previous close is not a current option quote. Keep missing LTP
                # missing so the scanner can reject it rather than rank stale data.
                ltp = md.get("ltp")
                return {
                    "instrument_key": leg.get("instrument_key", ""),
                    "symbol": leg.get("instrument_key", ""),
                    "underlying": underlying,
                    "expiry": expiry,
                    "strike": strike,
                    "option_type": opt_type,
                    "ltp": ltp,
                    "bid": md.get("bid_price"),
                    "ask": md.get("ask_price"),
                    "volume": md.get("volume"),
                    "oi": md.get("oi"),
                    "oi_change": (md.get("oi", 0) or 0) - (md.get("prev_oi", 0) or 0),
                    "iv": greeks.get("iv"),
                    "delta": greeks.get("delta"),
                    "gamma": greeks.get("gamma"),
                    "theta": greeks.get("theta"),
                    "vega": greeks.get("vega"),
                    "is_synthetic": False,
                }

            chain_rows.append({
                "strike": strike,
                "call": _parse_leg(row.get("call_options") or {}, "CE"),
                "put":  _parse_leg(row.get("put_options")  or {}, "PE"),
            })

        return sorted(chain_rows, key=lambda x: x["strike"])

    # ------------------------------------------------------------------
    # Single option analysis
    # ------------------------------------------------------------------

    async def analyse_option(
        self,
        underlying: str,
        expiry: str,
        strike: float,
        option_type: str,  # CE | PE
    ) -> Dict[str, Any]:
        """
        Full analysis of a specific option contract.
        Evaluates the underlying AND the option contract separately.
        An option does NOT automatically inherit the underlying's signal.
        """
        # 1. Underlying analysis
        underlying_df = await self._get_underlying_data(underlying)
        underlying_ind = calculate_all_indicators(underlying_df) if underlying_df is not None else {}
        underlying_trend = derive_trend(underlying_ind) if underlying_ind else "NEUTRAL"
        underlying_regime = regime_detector.detect(underlying_df) if underlying_df is not None and not underlying_df.empty else {}
        underlying_regime_name = underlying_regime.get("regime", "SIDEWAYS") if underlying_regime else "SIDEWAYS"
        underlying_signal_result = (
            signal_engine.generate_signal(underlying, underlying_df, "INDEX" if registry.is_index(underlying) else "STOCK")
            if underlying_df is not None else None
        )
        underlying_signal = underlying_signal_result["signal"] if underlying_signal_result else NO_TRADE
        underlying_ltp = underlying_ind.get("ltp")

        # 2. Option data
        chain = await self.get_option_chain(underlying, expiry)
        option_data = self._find_contract(chain["chain"], strike, option_type)

        if not option_data:
            return self._no_option_result(underlying, expiry, strike, option_type, "Option contract not found.")

        # Replace chain snapshot fields with the timestamped full quote before
        # presenting selected-contract details or estimates.
        quote_key = option_data.get("instrument_key")
        quote_map = await self._upstox.get_quotes([quote_key] if quote_key else [])
        quote = quote_map.get(quote_key or "") or next(
            (q for q in quote_map.values() if q.get("instrument_token") == quote_key), None
        )
        if not quote or not quote.get("last_trade_time"):
            return self._no_option_result(underlying, expiry, strike, option_type,
                                          "Timestamped live quote is unavailable; signal disabled.")
        try:
            quote_time = datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000, timezone.utc)
            quote_age = (datetime.now(timezone.utc) - quote_time).total_seconds()
        except (TypeError, ValueError, OSError):
            return self._no_option_result(underlying, expiry, strike, option_type,
                                          "Quote timestamp is invalid; signal disabled.")
        if quote_age < 0 or quote_age > (freshness_limit_seconds("option_quote", "default") or 120):
            return self._no_option_result(underlying, expiry, strike, option_type,
                                          "Option quote is stale; signal disabled.")
        depth = quote.get("depth") or {}
        bids, asks = depth.get("buy") or [], depth.get("sell") or []
        option_data.update({
            "ltp": quote.get("last_price"), "volume": quote.get("volume"),
            "oi": quote.get("oi"), "bid": bids[0].get("price") if bids else None,
            "ask": asks[0].get("price") if asks else None,
            "quote_timestamp": quote_time.isoformat(), "quote_age_seconds": round(quote_age, 1),
        })

        # 3. Option-specific signal
        option_signal = self._evaluate_option_signal(
            option_data, underlying_ltp, underlying_trend,
            underlying_regime_name, underlying_signal, expiry
        )

        # 4. Risk levels (on option premium)
        # A quote snapshot cannot produce historical ATR or a defensible stop.
        # Do not synthesize candles to manufacture target/stop estimates.
        risk_levels = {}
        if option_signal["signal"] in (BUY, SELL):
            option_signal["risks"].append(
                "Contract-specific historical volatility is unavailable; entry, target and stop are not estimated."
            )

        return {
            "underlying": underlying,
            "underlying_ltp": underlying_ltp,
            "underlying_trend": underlying_trend,
            "underlying_regime": underlying_regime_name,
            "underlying_signal": underlying_signal,

            "expiry": expiry,
            "strike": strike,
            "option_type": option_type,
            "dte": days_to_expiry(expiry),
            "moneyness": moneyness(underlying_ltp or strike, strike, option_type) if underlying_ltp else "UNKNOWN",

            "option_data": option_data,
            "signal": NO_TRADE,
            "original_signal": option_signal["signal"],
            "confidence": option_signal["confidence"],
            "opportunity_score": option_signal["opportunity_score"],
            "score_basis": "rule_based_proxy",
            "model_available": False,
            "model_id": None, "model_version": None, "training_date_range": None,
            "oos_metrics": None, "calibration_summary": None,
            "validation_status": "UNVALIDATED - research only",
            "data_as_of": option_data.get("quote_timestamp"),
            "freshness_status": "FRESH", "regime": underlying_regime_name,
            "timeframe_votes": {}, "sample_size": 0,
            "failed_conditions": ["model is not promoted with a passed P&L gate",
                                   "calibrated probability and expected net return are unavailable",
                                   "multi-timeframe agreement is unavailable"],
            "reasons": option_signal["reasons"] + ["No validated model, calibration, and net-return gate is available."],
            "risks": option_signal["risks"],
            "risk_levels": risk_levels,
            "invalidation": option_signal.get("invalidation"),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    # ------------------------------------------------------------------
    # Best options finder
    # ------------------------------------------------------------------

    async def find_best_options(
        self,
        underlying: str,
        expiry: str,
        top_n: int = 3,
    ) -> Dict[str, Any]:
        """
        Scan nearby strikes and rank CE and PE setups separately.
        Does NOT pick options purely on cheap premium.
        """
        chain_data = await self.get_option_chain(underlying, expiry)
        chain = chain_data["chain"]
        underlying_ltp = chain_data.get("underlying_ltp")

        # Underlying context
        underlying_df = await self._get_underlying_data(underlying)
        underlying_ind = calculate_all_indicators(underlying_df) if underlying_df is not None else {}
        underlying_trend = derive_trend(underlying_ind) if underlying_ind else "NEUTRAL"
        underlying_signal_result = (
            signal_engine.generate_signal(underlying, underlying_df)
            if underlying_df is not None else None
        )
        underlying_signal = underlying_signal_result["signal"] if underlying_signal_result else NO_TRADE
        underlying_regime_info = regime_detector.detect(underlying_df) if underlying_df is not None and not underlying_df.empty else {}
        underlying_regime = underlying_regime_info.get("regime", "SIDEWAYS") if underlying_regime_info else "SIDEWAYS"

        best_calls = []
        best_puts = []

        for row in chain:
            strike = row["strike"]
            # Call
            if row.get("call"):
                score = self._score_option(
                    row["call"], underlying_ltp, underlying_trend,
                    underlying_regime, underlying_signal, expiry
                )
                if score["signal"] in (BUY, SELL):
                    best_calls.append({**score, "strike": strike, "option_type": "CE", "expiry": expiry,
                                       "ltp": row["call"].get("ltp"),
                                       "bid": row["call"].get("bid"), "ask": row["call"].get("ask"),
                                       "volume": row["call"].get("volume"), "oi": row["call"].get("oi"),
                                       "instrument_key": row["call"].get("instrument_key", "")})
            # Put
            if row.get("put"):
                score = self._score_option(
                    row["put"], underlying_ltp, underlying_trend,
                    underlying_regime, underlying_signal, expiry
                )
                if score["signal"] in (BUY, SELL):
                    best_puts.append({**score, "strike": strike, "option_type": "PE", "expiry": expiry,
                                      "ltp": row["put"].get("ltp"),
                                      "bid": row["put"].get("bid"), "ask": row["put"].get("ask"),
                                      "volume": row["put"].get("volume"), "oi": row["put"].get("oi"),
                                      "instrument_key": row["put"].get("instrument_key", "")})

        # Refresh every shortlist with timestamped full quotes. The option-chain
        # endpoint does not expose per-contract last-trade timestamps.
        shortlist = best_calls + best_puts
        quote_map = await self._upstox.get_quotes([x.get("instrument_key", "") for x in shortlist])
        fresh_calls, fresh_puts = [], []
        for item in shortlist:
            quote = quote_map.get(item.get("instrument_key", "")) or next(
                (q for q in quote_map.values() if q.get("instrument_token") == item.get("instrument_key")), None
            )
            if not quote or not quote.get("last_trade_time"):
                continue
            try:
                traded_at = datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000, timezone.utc)
                age = (datetime.now(timezone.utc) - traded_at).total_seconds()
            except (TypeError, ValueError, OSError):
                continue
            depth = quote.get("depth") or {}
            bids, asks = depth.get("buy") or [], depth.get("sell") or []
            bid = bids[0].get("price") if bids else None
            ask = asks[0].get("price") if asks else None
            ltp, volume = quote.get("last_price"), quote.get("volume")
            if age < 0 or age > (freshness_limit_seconds("option_quote", "default") or 120) or not ltp or not volume or not bid or not ask or ask < bid:
                continue
            item.update({"ltp": ltp, "bid": bid, "ask": ask, "volume": volume,
                         "oi": quote.get("oi"), "quote_timestamp": traded_at.isoformat(),
                         "quote_age_seconds": round(age, 1)})
            refreshed_score = self._score_option(
                item, underlying_ltp, underlying_trend, underlying_regime, underlying_signal, expiry
            )
            if refreshed_score["signal"] not in (BUY, SELL):
                continue
            item.update(refreshed_score)
            item["spread_pct"] = round((ask - bid) / ltp * 100, 2)
            (fresh_calls if item["option_type"] == "CE" else fresh_puts).append(item)

        best_calls, best_puts = fresh_calls, fresh_puts
        best_calls.sort(key=lambda x: x["opportunity_score"], reverse=True)
        best_puts.sort(key=lambda x: x["opportunity_score"], reverse=True)

        # Add rank
        for i, c in enumerate(best_calls[:top_n], 1):
            c["rank"] = i
        for i, p in enumerate(best_puts[:top_n], 1):
            p["rank"] = i

        return {
            "underlying": underlying,
            "expiry": expiry,
            "best_calls": best_calls[:top_n],
            "best_puts": best_puts[:top_n],
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "chain_fetched_at": chain_data.get("timestamp"),
        }

    # ------------------------------------------------------------------
    # Internal scoring
    # ------------------------------------------------------------------

    def _evaluate_option_signal(
        self,
        option: Dict,
        underlying_ltp: Optional[float],
        underlying_trend: str,
        underlying_regime: str,
        underlying_signal: str,
        expiry: str,
    ) -> Dict:
        return self._score_option(option, underlying_ltp, underlying_trend,
                                  underlying_regime, underlying_signal, expiry)

    def _score_option(
        self,
        option: Dict,
        underlying_ltp: Optional[float],
        underlying_trend: str,
        underlying_regime: str,
        underlying_signal: str,
        expiry: str,
    ) -> Dict:
        """Score a single option contract and return signal, confidence, opportunity_score."""
        reasons = []
        risks = []
        score = 0.0
        max_score = 0.0

        opt_type = option.get("option_type", "CE")
        strike = option.get("strike", 0)
        ltp = option.get("ltp") or 0
        volume = option.get("volume") or 0
        oi = option.get("oi") or 0
        iv = option.get("iv")
        bid = option.get("bid")
        ask = option.get("ask")
        dte = days_to_expiry(expiry)

        # No current premium or credible spread means no scan candidate.
        if not ltp or ltp <= 0:
            return {"signal": NO_TRADE, "confidence": 0, "opportunity_score": 0,
                    "reasons": ["Current option premium is unavailable."], "risks": [],
                    "invalidation": "No current quote."}
        if dte <= 1:
            return {"signal": NO_TRADE, "confidence": 0, "opportunity_score": 0,
                    "reasons": ["Contract is expired or within one calendar day of expiry."], "risks": [],
                    "invalidation": "Expiry risk filter."}
        if not bid or not ask or bid <= 0 or ask < bid:
            return {"signal": NO_TRADE, "confidence": 0, "opportunity_score": 0,
                    "reasons": ["Valid two-sided quote is unavailable."], "risks": [],
                    "invalidation": "Quote quality filter."}
        quote_spread_pct = (ask - bid) / ltp * 100
        if quote_spread_pct > 5:
            return {"signal": NO_TRADE, "confidence": 0, "opportunity_score": 0,
                    "reasons": [f"Bid/ask spread {quote_spread_pct:.1f}% exceeds the 5% scan limit."], "risks": [],
                    "invalidation": "Liquidity filter."}
        if volume <= 0:
            return {"signal": NO_TRADE, "confidence": 0, "opportunity_score": 0,
                    "reasons": ["Current trading volume is unavailable."], "risks": [],
                    "invalidation": "Liquidity filter."}

        # --- 1. Underlying trend alignment (30 pts) ---
        max_score += 30
        if opt_type == "CE":
            if underlying_trend in ("STRONG_BULLISH", "BULLISH"):
                score += 30
                reasons.append(f"Underlying trend is {underlying_trend.replace('_', ' ').lower()} — supports CALL.")
            elif underlying_trend == "NEUTRAL":
                score += 10
                risks.append("Underlying trend is neutral — limited directional conviction.")
            else:
                risks.append(f"Underlying trend is {underlying_trend.replace('_', ' ').lower()} — unfavourable for CALL.")
        else:
            if underlying_trend in ("STRONG_BEARISH", "BEARISH"):
                score += 30
                reasons.append(f"Underlying trend is {underlying_trend.replace('_', ' ').lower()} — supports PUT.")
            elif underlying_trend == "NEUTRAL":
                score += 10
                risks.append("Underlying trend is neutral — limited directional conviction.")
            else:
                risks.append(f"Underlying trend is {underlying_trend.replace('_', ' ').lower()} — unfavourable for PUT.")

        # --- 2. Underlying signal alignment (20 pts) ---
        max_score += 20
        if (opt_type == "CE" and underlying_signal == BUY) or (opt_type == "PE" and underlying_signal == SELL):
            score += 20
            reasons.append(f"Underlying signal ({underlying_signal}) aligns with this option type.")
        elif underlying_signal == NO_TRADE:
            risks.append("Underlying signal is NO TRADE — reduced conviction.")

        # --- 3. Liquidity (20 pts) ---
        max_score += 20
        liq_score = 0
        if volume >= 100000:
            liq_score += 10
            reasons.append(f"Volume ({volume:,}) is strong.")
        elif volume >= 10000:
            liq_score += 5
        else:
            risks.append(f"Volume ({volume:,}) is low — liquidity concern.")
        if oi >= 500000:
            liq_score += 10
            reasons.append(f"Open interest ({oi:,}) is substantial.")
        elif oi >= 50000:
            liq_score += 5
        else:
            risks.append(f"Open interest ({oi:,}) is low.")
        score += liq_score

        # --- 4. Bid/ask spread (10 pts) ---
        max_score += 10
        if bid and ask and ltp:
            spread_pct = (ask - bid) / ltp * 100 if ltp > 0 else 999
            if spread_pct < 2:
                score += 10
                reasons.append(f"Bid/ask spread is tight ({spread_pct:.1f}%).")
            elif spread_pct < 5:
                score += 5
            else:
                risks.append(f"Bid/ask spread is wide ({spread_pct:.1f}%) — slippage risk.")

        # --- 5. Moneyness (10 pts) ---
        max_score += 10
        if underlying_ltp:
            mn = moneyness(underlying_ltp, strike, opt_type)
            if mn == "ATM":
                score += 10
                reasons.append("Strike is At-The-Money — balanced risk/reward.")
            elif mn == "OTM":
                dist = abs(underlying_ltp - strike) / underlying_ltp * 100
                if dist < 3:
                    score += 7
                    reasons.append(f"Near OTM ({dist:.1f}% from underlying).")
                else:
                    score += 3
                    risks.append(f"Deep OTM ({dist:.1f}% from underlying) — lower probability.")

        # --- 6. DTE (10 pts) ---
        max_score += 10
        if 3 <= dte <= 10:
            score += 10
            reasons.append(f"Expiry in {dte} days — optimal short-term window.")
        elif 1 <= dte < 3:
            score += 5
            risks.append(f"Expiry in {dte} day(s) — theta decay accelerating rapidly.")
        elif dte > 30:
            score += 7
            reasons.append(f"Expiry in {dte} days — adequate time value.")
        else:
            score += 8

        if dte <= 0:
            return {"signal": NO_TRADE, "confidence": 0, "opportunity_score": 0,
                    "reasons": ["Option has expired."], "risks": [], "invalidation": "Expired."}

        # --- Final classification ---
        pct = (score / max_score * 100) if max_score > 0 else 0.0

        if pct >= 70:
            original_signal = BUY if opt_type == "CE" else SELL
        elif pct >= 50:
            original_signal = "HOLD"
        else:
            original_signal = NO_TRADE
            risks.append("Insufficient evidence — NO TRADE recommended.")

        signal = NO_TRADE
        risks.append("UNVALIDATED - research only: calibrated probability and net-return gates are unavailable.")
        invalidation = (
            f"Setup invalid if underlying closes against the expected direction by more than 1 ATR."
        )

        return {
            "signal": signal,
            "original_signal": original_signal,
            "confidence": round(pct, 1),
            "opportunity_score": round(pct * 0.95, 1),
            "reasons": reasons,
            "risks": risks,
            "invalidation": invalidation,
        }

    # ------------------------------------------------------------------
    # Data helpers
    # ------------------------------------------------------------------

    async def _get_underlying_ltp(self, symbol: str) -> Optional[float]:
        """Return live LTP or None — no demo fallback."""
        settings = self._settings
        if not settings.is_upstox_configured:
            return None
        ikey = registry.get_instrument_key(symbol)
        if not ikey:
            return None
        data = await self._upstox.get_ltp(ikey)
        if data:
            for key, val in data.items():
                if isinstance(val, dict) and "last_price" in val:
                    return float(val["last_price"])
        return None

    async def _get_underlying_data(self, symbol: str) -> Optional[pd.DataFrame]:
        """Return live daily candles or None — no demo fallback."""
        settings = self._settings
        if not settings.is_upstox_configured:
            return None
        ikey = registry.get_instrument_key(symbol)
        if not ikey:
            return None
        candles = await self._upstox.get_historical_candles(
            ikey, "1d", from_date=(date.today() - timedelta(days=365))
        )
        if candles:
            return candles_to_dataframe(candles)
        return None

    def _find_contract(self, chain: List[Dict], strike: float, option_type: str) -> Optional[Dict]:
        """Find a specific contract in a chain by strike and type."""
        for row in chain:
            if abs(row.get("strike", 0) - strike) < 0.01:
                key = "call" if option_type.upper() == "CE" else "put"
                return row.get(key)
        return None

    def _no_option_result(
        self, underlying: str, expiry: str, strike: float, option_type: str, reason: str
    ) -> Dict:
        return {
            "underlying": underlying,
            "expiry": expiry,
            "strike": strike,
            "option_type": option_type,
            "signal": NO_TRADE,
            "confidence": 0,
            "opportunity_score": 0,
            "reasons": [reason],
            "risks": [],
            "risk_levels": {},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }


# Singleton
options_analyzer = OptionsAnalyzer()
