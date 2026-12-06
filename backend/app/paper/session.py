"""Persisted virtual option session worker; it has no broker execution interface."""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone, time
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import select, func

from app.database.database import AsyncSessionLocal
from app.database.models import PaperEquityPoint, PaperSession, PaperSessionEvent, PaperSessionTrade
from app.market_data.upstox import get_upstox_client
from app.options.analyzer import options_analyzer
from app.paper.charges import calculate_charges
from app.paper.suggestions import suggest_options

IST = ZoneInfo("Asia/Kolkata")
CONFIG = yaml.safe_load((Path(__file__).resolve().parents[2] / "config.yaml").read_text(encoding="utf-8"))["paper_trading"]
_worker: asyncio.Task | None = None
_lock = asyncio.Lock()
logger = logging.getLogger(__name__)


def _round_tick(value: Decimal, tick: Decimal, rounding=ROUND_CEILING) -> Decimal:
    return (value / tick).to_integral_value(rounding=rounding) * tick


async def _event(db, session_id: str, message: str) -> None:
    db.add(PaperSessionEvent(id=str(uuid.uuid4()), session_id=session_id, message=message))


async def _quote(contract: dict) -> tuple[Decimal | None, datetime | None, dict | None]:
    quotes = await get_upstox_client().get_quotes([contract["instrument_key"]])
    quote = quotes.get(contract["instrument_key"]) or next(iter(quotes.values()), None)
    if not quote or not quote.get("last_trade_time"):
        return None, None, quote
    try:
        stamp = datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000, timezone.utc)
    except (TypeError, ValueError, OSError):
        return None, None, quote
    bids = (quote.get("depth") or {}).get("buy") or []
    bid = Decimal(str(bids[0].get("price", 0))) if bids else None
    return bid, stamp, quote


async def start_session(capital: Decimal, mode: str) -> PaperSession:
    global _worker
    async with _lock:
        async with AsyncSessionLocal() as db:
            active = await db.scalar(select(PaperSession).where(PaperSession.status.in_(["Running", "Stopping"])).limit(1))
            if active:
                raise RuntimeError("A paper session is already running.")
            row = PaperSession(id=str(uuid.uuid4()), status="Running", mode=mode,
                               starting_capital=str(capital), cash=str(capital), stop_requested=False)
            db.add(row)
            await _event(db, row.id, f"Paper session started in {mode} mode with INR {capital}.")
            db.add(PaperEquityPoint(id=str(uuid.uuid4()), session_id=row.id, equity=str(capital), cash=str(capital)))
            await db.commit()
            await db.refresh(row)
        _worker = asyncio.create_task(run_session(row.id))
        return row


async def stop_session() -> PaperSession | None:
    async with AsyncSessionLocal() as db:
        row = await db.scalar(select(PaperSession).where(PaperSession.status.in_(["Running", "Stopping"])).limit(1))
        if not row:
            return await db.scalar(select(PaperSession).order_by(PaperSession.created_at.desc()).limit(1))
        row.stop_requested = True
        row.status = "Stopping"
        await _event(db, row.id, "User requested stop; the virtual position will be closed at the current bid.")
        await db.commit()
        return row


async def restore_session() -> None:
    global _worker
    async with _lock:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(PaperSession).where(PaperSession.status.in_(["Running", "Stopping"])).limit(1))
            if row and (_worker is None or _worker.done()):
                _worker = asyncio.create_task(run_session(row.id))


async def run_session(session_id: str) -> None:
    try:
        await _run_session(session_id)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("Paper session %s worker failed", session_id)
        async with AsyncSessionLocal() as db:
            row = await db.get(PaperSession, session_id)
            if row and row.status in ("Running", "Stopping"):
                row.status, row.halt_reason = "Stopped", "Worker error"
                await _event(db, session_id, f"Session halted after a worker error: {type(exc).__name__}.")
                await db.commit()


async def _run_session(session_id: str) -> None:
    stale_since = None
    while True:
        async with AsyncSessionLocal() as db:
            row = await db.get(PaperSession, session_id)
            if not row or row.status not in ("Running", "Stopping"):
                return
            now = datetime.now(IST)
            client = get_upstox_client()
            active = json.loads(row.active_contract_json) if row.active_contract_json else None
            reason = None
            if row.stop_requested:
                reason = "User stop"
            elif client.get_market_status() != "OPEN":
                reason = "Market closed"
            elif now.time() >= time.fromisoformat(str(CONFIG.get("square_off", "15:15"))):
                reason = "Pre-close square-off"
            elif client.token_expiry_seconds() == 0:
                reason = "Token expired"

            if active:
                bid, stamp, quote = await _quote(active)
                exit_assumed = False
                if stamp and (datetime.now(timezone.utc) - stamp).total_seconds() <= int(CONFIG.get("max_stale_seconds", 120)) and (bid is None or bid <= 0) and quote and quote.get("last_price"):
                    bid = Decimal(str(quote["last_price"]))
                    exit_assumed = True
                if bid is None or stamp is None or (datetime.now(timezone.utc) - stamp).total_seconds() > int(CONFIG.get("max_stale_seconds", 120)):
                    stale_since = stale_since or now
                    if (now - stale_since).total_seconds() > int(CONFIG.get("max_stale_seconds", 120)):
                        reason = "Market data stale"
                    await db.commit()
                    # Keep the position persisted until a timestamped exit quote exists.
                    await asyncio.sleep(1)
                    continue
                else:
                    stale_since = None
                    active["last_bid"] = str(bid)
                    active["last_quote_at"] = stamp.isoformat()
                    tick = Decimal(str(CONFIG.get("minimum_tick_size", "0.05")))
                    slippage = tick * Decimal(str(CONFIG.get("assumed_fill_slippage_ticks", 3) if exit_assumed else CONFIG.get("slippage_ticks", 1)))
                    exit_price = max(Decimal(0), _round_tick(bid - slippage, tick, ROUND_FLOOR))
                    entry = Decimal(active["entry_price"])
                    qty = int(active["quantity"])
                    age_minutes = (now - datetime.fromisoformat(active["opened_at"])).total_seconds() / 60
                    stop = exit_price <= Decimal(active["stop_price"])
                    target = exit_price >= Decimal(active["target_price"])
                    timeout = age_minutes >= int(CONFIG.get("max_holding_minutes", 60))
                    if stop or target or timeout or reason:
                        exchange = active["exchange_key"]
                        exit_costs = calculate_charges(key=exchange, buy_price=Decimal(0), sell_price=exit_price, quantity=qty, executed_orders=1)
                        entry_costs = Decimal(active["entry_charges"])
                        gross = (exit_price - entry) * qty
                        net = gross - entry_costs - exit_costs["total_charges"]
                        row.cash = str(Decimal(row.cash) + exit_price * qty - exit_costs["total_charges"])
                        why = reason or ("Stop loss" if stop else "Target" if target else "Time stop")
                        trade = {**active, "exit_time": now.isoformat(), "exit_price": str(exit_price),
                                 "gross_pnl": str(gross), "charges": str(entry_costs + exit_costs["total_charges"]),
                                 "net_pnl": str(net), "reason_for_exit": why, "running_capital": row.cash,
                                 "assumed_exit": exit_assumed}
                        db.add(PaperSessionTrade(id=str(uuid.uuid4()), session_id=session_id, payload_json=json.dumps(trade)))
                        await _event(db, session_id, f"Virtual exit {trade['contract']} at INR {exit_price}: {why}; net INR {net.quantize(Decimal('.01'))}.")
                        row.active_contract_json = None
                        active = None
                        if reason is None:
                            pnl_today = Decimal(row.cash) - Decimal(row.starting_capital)
                            if pnl_today <= -Decimal(row.starting_capital) * Decimal(str(CONFIG.get("max_daily_loss_pct", 10))) / 100:
                                reason = "Daily loss limit"
                        trades_today = await db.scalar(select(func.count()).select_from(PaperSessionTrade).where(PaperSessionTrade.session_id == session_id)) or 0
                        if trades_today >= int(CONFIG.get("max_trades_per_day", 10)) and reason is None:
                            reason = "Maximum trades per day"
                        if Decimal(row.cash) <= 0 and reason is None:
                            reason = "Capital depleted"

            if reason and not active:
                row.status = "Stopped"
                row.halt_reason = reason
                row.active_contract_json = None
                await _event(db, session_id, f"Session ended: {reason}.")
                db.add(PaperEquityPoint(id=str(uuid.uuid4()), session_id=session_id, equity=row.cash, cash=row.cash))
                await db.commit()
                return

            if not active:
                if now.weekday() >= 5 or not (time(9, 15) <= now.time() < time(15, 30)):
                    row.status, row.halt_reason = "Stopped", "Market closed"
                    await _event(db, session_id, "Session ended: market closed.")
                    await db.commit()
                    return
                recent_trade = await db.scalar(select(PaperSessionTrade).where(PaperSessionTrade.session_id == session_id).order_by(PaperSessionTrade.created_at.desc()).limit(1))
                cooling_down = bool(recent_trade and recent_trade.created_at and
                                    (now - recent_trade.created_at.replace(tzinfo=IST)).total_seconds() < int(CONFIG.get("cooldown_seconds", 60)))
                result = {"candidates": []} if cooling_down else await suggest_options(Decimal(row.cash), research=row.mode == "research")
                previous_trade = json.loads(recent_trade.payload_json) if recent_trade else {}
                blocked_contract = previous_trade.get("contract") if previous_trade.get("reason_for_exit") == "Stop loss" else None
                candidate = next((item for item in result.get("candidates", [])
                                   if (item["gate_passed"] or row.mode == "research")
                                   and f"{item['underlying']} {item['strike']} {item['option_type']}" != blocked_contract), None)
                if not candidate and not cooling_down and result.get("rejected", {}).get("stale", 0):
                    stale_since = stale_since or now
                    if (now - stale_since).total_seconds() > int(CONFIG.get("max_stale_seconds", 120)):
                        reason = "Market data stale"
                elif result.get("candidates"):
                    stale_since = None
                if not candidate and result.get("capital_needed_one_lot") and Decimal(row.cash) < Decimal(str(result["capital_needed_one_lot"])):
                    reason = "Capital below one lot plus charges"
                if reason:
                    row.status, row.halt_reason = "Stopped", reason
                    await _event(db, session_id, f"Session ended: {reason}.")
                    await db.commit()
                    return
                if candidate:
                    tick = Decimal(str(CONFIG.get("minimum_tick_size", "0.05")))
                    _, entry_stamp, entry_quote = await _quote(candidate)
                    entry_assumed = False
                    entry_ask = None
                    if entry_quote:
                        asks = (entry_quote.get("depth") or {}).get("sell") or []
                        entry_ask = Decimal(str(asks[0].get("price", 0))) if asks else None
                        if entry_ask is None or entry_ask <= 0:
                            entry_ask = Decimal(str(entry_quote.get("last_price") or 0))
                            entry_assumed = entry_ask > 0
                    if not entry_stamp or (datetime.now(timezone.utc) - entry_stamp).total_seconds() > int(CONFIG.get("max_stale_seconds", 120)) or not entry_ask:
                        stale_since = stale_since or now
                        await db.commit()
                        await asyncio.sleep(1)
                        continue
                    slippage_ticks = CONFIG.get("assumed_fill_slippage_ticks", 3) if entry_assumed else CONFIG.get("slippage_ticks", 1)
                    entry = _round_tick(entry_ask + tick * Decimal(str(slippage_ticks)), tick)
                    lots = int((Decimal(row.cash) * Decimal(str(CONFIG.get("max_capital_per_trade_pct", 90))) / 100 / (entry * int(candidate["lot_size"]))).to_integral_value(rounding=ROUND_FLOOR))
                    qty = lots * int(candidate["lot_size"])
                    entry_costs = calculate_charges(key="BSE_OPTIONS" if candidate["underlying"] == "SENSEX" else "NSE_OPTIONS", buy_price=entry, sell_price=Decimal(0), quantity=qty, executed_orders=1)
                    debit = entry * qty + entry_costs["total_charges"]
                    if qty and debit <= Decimal(row.cash):
                        opened = now.isoformat()
                        active = {**candidate, "contract": f"{candidate['underlying']} {candidate['strike']} {candidate['option_type']}",
                                  "entry_price": str(entry), "quantity": qty, "opened_at": opened,
                                  "entry_charges": str(entry_costs["total_charges"]),
                                  "stop_price": str(entry * (1 - Decimal(str(CONFIG.get("stop_premium_pct", 15))) / 100)),
                                  "target_price": str(entry * (1 + Decimal(str(CONFIG.get("target_premium_pct", 20))) / 100)),
                                  "exchange_key": "BSE_OPTIONS" if candidate["underlying"] == "SENSEX" else "NSE_OPTIONS",
                                  "assumed_fill": entry_assumed}
                        row.cash = str(Decimal(row.cash) - debit)
                        row.active_contract_json = json.dumps(active)
                        await _event(db, session_id, f"Virtual entry {active['contract']} at INR {entry}, quantity {qty}.")
                elif row.mode == "validated":
                    await _event(db, session_id, "NO_TRADE: waiting for all existing signal gate conditions to pass.")
            if active:
                bid, _, _ = await _quote(active)
                equity = Decimal(row.cash) + (bid or Decimal(0)) * int(active["quantity"])
                row.active_contract_json = json.dumps(active)
            else:
                equity = Decimal(row.cash)
            db.add(PaperEquityPoint(id=str(uuid.uuid4()), session_id=session_id, equity=str(equity), cash=row.cash))
            await db.commit()
        await asyncio.sleep(int(CONFIG.get("recheck_seconds", 30)) if not active else 1)


async def session_status() -> dict:
    async with AsyncSessionLocal() as db:
        now = datetime.now(IST)
        client = get_upstox_client()
        row = await db.scalar(select(PaperSession).order_by(PaperSession.created_at.desc()).limit(1))
        if not row:
            return {"status": "Idle", "market_status": client.get_market_status(), "data_as_of": now.isoformat(),
                    "token_expires_in_seconds": client.token_expiry_seconds()}
        trades = (await db.execute(select(PaperSessionTrade).where(PaperSessionTrade.session_id == row.id).order_by(PaperSessionTrade.created_at))).scalars().all()
        events = (await db.execute(select(PaperSessionEvent).where(PaperSessionEvent.session_id == row.id).order_by(PaperSessionEvent.created_at.desc()).limit(50))).scalars().all()
        curve = (await db.execute(select(PaperEquityPoint).where(PaperEquityPoint.session_id == row.id).order_by(PaperEquityPoint.created_at.desc()).limit(500))).scalars().all()
        trade_data = [json.loads(t.payload_json) for t in trades]
        nets = [Decimal(t.get("net_pnl", "0")) for t in trade_data]
        peak = Decimal(row.starting_capital)
        max_drawdown = Decimal(0)
        for point in reversed(curve):
            equity = Decimal(point.equity)
            peak = max(peak, equity)
            if peak:
                max_drawdown = max(max_drawdown, (peak - equity) / peak * 100)
        active = json.loads(row.active_contract_json) if row.active_contract_json else None
        live_position = None
        if active and active.get("last_bid") is not None:
            bid, entry = Decimal(active["last_bid"]), Decimal(active["entry_price"])
            qty = int(active["quantity"])
            exit_charges = calculate_charges(key=active["exchange_key"], buy_price=Decimal(0), sell_price=bid, quantity=qty, executed_orders=1)
            live_position = {"exit_side_price": str(bid), "gross_pnl": str((bid - entry) * qty),
                             "net_pnl": str((bid - entry) * qty - Decimal(active["entry_charges"]) - exit_charges["total_charges"]),
                             "distance_to_stop": str(bid - Decimal(active["stop_price"])),
                             "distance_to_target": str(Decimal(active["target_price"]) - bid),
                             "quote_timestamp": active.get("last_quote_at")}
        return {"id": row.id, "status": row.status, "mode": row.mode, "starting_capital": row.starting_capital,
                "cash": row.cash, "active_position": active, "live_position": live_position,
                "market_status": client.get_market_status(), "data_as_of": now.isoformat(),
                "token_expires_in_seconds": client.token_expiry_seconds(), "freshness_status": "LIVE quote polled each second while a position is open",
                "stats": {"trades": len(nets), "win_rate_pct": float(sum(n > 0 for n in nets) / len(nets) * 100) if nets else 0,
                          "net_pnl": str(sum(nets, Decimal(0))), "max_drawdown_pct": str(max_drawdown),
                          "worst_trade": str(min(nets)) if nets else "0",
                          "total_charges": str(sum((Decimal(t.get("charges", "0")) for t in trade_data), Decimal(0))),
                          "return_on_starting_capital_pct": str(sum(nets, Decimal(0)) / Decimal(row.starting_capital) * 100)},
                "halt_reason": row.halt_reason, "trades": trade_data,
                "events": [{"message": e.message, "created_at": e.created_at.isoformat() if e.created_at else None} for e in events],
                "equity_curve": [{"equity": p.equity, "cash": p.cash, "created_at": p.created_at.isoformat() if p.created_at else None} for p in reversed(curve)]}
