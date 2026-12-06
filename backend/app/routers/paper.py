"""
Paper analysis tracking routes.
All results are hypothetical — no real trades are placed.
"""
import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional
import csv
import io
from uuid import UUID

import yaml
import httpx

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database.database import get_db
from app.paper.tracker import PAPER_DISCLAIMER, paper_tracker
from app.schemas import ChargeEstimateRequest, PaperStartRequest, PaperSuggestRequest, PaperTradeCreate
from app.paper.charges import break_even_exit, calculate_charges
from app.paper.suggestions import suggest_options
from app.paper.session import session_status, start_session, stop_session
from app.database.models import PaperEquityPoint, PaperSession, PaperSessionTrade

router = APIRouter(prefix="/api/paper", tags=["paper"])

_CONFIG = yaml.safe_load((Path(__file__).resolve().parents[2] / "config.yaml").read_text(encoding="utf-8"))
_PAPER_CONFIG = _CONFIG.get("paper_trading", {})


@router.post("/suggest")
async def suggest(data: PaperSuggestRequest):
    capital = data.capital.quantize(Decimal("0.01"))
    if not Decimal(str(_PAPER_CONFIG.get("capital_min_inr", 1000))) <= capital <= Decimal(str(_PAPER_CONFIG.get("capital_max_inr", 10000000))):
        raise HTTPException(status_code=422, detail="Capital must be within the configured INR limits.")
    try:
        async with asyncio.timeout(75):
            return await suggest_options(capital, data.underlying.strip().upper(), data.research_mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            raise HTTPException(status_code=429, detail="Upstox rate limit reached. Wait briefly, then retry.") from exc
        raise HTTPException(status_code=503, detail="Upstox could not provide option data. Retry shortly.") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="Option scan timed out waiting for live Upstox data. Retry shortly.") from exc


@router.get("/settings")
async def paper_settings():
    return {key: _PAPER_CONFIG[key] for key in ("capital_min_inr", "capital_max_inr", "max_stale_seconds")}


@router.post("/start", status_code=202)
async def start(data: PaperStartRequest):
    capital = data.capital.quantize(Decimal("0.01"))
    if not Decimal(str(_PAPER_CONFIG.get("capital_min_inr", 1000))) <= capital <= Decimal(str(_PAPER_CONFIG.get("capital_max_inr", 10000000))):
        raise HTTPException(status_code=422, detail="Capital must be within the configured INR limits.")
    try:
        row = await start_session(capital, data.mode)
        return {"id": row.id, "status": row.status, "mode": row.mode, "starting_capital": row.starting_capital}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/stop", status_code=202)
async def stop():
    row = await stop_session()
    return {"status": row.status if row else "Idle", "stop_requested": bool(row and row.stop_requested)}


@router.get("/status")
async def status():
    return await session_status()


@router.get("/sessions")
async def sessions(limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(PaperSession).order_by(PaperSession.created_at.desc()).limit(limit))).scalars().all()
    return {"sessions": [{"id": row.id, "created_at": row.created_at, "status": row.status, "mode": row.mode,
                           "starting_capital": row.starting_capital, "cash": row.cash, "halt_reason": row.halt_reason} for row in rows]}


@router.get("/export.csv")
async def export_session(session_id: UUID = Query(...), db: AsyncSession = Depends(get_db)):
    session_id = str(session_id)
    trades = (await db.execute(select(PaperSessionTrade).where(PaperSessionTrade.session_id == session_id))).scalars().all()
    curve = (await db.execute(select(PaperEquityPoint).where(PaperEquityPoint.session_id == session_id))).scalars().all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["record_type", "created_at", "payload_or_equity", "cash"])
    import json
    for trade in trades:
        writer.writerow(["trade", trade.created_at.isoformat() if trade.created_at else "", trade.payload_json, ""])
    for point in curve:
        writer.writerow(["equity", point.created_at.isoformat() if point.created_at else "", point.equity, point.cash])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename=paper-session-{session_id}.csv"})


@router.post("/charges")
async def estimate_charges(data: ChargeEstimateRequest):
    try:
        instrument = data.instrument.strip().upper()
        if data.segment.endswith("OPTIONS"):
            from app.market_data.instruments import OPTION_ELIGIBLE
            if instrument not in OPTION_ELIGIBLE:
                raise ValueError("Unsupported option instrument.")
            lot = int(_CONFIG.get("options_model", {}).get("lot_sizes", {}).get(instrument, 0))
            if not lot or data.quantity % lot:
                raise ValueError(f"Quantity must be a whole number of configured {instrument} lots ({lot}).")
        result = calculate_charges(key=data.segment, buy_price=data.buy_price, sell_price=data.sell_price,
                                   quantity=data.quantity, executed_orders=data.executed_orders,
                                   trade_date=data.trade_date or date.today(), exercised_intrinsic=data.exercised_intrinsic)
        result["break_even_exit_price"] = break_even_exit(key=data.segment, buy_price=data.buy_price,
                                                           quantity=data.quantity, executed_orders=data.executed_orders,
                                                           trade_date=data.trade_date or date.today())
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

DISCLAIMER_NOTE = "⚠️ HYPOTHETICAL / PAPER — NO REAL TRADE EXECUTED"


@router.post("")
async def create_paper_trade(
    data: PaperTradeCreate,
    db: AsyncSession = Depends(get_db),
):
    trade = await paper_tracker.create(db, data.model_dump())
    return {
        "trade": trade,
        "disclaimer": PAPER_DISCLAIMER,
        "note": DISCLAIMER_NOTE,
    }


@router.get("")
async def list_paper_trades(
    page: int = Query(1, ge=1),
    page_size: int = Query(20),
    db: AsyncSession = Depends(get_db),
):
    trades, total = await paper_tracker.list_all(db, page, page_size)
    return {
        "trades": [
            {
                "id": t.id,
                "created_at": t.created_at,
                "symbol": t.symbol,
                "instrument_type": t.instrument_type,
                "expiry": t.expiry,
                "strike": t.strike,
                "option_type": t.option_type,
                "direction": t.direction,
                "entry_price": t.entry_price,
                "stop_loss": t.stop_loss,
                "target1": t.target1,
                "target2": t.target2,
                "risk_reward": t.risk_reward,
                "current_price": t.current_price,
                "pnl": t.pnl,
                "pnl_pct": t.pnl_pct,
                "status": t.status,
                "status_label": paper_tracker.format_status(t),
                "closed_at": t.closed_at,
                "close_price": t.close_price,
                "notes": t.notes,
            }
            for t in trades
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "disclaimer": PAPER_DISCLAIMER,
    }


@router.patch("/{trade_id}/price")
async def update_price(
    trade_id: str,
    current_price: float = Query(...),
    db: AsyncSession = Depends(get_db),
):
    trade = await paper_tracker.update_price(db, trade_id, current_price)
    if not trade:
        raise HTTPException(status_code=404, detail="Paper trade not found.")
    return {
        "trade": trade,
        "status_label": paper_tracker.format_status(trade),
        "disclaimer": PAPER_DISCLAIMER,
    }


@router.patch("/{trade_id}/close")
async def close_paper_trade(
    trade_id: str,
    close_price: float = Query(...),
    db: AsyncSession = Depends(get_db),
):
    trade = await paper_tracker.close(db, trade_id, close_price)
    if not trade:
        raise HTTPException(status_code=404, detail="Paper trade not found.")
    return {
        "trade": trade,
        "status_label": paper_tracker.format_status(trade),
        "disclaimer": PAPER_DISCLAIMER,
    }
