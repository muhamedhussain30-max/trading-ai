"""
Paper analysis tracker.
Tracks hypothetical signal outcomes WITHOUT placing any real trades.
All results are clearly labeled HYPOTHETICAL / PAPER.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import PaperTrade

logger = logging.getLogger(__name__)

PAPER_DISCLAIMER = (
    "⚠️ HYPOTHETICAL / PAPER RESULT — NO REAL TRADE WAS EXECUTED. "
    "These results track signal performance analytically. "
    "Past hypothetical performance does not guarantee future results."
)


class PaperTracker:
    """CRUD operations for paper analysis trades."""

    async def create(self, db: AsyncSession, data: Dict) -> PaperTrade:
        trade = PaperTrade(
            id=str(uuid.uuid4()),
            signal_id=data.get("signal_id"),
            symbol=data["symbol"],
            instrument_type=data["instrument_type"],
            expiry=data.get("expiry"),
            strike=data.get("strike"),
            option_type=data.get("option_type"),
            direction=data["direction"],
            entry_price=data["entry_price"],
            stop_loss=data["stop_loss"],
            target1=data["target1"],
            target2=data.get("target2"),
            risk_reward=data["risk_reward"],
            notes=data.get("notes"),
            status="OPEN",
        )
        db.add(trade)
        await db.commit()
        await db.refresh(trade)
        logger.info("Paper trade created: %s %s", trade.symbol, trade.direction)
        return trade

    async def update_price(
        self,
        db: AsyncSession,
        trade_id: str,
        current_price: float,
    ) -> Optional[PaperTrade]:
        """Update the current price and check if target/SL has been hit."""
        result = await db.execute(select(PaperTrade).where(PaperTrade.id == trade_id))
        trade = result.scalar_one_or_none()
        if not trade or trade.status != "OPEN":
            return trade

        trade.current_price = current_price
        pnl = (
            (current_price - trade.entry_price)
            if trade.direction == "BUY"
            else (trade.entry_price - current_price)
        )
        trade.pnl = round(pnl, 2)
        trade.pnl_pct = round(pnl / trade.entry_price * 100, 3) if trade.entry_price else 0.0

        # Check target/SL — evaluate the better target (target2) first so it
        # is not masked by the target1 condition when both are breached.
        if trade.direction == "BUY":
            if trade.target2 and current_price >= trade.target2:
                trade.status = "TARGET2_HIT"
            elif current_price >= trade.target1:
                trade.status = "TARGET1_HIT"
            elif current_price <= trade.stop_loss:
                trade.status = "SL_HIT"
        elif trade.direction == "SELL":
            if trade.target2 and current_price <= trade.target2:
                trade.status = "TARGET2_HIT"
            elif current_price <= trade.target1:
                trade.status = "TARGET1_HIT"
            elif current_price >= trade.stop_loss:
                trade.status = "SL_HIT"

        if trade.status != "OPEN":
            trade.closed_at = datetime.now(timezone.utc)
            trade.close_price = current_price

        await db.commit()
        await db.refresh(trade)
        return trade

    async def close(
        self,
        db: AsyncSession,
        trade_id: str,
        close_price: float,
        status: str = "CLOSED",
    ) -> Optional[PaperTrade]:
        result = await db.execute(select(PaperTrade).where(PaperTrade.id == trade_id))
        trade = result.scalar_one_or_none()
        if not trade:
            return None

        trade.close_price = close_price
        trade.status = status
        trade.closed_at = datetime.now(timezone.utc)
        pnl = (
            (close_price - trade.entry_price)
            if trade.direction == "BUY"
            else (trade.entry_price - close_price)
        )
        trade.pnl = round(pnl, 2)
        trade.pnl_pct = round(pnl / trade.entry_price * 100, 3) if trade.entry_price else 0.0

        await db.commit()
        await db.refresh(trade)
        return trade

    async def list_open(self, db: AsyncSession) -> List[PaperTrade]:
        result = await db.execute(select(PaperTrade).where(PaperTrade.status == "OPEN"))
        return list(result.scalars().all())

    async def list_all(
        self,
        db: AsyncSession,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[List[PaperTrade], int]:
        count_result = await db.execute(select(PaperTrade))
        all_records = list(count_result.scalars().all())
        total = len(all_records)
        offset = (page - 1) * page_size
        paged = all_records[offset: offset + page_size]
        return paged, total

    async def get(self, db: AsyncSession, trade_id: str) -> Optional[PaperTrade]:
        result = await db.execute(select(PaperTrade).where(PaperTrade.id == trade_id))
        return result.scalar_one_or_none()

    def format_status(self, trade: PaperTrade) -> str:
        """Return a human-readable status with paper disclaimer."""
        status_map = {
            "OPEN": "OPEN (Hypothetical)",
            "TARGET1_HIT": "✅ TARGET 1 HIT — HYPOTHETICAL",
            "TARGET2_HIT": "✅ TARGET 2 HIT — HYPOTHETICAL",
            "SL_HIT": "❌ STOP LOSS HIT — HYPOTHETICAL",
            "CLOSED": "CLOSED — HYPOTHETICAL",
        }
        return status_map.get(trade.status, trade.status)


# Singleton
paper_tracker = PaperTracker()
