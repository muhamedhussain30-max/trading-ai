"""
SSE (Server-Sent Events) streaming endpoint for live market data.

Provides:
  GET /api/stream/{symbol}?timeframe=5m
    → streams live price ticks and candle updates to the frontend
    → events are newline-delimited JSON over text/event-stream

  GET /api/market/status?symbol=NIFTY
    → returns data-freshness status (LIVE | STALE | NO_DATA)

  GET /api/candles/intraday/{symbol}?timeframe=5m
    → returns recent intraday candles (last session or current session)

ANALYSIS ONLY — no order execution.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, timedelta
from typing import AsyncGenerator, Optional

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from app.config import get_settings
from app.market_data.broadcaster import INTERVAL_SECONDS, get_broadcaster
from app.market_data.instruments import registry
from app.market_data.parser import candles_to_dataframe
from app.market_data.upstox import get_upstox_client

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["stream"])

SSE_KEEPALIVE_S = 15       # send a keepalive comment every N seconds
SSE_QUEUE_MAXSIZE = 100    # drop oldest if client can't keep up


# ---------------------------------------------------------------------------
# SSE helpers
# ---------------------------------------------------------------------------

def _sse(event_type: str, data: dict) -> str:
    """Format a single SSE frame."""
    payload = json.dumps(data, default=str)
    return f"event: {event_type}\ndata: {payload}\n\n"


async def _event_generator(
    symbol: str,
    timeframe: str,
    queue: asyncio.Queue,
) -> AsyncGenerator[str, None]:
    """Yield SSE frames from the broadcast queue with keepalive pings."""
    broadcaster = get_broadcaster()
    broadcaster.subscribe(symbol, timeframe, queue)
    try:
        while True:
            try:
                payload = await asyncio.wait_for(queue.get(), timeout=SSE_KEEPALIVE_S)
                yield _sse(payload.get("event", "tick"), payload)
            except asyncio.TimeoutError:
                # keepalive comment to prevent proxy/client timeouts
                yield ": keepalive\n\n"
    except asyncio.CancelledError:
        pass
    finally:
        broadcaster.unsubscribe(symbol, queue)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/stream/{symbol}")
async def stream_symbol(
    symbol: str,
    timeframe: str = Query("5m", description="Candle timeframe e.g. 1m 5m 15m 1h"),
):
    """
    SSE stream of live price ticks and candle events for one instrument.
    Requires a valid, known instrument symbol.

    Events emitted:
      - 'tick'       : simple LTP update, no candle change
      - 'update'     : current candle high/low/close updated
      - 'new_candle' : previous candle finalised, new one opened
      - 'status'     : market-open / stale-data / connection state

    Connect via EventSource on the frontend.
    """
    from fastapi import HTTPException
    _require_upstox()
    sym = symbol.upper()
    # Reject unknown symbols before starting the market-data stream.
    if not registry.get(sym):
        raise HTTPException(status_code=404, detail=f"Unknown instrument: {sym}. Use /api/search to find valid symbols.")

    queue: asyncio.Queue = asyncio.Queue(maxsize=SSE_QUEUE_MAXSIZE)

    return StreamingResponse(
        _event_generator(sym, timeframe, queue),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/market/status")
async def market_status(symbol: Optional[str] = Query(None)):
    """
    Return live data-freshness status for one symbol (or global status).
    Frontend uses this to show LIVE / STALE / DISCONNECTED indicators.
    """
    from app.market_data.upstox import get_upstox_client
    upstox = get_upstox_client()
    base = {
        "market_status": upstox.get_market_status(),
        "upstox_configured": get_settings().is_upstox_configured,
        "token_expires_in_seconds": upstox.token_expiry_seconds(),
        **get_broadcaster().get_global_status(),
    }
    if symbol:
        broadcaster = get_broadcaster()
        base["symbol_status"] = broadcaster.get_status(symbol.upper())
    return base


@router.get("/candles/intraday/{symbol}")
async def get_intraday_candles(
    symbol: str,
    timeframe: str = Query("5m"),
    days: int = Query(1, ge=1, le=7),
):
    """
    Return recent intraday candles (suitable for live chart initialisation).
    Uses V3 intraday endpoint, falls back to V2.
    """
    _require_upstox()
    upstox = get_upstox_client()
    sym = symbol.upper()
    ikey = registry.get_instrument_key(sym)
    if not ikey:
        from fastapi import HTTPException
        raise HTTPException(404, detail=f"Instrument not found: {sym}")

    candles = await upstox.get_historical_candles(
        ikey,
        timeframe,
        from_date=date.today() - timedelta(days=days),
    )
    if not candles:
        from fastapi import HTTPException
        raise HTTPException(
            503,
            detail=f"No intraday candle data returned for {sym} ({timeframe}). "
                   "Market may be closed or the token does not support intraday history.",
        )
    return {
        "symbol": sym,
        "timeframe": timeframe,
        "candles": candles,
        "data_source": "live",
        "candle_interval_seconds": INTERVAL_SECONDS.get(timeframe, 60),
    }


def _require_upstox():
    from fastapi import HTTPException
    if not get_settings().is_upstox_configured:
        raise HTTPException(
            503,
            detail="Upstox access token not configured. Add UPSTOX_ACCESS_TOKEN to backend/.env",
        )
