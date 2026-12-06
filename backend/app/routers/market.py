"""
Market data API routes — READ-ONLY, LIVE DATA ONLY.
No order-related endpoints. No demo/synthetic data fallbacks.
All endpoints return 503 with a clear message if live data is unavailable.
"""
import logging
import json
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
import pandas as pd

logger = logging.getLogger(__name__)

from app.ai.groq_analyzer import groq_analyzer
from app.data_collection.collector import get_collector
from app.database.database import get_db
from app.database.models import SignalRecord
from app.indicators.technical import calculate_all_indicators
from app.market_data.instruments import SCAN_UNIVERSE, registry
from app.market_data.parser import candles_to_dataframe
from app.market_data.upstox import get_upstox_client
from app.ranking.opportunity_ranker import mtf_analyser, opportunity_ranker
from app.regime.detector import regime_detector
from app.signals.signal_engine import signal_engine

router = APIRouter(prefix="/api", tags=["market"])

DATA_UNAVAILABLE = "Live market data unavailable. Ensure Upstox access token is configured and valid."


def _require_upstox():
    """Raise 503 if Upstox is not configured."""
    from app.config import get_settings
    if not get_settings().is_upstox_configured:
        raise HTTPException(
            status_code=503,
            detail="Upstox access token not configured. Add UPSTOX_ACCESS_TOKEN to your .env file.",
        )


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

@router.get("/health")
async def health():
    from datetime import datetime, timezone
    from app.config import get_settings
    settings = get_settings()
    upstox = get_upstox_client()
    return {
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "upstox_configured": settings.is_upstox_configured,
        "token_expires_in_seconds": upstox.token_expiry_seconds(),
        "groq_configured": settings.is_groq_configured,
        "gemini_configured": settings.is_gemini_configured,
        "market_status": upstox.get_market_status(),
        "version": "1.0.0",
        "data_source": "live" if settings.is_upstox_configured else "unavailable",
        "disclaimer": (
            "ANALYSIS ONLY — NO AUTOMATED TRADING. "
            "This application generates market analysis signals only. "
            "It does not place, modify, or cancel trades."
        ),
    }


@router.get("/models/status/{symbol}")
async def model_status(symbol: str, timeframe: str = Query("1d")):
    from app.training.service import get_training_status
    from app.models.xgboost_model import model_registry
    from app.data_collection.collector import get_collector
    sym = symbol.upper()
    predictor_available = model_registry.is_available_for(sym, timeframe)
    collection = get_collector().get_status(sym, timeframe)
    return {**get_training_status(sym, timeframe), "model_available": predictor_available,
            "collection": collection}


# ---------------------------------------------------------------------------
# Market overview
# ---------------------------------------------------------------------------

@router.get("/market/overview")
async def market_overview():
    from datetime import datetime, timezone
    from app.config import get_settings
    settings = get_settings()
    upstox = get_upstox_client()

    indices = ["NIFTY", "BANKNIFTY", "FINNIFTY"]
    result = []

    for sym in indices:
        item: Dict[str, Any] = {
            "symbol": sym,
            "name": (registry.get(sym) or {}).get("name", sym),
            "data_source": "unavailable",
        }
        if settings.is_upstox_configured:
            try:
                ikey = registry.get_instrument_key(sym)
                if ikey:
                    ltp_data = await upstox.get_ltp(ikey)
                    if ltp_data:
                        for k, v in ltp_data.items():
                            if isinstance(v, dict):
                                ltp = v.get("last_price")
                                cp  = v.get("cp") or v.get("close_price")
                                if ltp:
                                    item["ltp"] = ltp
                                    item["data_source"] = "live"
                                    if cp and cp > 0:
                                        item["change_pct"] = round((ltp - cp) / cp * 100, 2)
                                    break

                    candles = await upstox.get_historical_candles(
                        ikey, "1d", from_date=date.today() - timedelta(days=365)
                    )
                    if candles and len(candles) >= 50:
                        from app.market_data.parser import candles_to_dataframe
                        df = candles_to_dataframe(candles)
                        ind = calculate_all_indicators(df)
                        from app.indicators.technical import derive_trend
                        item["trend"] = derive_trend(ind)
                        regime_info = regime_detector.detect(df)
                        item["regime"] = regime_info.get("regime", "SIDEWAYS")
            except Exception as e:
                logger.warning("Market overview error for %s: %s", sym, e)

        result.append(item)

    return {
        "indices": result,
        "market_status": upstox.get_market_status(),
        "data_source": "live" if settings.is_upstox_configured else "unavailable",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "disclaimer": "Analysis only — no automated trading.",
    }


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

@router.get("/search")
async def search(q: str = Query(..., min_length=1)):
    results = registry.search(q, limit=10)
    return {
        "query": q,
        "results": [
            {
                "symbol": r["symbol"],
                "name": r["name"],
                "exchange": r.get("exchange", "NSE"),
                "instrument_type": r.get("type", "STOCK"),
                "instrument_key": r.get("instrument_key"),
            }
            for r in results
        ],
    }


# ---------------------------------------------------------------------------
# Instrument detail
# ---------------------------------------------------------------------------

@router.get("/instrument/{symbol}")
async def instrument_detail(symbol: str):
    meta = registry.get(symbol.upper())
    if not meta:
        raise HTTPException(status_code=404, detail=f"Instrument '{symbol}' not found.")
    return {**meta, "option_eligible": registry.is_option_eligible(symbol.upper())}


# ---------------------------------------------------------------------------
# Candles  (live only)
# ---------------------------------------------------------------------------

@router.get("/candles/{symbol}")
async def get_candles(
    symbol: str,
    timeframe: str = Query("1d"),
    days: int = Query(365, ge=1, le=1095),
):
    _require_upstox()
    upstox = get_upstox_client()
    sym = symbol.upper()
    ikey = registry.get_instrument_key(sym)
    if not ikey:
        raise HTTPException(status_code=404, detail=f"Instrument not found: {sym}")

    # Instrument selection automatically persists available history. Collection
    # failures are recorded by the collector; live response handling stays intact.
    collection = await get_collector().ensure_data(sym, timeframe)

    stored = get_collector().get_stored_dataframe(sym, timeframe)
    candles = []
    if not stored.empty:
        cutoff = pd.Timestamp(date.today() - timedelta(days=days), tz="UTC")
        timestamps = pd.to_datetime(stored["timestamp"], utc=True)
        stored = stored[timestamps >= cutoff]
        candles = stored.assign(timestamp=pd.to_datetime(stored["timestamp"], utc=True).map(lambda ts: ts.isoformat())).to_dict("records")
    if not candles:
        candles = await upstox.get_historical_candles(
            ikey, timeframe, from_date=date.today() - timedelta(days=days)
        )
    if not candles:
        raise HTTPException(
            status_code=503,
            detail=f"No live candle data returned for {sym}. Market may be closed or token expired.",
        )
    return {"symbol": sym, "timeframe": timeframe, "candles": candles, "data_source": "live", "collection": collection}


# ---------------------------------------------------------------------------
# Indicators  (live only)
# ---------------------------------------------------------------------------

@router.get("/indicators/{symbol}")
async def get_indicators(
    symbol: str,
    timeframe: str = Query("1d"),
):
    _require_upstox()
    upstox = get_upstox_client()
    sym = symbol.upper()
    ikey = registry.get_instrument_key(sym)
    if not ikey:
        raise HTTPException(status_code=404, detail=f"Instrument not found: {sym}")

    await get_collector().ensure_data(sym, timeframe)

    candles = await upstox.get_historical_candles(
        ikey, timeframe, from_date=date.today() - timedelta(days=365)
    )
    if not candles:
        raise HTTPException(status_code=503, detail=DATA_UNAVAILABLE)

    df = candles_to_dataframe(candles)
    ind = calculate_all_indicators(df)
    return {"symbol": sym, "timeframe": timeframe, "indicators": ind, "data_source": "live"}


# ---------------------------------------------------------------------------
# Regime  (live only)
# ---------------------------------------------------------------------------

@router.get("/regime/{symbol}")
async def get_regime(symbol: str, timeframe: str = Query("1d")):
    _require_upstox()
    upstox = get_upstox_client()
    sym = symbol.upper()
    ikey = registry.get_instrument_key(sym)
    if not ikey:
        raise HTTPException(status_code=404, detail=f"Instrument not found: {sym}")

    candles = await upstox.get_historical_candles(
        ikey, timeframe, from_date=date.today() - timedelta(days=365)
    )
    if not candles:
        raise HTTPException(status_code=503, detail=DATA_UNAVAILABLE)

    df = candles_to_dataframe(candles)
    info = regime_detector.detect(df)
    return {"symbol": sym, "data_source": "live", **info}


# ---------------------------------------------------------------------------
# Signal  (live only)
# ---------------------------------------------------------------------------

@router.get("/signal/{symbol}")
async def get_signal(
    symbol: str,
    timeframe: str = Query("1d"),
    include_ai: bool = Query(False),
    db: AsyncSession = Depends(get_db),
):
    _require_upstox()
    upstox = get_upstox_client()
    sym = symbol.upper()
    ikey = registry.get_instrument_key(sym)
    if not ikey:
        raise HTTPException(status_code=404, detail=f"Instrument not found: {sym}")

    await get_collector().ensure_data(sym, timeframe)

    candles = await upstox.get_historical_candles(
        ikey, timeframe, from_date=date.today() - timedelta(days=365)
    )
    if not candles:
        raise HTTPException(status_code=503, detail=DATA_UNAVAILABLE)

    df = candles_to_dataframe(candles)
    instrument_type = registry.get_type(sym) or "STOCK"
    result = signal_engine.generate_signal(sym, df, instrument_type, timeframe)

    ai_analysis = None
    if include_ai:
        ai_analysis = await groq_analyzer.analyse(
            result, result.get("reasons"), result.get("risks")
        )

    # Persist signal record
    try:
        rl = result.get("risk_levels") or {}
        ml = result.get("ml_prediction") or {}
        record = SignalRecord(
            symbol=sym,
            instrument_type=instrument_type,
            timeframe=timeframe,
            price=(result.get("indicators") or {}).get("ltp") or 0,
            signal=result["signal"],
            confidence=result["confidence"],
            opportunity_score=result["opportunity_score"],
            entry=rl.get("entry"),
            stop_loss=rl.get("stop_loss"),
            target1=rl.get("target1"),
            target2=rl.get("target2"),
            risk_reward=rl.get("risk_reward_ratio"),
            xgboost_up_prob=ml.get("up_probability"),
            xgboost_down_prob=ml.get("down_probability"),
            xgboost_neutral_prob=ml.get("neutral_probability"),
            market_regime=result.get("regime"),
            reason="; ".join(result.get("reasons", [])[:3]),
            inputs_json=json.dumps({"indicators": result.get("indicators"),
                                    "ml_prediction": result.get("ml_prediction"),
                                    "risk_levels": result.get("risk_levels"),
                                    "failed_conditions": result.get("failed_conditions", [])}, default=str),
            model_id=result.get("model_id"), model_version=result.get("model_version"),
            data_as_of=result.get("data_as_of"), validation_status=result.get("validation_status", "UNVALIDATED - research only"),
            sample_size=result.get("sample_size", len(df)),
        )
        db.add(record)
        await db.commit()
    except Exception:
        pass

    return {**result, "data_source": "live", "ai_analysis": ai_analysis}


# ---------------------------------------------------------------------------
# Opportunities scanner  (live only)
# ---------------------------------------------------------------------------

@router.get("/opportunities")
async def get_opportunities(
    top_n: int = Query(5, ge=1, le=20),
    timeframe: str = Query("1d"),
    signal_filter: Optional[str] = Query(None),
    trend_filter: Optional[str] = Query(None),
    instrument_type: Optional[str] = Query(None),
    min_confidence: Optional[float] = Query(None),
    min_score: Optional[float] = Query(None),
):
    _require_upstox()
    filters: Dict[str, Any] = {}
    if signal_filter:
        filters["signal"] = signal_filter.upper()
    if trend_filter:
        filters["trend"] = trend_filter.upper()
    if instrument_type:
        filters["instrument_type"] = instrument_type.upper()
    if min_confidence:
        filters["min_confidence"] = min_confidence
    if min_score:
        filters["min_score"] = min_score

    result = await opportunity_ranker.scan(top_n=top_n, timeframe=timeframe, filters=filters)
    return result


# ---------------------------------------------------------------------------
# Multi-timeframe  (live only)
# ---------------------------------------------------------------------------

@router.get("/mtf/{symbol}")
async def multi_timeframe(symbol: str):
    _require_upstox()
    return await mtf_analyser.analyse(symbol.upper())


# ---------------------------------------------------------------------------
# Signal history
# ---------------------------------------------------------------------------

@router.get("/signals/history")
async def signal_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    symbol: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import select, desc
    query = select(SignalRecord).order_by(desc(SignalRecord.timestamp))
    if symbol:
        query = query.where(SignalRecord.symbol == symbol.upper())

    result = await db.execute(query)
    all_records = list(result.scalars().all())
    total = len(all_records)
    offset = (page - 1) * page_size
    paged = all_records[offset: offset + page_size]

    return {
        "signals": [
            {
                "id": r.id,
                "timestamp": r.timestamp,
                "symbol": r.symbol,
                "instrument_type": r.instrument_type,
                "expiry": r.expiry,
                "strike": r.strike,
                "option_type": r.option_type,
                "timeframe": r.timeframe,
                "price": r.price,
                "signal": r.signal,
                "confidence": r.confidence,
                "opportunity_score": r.opportunity_score,
                "entry": r.entry,
                "stop_loss": r.stop_loss,
                "target1": r.target1,
                "target2": r.target2,
                "risk_reward": r.risk_reward,
                "market_regime": r.market_regime,
                "reason": r.reason,
                "status": r.status,
            }
            for r in paged
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
