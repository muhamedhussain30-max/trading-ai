"""
MarketDataBroadcaster — real-time price and candle aggregation for SSE clients.

Architecture
============
• A background poll loop fetches LTP from Upstox REST every ~1 s during market hours.
• Incoming ticks are aggregated into the current open candle for the requested timeframe.
• When a candle interval ends the candle is finalised and a new one begins.
• All connected SSE clients receive JSON events via asyncio.Queue instances.
• Candle logic is completely separate from order logic — this module never touches orders.

Data-freshness contract
=======================
• Every event carries a utc_ts field (ISO 8601).
• Any event older than STALE_THRESHOLD_S is labelled stale=True.
• The /api/market/status endpoint exposes is_stale so the frontend can warn users.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.market_data.instruments import registry
from app.market_data.freshness import active_session_age_seconds, freshness_limit_seconds
from app.market_data.upstox import get_upstox_client

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
STALE_THRESHOLD_S = 30  # seconds before a price is considered stale
POLL_INTERVAL_SECONDS = 1

# Interval durations in seconds for candle aggregation
INTERVAL_SECONDS: Dict[str, int] = {
    "1m": 60, "3m": 180, "5m": 300, "15m": 900,
    "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400,
}


# ---------------------------------------------------------------------------
# Candle aggregation
# ---------------------------------------------------------------------------

class CandleAggregator:
    """
    Aggregates individual price ticks into OHLCV candles for a single instrument
    and timeframe.  Thread-/coroutine-safe via asyncio.
    """

    def __init__(self, symbol: str, timeframe: str) -> None:
        self.symbol = symbol
        self.timeframe = timeframe
        self._interval_s = INTERVAL_SECONDS.get(timeframe, 60)
        self._current: Optional[Dict[str, Any]] = None   # open candle
        self._closed: List[Dict[str, Any]] = []          # finalised candles this session

    def _interval_start(self, ts: datetime) -> datetime:
        """Floor a timestamp to the nearest candle boundary."""
        epoch = ts.timestamp()
        floored = math.floor(epoch / self._interval_s) * self._interval_s
        return datetime.fromtimestamp(floored, tz=timezone.utc)

    def tick(self, price: float, volume: int, ts: Optional[datetime] = None) -> Dict[str, Any]:
        """
        Process one price tick.
        Returns a dict describing the update:
          { "type": "update"|"new_candle", "candle": {...}, "closed": {...} | None }
        """
        now = ts or datetime.now(timezone.utc)
        interval_start = self._interval_start(now)

        if self._current is None:
            # First tick — open a candle
            self._current = self._new_candle(interval_start, price, volume)
            return {"type": "new_candle", "candle": dict(self._current), "closed": None}

        current_start = self._current["timestamp_utc"]
        if isinstance(current_start, str):
            current_start = datetime.fromisoformat(current_start)
        if current_start.tzinfo is None:
            current_start = current_start.replace(tzinfo=timezone.utc)

        if interval_start > current_start:
            # Interval crossed — close current candle and open a new one
            closed = dict(self._current)
            closed["is_closed"] = True
            self._closed.append(closed)
            if len(self._closed) > 500:            # cap memory
                self._closed = self._closed[-500:]
            self._current = self._new_candle(interval_start, price, volume)
            return {"type": "new_candle", "candle": dict(self._current), "closed": closed}
        else:
            # Same interval — update current candle
            self._current["high"] = max(self._current["high"], price)
            self._current["low"]  = min(self._current["low"],  price)
            self._current["close"] = price
            self._current["volume"] = (self._current["volume"] or 0) + volume
            self._current["tick_count"] = self._current.get("tick_count", 1) + 1
            return {"type": "update", "candle": dict(self._current), "closed": None}

    def _new_candle(self, interval_start: datetime, price: float, volume: int) -> Dict[str, Any]:
        return {
            "timestamp": interval_start.astimezone(IST).isoformat(),
            "timestamp_utc": interval_start.isoformat(),
            "open": price, "high": price, "low": price, "close": price,
            "volume": volume, "is_closed": False, "tick_count": 1,
        }

    @property
    def current_candle(self) -> Optional[Dict[str, Any]]:
        return dict(self._current) if self._current else None

    def recent_closed(self, n: int = 10) -> List[Dict[str, Any]]:
        return list(self._closed[-n:])


# ---------------------------------------------------------------------------
# Broadcaster
# ---------------------------------------------------------------------------

class MarketDataBroadcaster:
    """
    Central hub:
    • Polls Upstox LTP for subscribed instruments.
    • Aggregates ticks into candles per (symbol, timeframe) subscription.
    • Pushes events to registered SSE queues.
    • Tracks last-tick timestamps for data-freshness reporting.
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._upstox = get_upstox_client()

        # (symbol, timeframe) -> CandleAggregator
        self._aggregators: Dict[tuple, CandleAggregator] = {}

        # symbol -> set of SSE queues
        self._symbol_queues: Dict[str, Set[asyncio.Queue]] = defaultdict(set)

        # symbol -> last known LTP
        self._ltp_cache: Dict[str, float] = {}

        # symbol -> last tick datetime (UTC)
        self._last_tick: Dict[str, datetime] = {}

        # symbol -> previous close for change % calculation
        self._prev_close: Dict[str, float] = {}

        self._running = False
        self._poll_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._poll_task = asyncio.create_task(self._poll_loop())
        logger.info("MarketDataBroadcaster started.")

    async def stop(self) -> None:
        self._running = False
        if self._poll_task:
            self._poll_task.cancel()
        logger.info("MarketDataBroadcaster stopped.")

    def subscribe(self, symbol: str, timeframe: str, queue: asyncio.Queue) -> None:
        """Register an SSE client queue for a symbol+timeframe."""
        key = (symbol, timeframe)
        if key not in self._aggregators:
            self._aggregators[key] = CandleAggregator(symbol, timeframe)
        self._symbol_queues[symbol].add(queue)
        logger.debug("Subscribed %s/%s  (total queues for symbol: %d)",
                     symbol, timeframe, len(self._symbol_queues[symbol]))

    def unsubscribe(self, symbol: str, queue: asyncio.Queue) -> None:
        """Remove an SSE client queue."""
        self._symbol_queues[symbol].discard(queue)
        if not self._symbol_queues[symbol]:
            del self._symbol_queues[symbol]
            # Clean up aggregators for this symbol
            for key in [k for k in self._aggregators if k[0] == symbol]:
                del self._aggregators[key]

    def get_status(self, symbol: str) -> Dict[str, Any]:
        """Return data-freshness status for a symbol."""
        last = self._last_tick.get(symbol)
        ltp = self._ltp_cache.get(symbol)
        now = datetime.now(timezone.utc)
        market_status = self._upstox.get_market_status()
        if last is None:
            status = "NO_DATA" if market_status == "OPEN" else "CLOSED"
            is_stale = market_status == "OPEN"
            age_s = None
        else:
            age_s = active_session_age_seconds(last, now)
            tfs = [tf for sym, tf in self._aggregators if sym == symbol] or ["1m"]
            is_stale = market_status == "OPEN" and any(
                age_s > (freshness_limit_seconds("upstox_rest", tf) or STALE_THRESHOLD_S) for tf in tfs
            )
            status = "CLOSED" if market_status == "CLOSED" else "STALE" if is_stale else "LIVE"

        return {
            "symbol": symbol,
            "status": status,
            "is_stale": is_stale,
            "ltp": ltp,
            "last_tick_utc": last.isoformat() if last else None,
            "last_tick_ist": last.astimezone(IST).strftime("%H:%M:%S IST") if last else None,
            "age_seconds": round(age_s, 1) if age_s is not None else None,
            "market_status": market_status,
        }

    def get_global_status(self) -> Dict[str, Any]:
        required = sorted(self._symbol_queues)
        feeds = [self.get_status(symbol) for symbol in required]
        stale = [feed for feed in feeds if feed["is_stale"]]
        return {"required_feed_count": len(feeds), "stale_feed_count": len(stale),
                "feed_stale": bool(stale), "stale_feeds": stale}

    def get_current_candle(self, symbol: str, timeframe: str) -> Optional[Dict[str, Any]]:
        return self._aggregators.get((symbol, timeframe), CandleAggregator(symbol, timeframe)).current_candle

    # ------------------------------------------------------------------
    # Poll loop
    # ------------------------------------------------------------------

    async def _poll_loop(self) -> None:
        """Poll Upstox REST LTP for all subscribed symbols every ~1 second."""
        while self._running:
            if not self._settings.is_upstox_configured:
                await asyncio.sleep(5)
                continue

            market_status = self._upstox.get_market_status()
            if market_status == "CLOSED":
                # Market closed — no point hammering; poll every 30 s to detect open
                await asyncio.sleep(30)
                continue

            symbols = list(self._symbol_queues.keys())
            if not symbols:
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
                continue

            # Fetch all LTPs concurrently
            tasks = {sym: asyncio.create_task(self._fetch_ltp(sym)) for sym in symbols}
            await asyncio.gather(*tasks.values(), return_exceptions=True)

            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    async def _fetch_ltp(self, symbol: str) -> None:
        """Fetch LTP for one symbol and dispatch tick to aggregators + queues."""
        try:
            ikey = registry.get_instrument_key(symbol)
            if not ikey:
                return
            data = await self._upstox.get_ltp(ikey)
            if not data:
                return

            ltp: Optional[float] = None
            cp: Optional[float] = None
            volume: int = 0

            for val in data.values():
                if isinstance(val, dict):
                    ltp = val.get("last_price")
                    cp  = val.get("cp") or val.get("close_price")
                    volume = int(val.get("volume") or 0)
                    if ltp:
                        break

            if ltp is None:
                return

            now_utc = datetime.now(timezone.utc)
            self._ltp_cache[symbol] = ltp
            self._last_tick[symbol] = now_utc
            if cp:
                self._prev_close[symbol] = cp

            change_pct = None
            prev = self._prev_close.get(symbol)
            if prev and prev > 0:
                change_pct = round((ltp - prev) / prev * 100, 3)

            # Dispatch tick to all (symbol, timeframe) aggregators
            for (sym, tf), agg in list(self._aggregators.items()):
                if sym != symbol:
                    continue
                result = agg.tick(ltp, volume, now_utc)
                closed_candle = result.get("closed")
                if closed_candle:
                    from app.data_collection.collector import get_collector
                    get_collector().persist_closed_candle(sym, tf, closed_candle)
                await self._broadcast(symbol, {
                    "event": result["type"],
                    "symbol": symbol,
                    "timeframe": tf,
                    "ltp": ltp,
                    "change_pct": change_pct,
                    "candle": result["candle"],
                    "closed_candle": closed_candle,
                    "utc_ts": now_utc.isoformat(),
                    "ist_ts": now_utc.astimezone(IST).strftime("%H:%M:%S"),
                    "is_stale": False,
                    "market_status": self._upstox.get_market_status(),
                })

        except Exception as e:
            logger.debug("_fetch_ltp error for %s: %s", symbol, e)

    async def _broadcast(self, symbol: str, payload: Dict[str, Any]) -> None:
        """Put a message on every SSE queue listening to this symbol."""
        dead: Set[asyncio.Queue] = set()
        for q in self._symbol_queues.get(symbol, set()):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                dead.add(q)
        for q in dead:
            self._symbol_queues[symbol].discard(q)


# Singleton
_broadcaster: Optional[MarketDataBroadcaster] = None


def get_broadcaster() -> MarketDataBroadcaster:
    global _broadcaster
    if _broadcaster is None:
        _broadcaster = MarketDataBroadcaster()
    return _broadcaster
