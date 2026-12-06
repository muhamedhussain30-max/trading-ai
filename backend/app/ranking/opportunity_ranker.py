"""
Market scanner and opportunity ranker.
Scans the configured universe, runs the signal engine on each instrument,
and returns only the strongest qualified setups.

Philosophy: DO NOT show more signals — show BETTER-QUALIFIED signals.
If nothing meets the bar, clearly return NO_QUALITY_SETUP.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pandas as pd

from app.config import get_settings
from app.indicators.technical import derive_trend
from app.market_data.instruments import SCAN_UNIVERSE, registry
from app.market_data.parser import candles_to_dataframe
from app.market_data.upstox import get_upstox_client
from app.signals.signal_engine import NO_TRADE, signal_engine

logger = logging.getLogger(__name__)


class OpportunityRanker:
    """
    Scans a universe of instruments and ranks them by opportunity score.
    Only instruments that pass ALL quality/confidence/risk-reward filters
    are promoted to the top-opportunities list.
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._upstox = get_upstox_client()

    async def scan(
        self,
        universe: Optional[List[str]] = None,
        filters: Optional[Dict] = None,
        top_n: int = 5,
        timeframe: str = "1d",
    ) -> Dict[str, Any]:
        """
        Scan instruments and return ranked opportunities.

        Args:
            universe: List of symbols to scan. Defaults to SCAN_UNIVERSE.
            filters: Optional filter overrides {signal, trend, min_confidence, ...}
            top_n: Maximum number of results to return (3/5/10).
            timeframe: Candle timeframe for analysis.

        Returns:
            {
                opportunities: [...],
                total_scanned: int,
                qualified: int,
                filtered_out: int,
                no_quality_setup: bool,
                message: str,
                timestamp: str,
            }
        """
        symbols = universe or SCAN_UNIVERSE
        filters = filters or {}
        settings = self._settings

        if not settings.is_upstox_configured:
            return {
                "opportunities": [],
                "total_scanned": 0,
                "qualified": 0,
                "filtered_out": 0,
                "no_quality_setup": True,
                "message": "Live market data unavailable — Upstox access token not configured.",
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }

        min_confidence = filters.get("min_confidence", settings.min_signal_confidence)
        min_score = filters.get("min_score", settings.min_opportunity_score)
        min_rr = filters.get("min_rr", settings.min_risk_reward)
        signal_filter = filters.get("signal")       # BUY | SELL | None (all)
        trend_filter = filters.get("trend")         # BULLISH | BEARISH | None
        instrument_filter = filters.get("instrument_type")  # STOCK | INDEX | OPTION | None

        logger.info("Scanning %d instruments (timeframe=%s)…", len(symbols), timeframe)

        # Run analysis concurrently but throttled
        tasks = [self._analyse_symbol(sym, timeframe) for sym in symbols]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        raw_signals = []
        for sym, result in zip(symbols, results):
            if isinstance(result, Exception):
                logger.debug("Scan error for %s: %s", sym, result)
                continue
            if result:
                raw_signals.append(result)

        total_scanned = len(raw_signals)

        # Apply filters
        qualified = []
        for sig in raw_signals:
            if sig["signal"] == NO_TRADE:
                continue
            if sig["confidence"] < min_confidence:
                continue
            if sig["opportunity_score"] < min_score:
                continue
            rr = (sig.get("risk_levels") or {}).get("risk_reward_ratio") or 0.0
            if rr < min_rr:
                continue
            if signal_filter and sig["signal"] != signal_filter:
                continue
            if trend_filter and not sig["trend"].upper().startswith(trend_filter.upper()):
                continue
            itype = registry.get_type(sig["symbol"]) or "STOCK"
            if instrument_filter and itype != instrument_filter:
                continue
            qualified.append(sig)

        filtered_out = total_scanned - len(qualified)

        # Rank by opportunity score
        # Raw model confidence and technical scores are not calibrated expected returns.
        qualified.sort(key=lambda x: x.get("ranking_value", 0.0), reverse=True)
        top = qualified[:top_n]

        # Shape output
        opportunities = [self._shape_opportunity(sig, rank + 1) for rank, sig in enumerate(top)]

        no_quality = len(opportunities) == 0
        message = (
            "No instrument currently meets the configured confidence, "
            "trend, liquidity and risk/reward requirements. Recommendation: WAIT."
            if no_quality
            else None
        )

        return {
            "opportunities": opportunities,
            "total_scanned": total_scanned,
            "qualified": len(qualified),
            "filtered_out": filtered_out,
            "no_quality_setup": no_quality,
            "message": message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    async def _analyse_symbol(self, symbol: str, timeframe: str) -> Optional[Dict]:
        """Fetch data and run signal engine for one symbol."""
        try:
            df = await self._get_data(symbol, timeframe)
            if df is None or df.empty:
                return None
            instrument_type = registry.get_type(symbol) or "STOCK"
            result = signal_engine.generate_signal(symbol, df, instrument_type, timeframe)
            return result
        except Exception as e:
            logger.debug("Symbol analysis failed %s: %s", symbol, e)
            return None

    async def _get_data(self, symbol: str, timeframe: str) -> Optional[pd.DataFrame]:
        """Fetch live OHLCV data from Upstox. Returns None if unavailable — no demo fallback."""
        settings = self._settings
        if not settings.is_upstox_configured:
            return None

        instrument_key = registry.get_instrument_key(symbol)
        if not instrument_key:
            return None

        from_date = date.today() - timedelta(days=365)
        candles = await self._upstox.get_historical_candles(
            instrument_key, timeframe, from_date=from_date
        )
        if candles and len(candles) >= 50:
            return candles_to_dataframe(candles)
        return None

    def _shape_opportunity(self, sig: Dict, rank: int) -> Dict:
        """Convert a raw signal dict into a compact opportunity dict."""
        rl = sig.get("risk_levels") or {}
        meta = registry.get(sig["symbol"]) or {}
        display_name = meta.get("name", sig["symbol"])

        return {
            "rank": rank,
            "symbol": sig["symbol"],
            "display_name": display_name,
            "instrument_type": sig["instrument_type"],
            "signal": sig["signal"],
            "opportunity_score": sig["opportunity_score"],
            "confidence": sig["confidence"],
            "trend": sig.get("trend", "NEUTRAL"),
            "regime": sig.get("regime", "SIDEWAYS"),
            "risk_reward": rl.get("risk_reward_ratio"),
            "entry": rl.get("entry"),
            "stop_loss": rl.get("stop_loss"),
            "target1": rl.get("target1"),
            "ltp": (sig.get("indicators") or {}).get("ltp"),
            "reasons": sig.get("reasons", [])[:4],
            "risks": sig.get("risks", [])[:3],
            "ranking_value": (sig.get("calibrated_probability") or 0) * (sig.get("expected_net_return") or 0),
            "sample_size": sig.get("sample_size", 0),
            "confidence_interval": sig.get("confidence_interval"),
            "validation_status": sig.get("validation_status", "UNVALIDATED - research only"),
        }


# Multi-timeframe scanner
class MultiTimeframeAnalyser:
    """
    Runs the signal engine across multiple timeframes for a single instrument
    and computes an overall multi-timeframe confirmation score.
    """

    TIMEFRAMES = ["5m", "15m", "1h", "1d"]

    def __init__(self) -> None:
        self._upstox = get_upstox_client()
        self._settings = get_settings()

    async def analyse(self, symbol: str) -> Dict[str, Any]:
        """Return per-timeframe signals and an overall confirmation label."""
        from app.indicators.technical import calculate_all_indicators

        tasks = [self._analyse_tf(symbol, tf) for tf in self.TIMEFRAMES]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        tf_results = []
        for tf, res in zip(self.TIMEFRAMES, results):
            if isinstance(res, Exception) or res is None:
                tf_results.append({"timeframe": tf, "trend": "UNKNOWN", "signal": NO_TRADE, "indicators": {}})
            else:
                tf_results.append(res)

        # Count agreement
        signals = [r["signal"] for r in tf_results if r["signal"] != NO_TRADE]
        if not signals:
            confirmation = "WEAK"
        else:
            from collections import Counter
            counts = Counter(signals)
            majority = counts.most_common(1)[0]
            ratio = majority[1] / len(signals)
            if ratio >= 0.75:
                confirmation = "STRONG"
            elif ratio >= 0.5:
                confirmation = "MODERATE"
            else:
                confirmation = "CONFLICTING"

        return {
            "symbol": symbol,
            "timeframes": tf_results,
            "overall_confirmation": confirmation,
        }

    async def _analyse_tf(self, symbol: str, timeframe: str) -> Optional[Dict]:
        """Fetch and signal one timeframe."""
        try:
            from app.indicators.technical import calculate_all_indicators, derive_trend
            from app.market_data.parser import candles_to_dataframe
            settings = self._settings

            if not settings.is_upstox_configured:
                return None

            ikey = registry.get_instrument_key(symbol)
            if not ikey:
                return None

            lookback = timedelta(days=30) if timeframe in ("5m", "15m", "1h") else timedelta(days=365)
            candles = await self._upstox.get_historical_candles(
                ikey, timeframe, from_date=(date.today() - lookback)
            )
            if not candles or len(candles) < 20:
                # Intraday data not available for this token type — skip timeframe
                return None

            df = candles_to_dataframe(candles)
            if df is None or df.empty:
                return None

            ind = calculate_all_indicators(df)
            trend = derive_trend(ind)
            sig_result = signal_engine.generate_signal(symbol, df, timeframe=timeframe)

            return {
                "timeframe": timeframe,
                "trend": trend,
                "signal": sig_result["signal"],
                "confidence": sig_result["confidence"],
                "indicators": {
                    k: v for k, v in ind.items()
                    if k in ("rsi", "ema9", "ema21", "macd", "adx", "volume_ratio", "volatility")
                },
            }
        except Exception as e:
            logger.debug("MTF analysis failed %s/%s: %s", symbol, timeframe, e)
            return None


# Singletons
opportunity_ranker = OpportunityRanker()
mtf_analyser = MultiTimeframeAnalyser()
