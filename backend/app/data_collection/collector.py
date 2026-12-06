"""
DataCollector — automatic, incremental historical candle collection.

When a user selects an instrument, the collector:
  1. Resolves the Upstox instrument key.
  2. Checks the locally stored historical dataset.
  3. Identifies missing date ranges.
  4. Fetches only missing candles (incremental).
  5. Validates incoming records.
  6. Merges into the permanent canonical dataset.
  7. Updates collection state.
  8. Triggers retraining eligibility checks.

Never fabricates candles. Never deletes stored data.
Never used for order execution.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from app.config import get_settings
from app.data_collection.candle_store import (
    ASSET_INDICES, ASSET_OPTIONS, ASSET_STOCKS, CandleStore,
)
from app.market_data.instruments import registry
from app.market_data.parser import candles_to_dataframe, validate_data_quality
from app.market_data.upstox import get_upstox_client

logger = logging.getLogger(__name__)

# Minimum candles required before training is considered eligible
MIN_CANDLES_FOR_TRAINING: Dict[str, int] = {
    "1m":  2000,
    "3m":  1000,
    "5m":  1000,
    "10m": 800,
    "15m": 800,
    "30m": 600,
    "1h":  500,
    "4h":  400,
    "1d":  300,
    "1w":  80,
    "1M":  36,
}

# How many days to look back when doing a first-time collection
LOOKBACK_DAYS: Dict[str, int] = {
    "1m":  1800,
    "3m":  1800,
    "5m":  1800,
    "10m": 1800,
    "15m": 1800,
    "30m": 1800,
    "1h":  1800,
    "4h":  1800,
    "1d":  3650,  # Upstox V3 supports up to one decade for daily candles.
    "1w":  10000,
    "1M":  10000,
}

SUPPORTED_TIMEFRAMES = ["1m","3m","5m","10m","15m","30m","1h","4h","1d","1w","1M"]


def classify_asset(symbol: str) -> str:
    """Return asset class string for a symbol."""
    meta = registry.get(symbol.upper())
    if meta and meta.get("type") == "INDEX":
        return ASSET_INDICES
    return ASSET_STOCKS


class DataCollector:
    """
    Incremental OHLCV data collector with permanent Parquet persistence.
    Safe for concurrent instrument/timeframe combinations via per-key locks.
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._upstox   = get_upstox_client()
        self._locks: Dict[str, asyncio.Lock] = {}

    def _lock(self, symbol: str, timeframe: str) -> asyncio.Lock:
        key = f"{symbol}_{timeframe}"
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def ensure_data(
        self,
        symbol: str,
        timeframe: str,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """
        Main entry point called when a user selects an instrument.
        Returns a summary dict describing the collection result.
        Never raises; errors are captured in the summary.
        """
        sym  = symbol.upper()
        ac   = classify_asset(sym)
        store = CandleStore(ac, sym, timeframe)

        async with self._lock(sym, timeframe):
            try:
                return await self._collect(store, sym, ac, timeframe, force_refresh)
            except Exception as e:
                logger.error("DataCollector error %s/%s: %s", sym, timeframe, e)
                store.mark_fetch_error(str(e))
                return {"status": "error", "symbol": sym, "timeframe": timeframe, "error": str(e)}

    async def ensure_option_data(
        self,
        underlying: str,
        expiry: str,
        strike: float,
        option_type: str,
        timeframe: str = "1d",
    ) -> Dict[str, Any]:
        """
        Collect data for a specific option contract.
        Stores it separately from the underlying.
        """
        opt_symbol = f"{underlying.upper()}_{expiry}_{int(strike)}_{option_type.upper()}"
        store = CandleStore(ASSET_OPTIONS, opt_symbol, timeframe)

        async with self._lock(opt_symbol, timeframe):
            try:
                ikey = await self._resolve_option_key(underlying, expiry, strike, option_type)
                if not ikey:
                    return {
                        "status": "unavailable",
                        "symbol": opt_symbol,
                        "timeframe": timeframe,
                        "message": "Option instrument key could not be resolved from Upstox.",
                    }
                result = await self._collect_by_key(store, opt_symbol, ASSET_OPTIONS, timeframe, ikey)
                result["underlying"] = underlying
                result["expiry"]     = expiry
                result["strike"]     = strike
                result["option_type"] = option_type
                return result
            except Exception as e:
                logger.error("Option data collection error %s: %s", opt_symbol, e)
                store.mark_fetch_error(str(e))
                return {"status": "error", "symbol": opt_symbol, "timeframe": timeframe, "error": str(e)}

    def get_status(self, symbol: str, timeframe: str) -> Dict[str, Any]:
        """Return current collection status without triggering a fetch."""
        sym   = symbol.upper()
        ac    = classify_asset(sym)
        store = CandleStore(ac, sym, timeframe)
        summary = store.get_summary()
        summary["training_eligible"] = self._is_training_eligible(store, timeframe)
        summary["min_candles_required"] = MIN_CANDLES_FOR_TRAINING.get(timeframe, 300)
        return summary

    def get_all_statuses(
        self, symbols: List[str], timeframes: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        tfs = timeframes or ["5m","15m","1h","1d"]
        results = []
        for sym in symbols:
            for tf in tfs:
                s = self.get_status(sym, tf)
                s["symbol"] = sym
                s["timeframe"] = tf
                results.append(s)
        return results

    def get_stored_dataframe(self, symbol: str, timeframe: str) -> pd.DataFrame:
        """Load the canonical stored DataFrame for analysis / training."""
        sym   = symbol.upper()
        ac    = classify_asset(sym)
        store = CandleStore(ac, sym, timeframe)
        return store.load_canonical()

    # ------------------------------------------------------------------
    # Internal collection logic
    # ------------------------------------------------------------------

    async def _collect(
        self,
        store: CandleStore,
        symbol: str,
        asset_class: str,
        timeframe: str,
        force_refresh: bool,
    ) -> Dict[str, Any]:
        ikey = registry.get_instrument_key(symbol)
        if not ikey:
            return {
                "status": "unknown_instrument",
                "symbol": symbol,
                "timeframe": timeframe,
                "message": f"No instrument key found for {symbol}.",
            }
        return await self._collect_by_key(store, symbol, asset_class, timeframe, ikey, force_refresh)

    async def _collect_by_key(
        self,
        store: CandleStore,
        symbol: str,
        asset_class: str,
        timeframe: str,
        instrument_key: str,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        if not self._settings.is_upstox_configured:
            return {
                "status": "upstox_not_configured",
                "symbol": symbol,
                "timeframe": timeframe,
                "message": "Set UPSTOX_ACCESS_TOKEN in .env to enable data collection.",
            }

        # Determine fetch window
        last_ts = None if force_refresh else store.last_timestamp()
        lookback = LOOKBACK_DAYS.get(timeframe, 365)
        earliest_api_date = date(2022, 1, 1) if timeframe in {
            "1m", "3m", "5m", "10m", "15m", "30m", "1h", "4h"
        } else date(2000, 1, 1)
        from_date = (
            # Re-fetch the last stored date to capture later candles and any
            # correction to the most recent session; canonical merge deduplicates.
            last_ts.date() if last_ts else
            max(date.today() - timedelta(days=lookback), earliest_api_date)
        )
        to_date = date.today()

        if from_date > to_date and not force_refresh:
            # Already up to date
            total = store.row_count()
            if self._is_training_eligible(store, timeframe):
                from app.training.service import schedule_model_training
                schedule_model_training(symbol, timeframe, asset_class)
            return {
                "status": "up_to_date",
                "symbol": symbol,
                "timeframe": timeframe,
                "rows_fetched": 0,
                "total_stored": total,
                "training_eligible": self._is_training_eligible(store, timeframe),
            }

        logger.info(
            "Collecting %s %s %s  from=%s to=%s",
            asset_class, symbol, timeframe, from_date, to_date,
        )

        candles = await self._upstox.get_historical_candles(
            instrument_key, timeframe, from_date=from_date, to_date=to_date
        )

        if not candles:
            store.mark_fetch_error("No candles returned from Upstox.")
            return {
                "status": "no_data",
                "symbol": symbol,
                "timeframe": timeframe,
                "message": (
                    "Upstox returned no candles. "
                    "This may be expected for intraday timeframes when the market is closed."
                ),
                "total_stored": store.row_count(),
            }

        # Validate
        df = candles_to_dataframe(candles)
        quality, quality_msg = validate_data_quality(df, min_candles=1, market_open=False)
        if quality in ("MISSING", "INVALID"):
            store.mark_fetch_error(f"Data quality: {quality_msg}")
            return {
                "status": "invalid_data",
                "symbol": symbol,
                "timeframe": timeframe,
                "message": quality_msg,
            }

        rows_added, total = store.merge_into_canonical(candles, source="upstox_v3")
        store.mark_fetch_success(rows_added, total)
        if self._is_training_eligible(store, timeframe):
            from app.training.service import schedule_model_training
            schedule_model_training(symbol, timeframe, asset_class)

        result = {
            "status": "collected",
            "symbol": symbol,
            "timeframe": timeframe,
            "rows_fetched": len(candles),
            "rows_added": rows_added,
            "total_stored": total,
            "training_eligible": self._is_training_eligible(store, timeframe),
            "min_candles_required": MIN_CANDLES_FOR_TRAINING.get(timeframe, 300),
        }
        logger.info("Collection result: %s", result)
        return result

    async def _resolve_option_key(
        self, underlying: str, expiry: str, strike: float, option_type: str
    ) -> Optional[str]:
        """Try to resolve the option instrument key from the live chain."""
        try:
            from app.options.analyzer import options_analyzer
            chain_data = await options_analyzer.get_option_chain(underlying.upper(), expiry)
            chain = chain_data.get("chain", [])
            for row in chain:
                if abs(row.get("strike", 0) - strike) < 0.01:
                    key = "call" if option_type.upper() == "CE" else "put"
                    contract = row.get(key) or {}
                    ikey = contract.get("instrument_key")
                    if ikey:
                        return ikey
        except Exception as e:
            logger.debug("Option key resolution failed: %s", e)
        return None

    def _is_training_eligible(self, store: CandleStore, timeframe: str) -> bool:
        min_rows = MIN_CANDLES_FOR_TRAINING.get(timeframe, 300)
        return store.row_count() >= min_rows

    # ------------------------------------------------------------------
    # Live candle persistence (called from broadcaster)
    # ------------------------------------------------------------------

    def persist_closed_candle(
        self,
        symbol: str,
        timeframe: str,
        candle: Dict[str, Any],
    ) -> None:
        """
        Persist a finalized (closed) candle from the live broadcaster.
        Called at candle close — never for forming candles.
        Non-blocking: errors are logged but not raised.
        """
        try:
            ac    = classify_asset(symbol)
            store = CandleStore(ac, symbol.upper(), timeframe)
            store.merge_into_canonical([candle], source="live_broadcaster")
            if self._is_training_eligible(store, timeframe):
                from app.training.service import schedule_model_training
                schedule_model_training(symbol, timeframe, ac)
        except Exception as e:
            logger.debug("persist_closed_candle error %s/%s: %s", symbol, timeframe, e)


# Module singleton
_collector: Optional[DataCollector] = None


def get_collector() -> DataCollector:
    global _collector
    if _collector is None:
        _collector = DataCollector()
    return _collector
