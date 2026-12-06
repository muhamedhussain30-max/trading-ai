"""
Backtesting API routes.
Historical results are clearly marked as hypothetical.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.backtesting.engine import backtest_engine
from app.database.database import get_db
from app.database.models import BacktestResult
from app.schemas import BacktestRequest

router = APIRouter(prefix="/api/backtest", tags=["backtest"])

BACKTEST_DISCLAIMER = (
    "Historical backtest results are hypothetical and do not guarantee future performance. "
    "Signals and opportunity scores are analytical metrics, not guarantees of profit."
)


@router.post("")
async def run_backtest(
    request: BacktestRequest,
    db: AsyncSession = Depends(get_db),
):
    result = await backtest_engine.run(
        symbol=request.symbol,
        instrument_type=request.instrument_type,
        timeframe=request.timeframe,
        start_date=request.start_date,
        end_date=request.end_date,
        initial_capital=request.initial_capital,
        risk_per_trade=request.risk_per_trade,
        min_confidence=request.min_confidence,
        min_score=request.min_score,
        min_rr=request.min_rr,
    )

    # Persist result summary
    try:
        m = result["metrics"]
        import json
        record = BacktestResult(
            id=result["id"],
            symbol=request.symbol,
            instrument_type=request.instrument_type,
            timeframe=request.timeframe,
            start_date=request.start_date,
            end_date=request.end_date,
            initial_capital=request.initial_capital,
            risk_per_trade=request.risk_per_trade,
            min_confidence=request.min_confidence,
            min_score=request.min_score,
            min_rr=request.min_rr,
            total_setups=m["total_setups"],
            buy_setups=m["buy_setups"],
            sell_setups=m["sell_setups"],
            no_trade_setups=m["no_trade_setups"],
            winning_setups=m["winning_setups"],
            losing_setups=m["losing_setups"],
            win_rate=m["win_rate"],
            avg_return=m["avg_return"],
            profit_factor=m["profit_factor"],
            max_drawdown=m["max_drawdown"],
            sharpe_ratio=m["sharpe_ratio"],
            avg_risk_reward=m["avg_risk_reward"],
            final_capital=m["final_capital"],
            total_return_pct=m["total_return_pct"],
            summary_json=json.dumps(m),
        )
        db.add(record)
        await db.commit()
    except Exception:
        pass

    return {**result, "disclaimer": BACKTEST_DISCLAIMER}


@router.get("/{backtest_id}")
async def get_backtest(
    backtest_id: str,
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import select
    result = await db.execute(
        select(BacktestResult).where(BacktestResult.id == backtest_id)
    )
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(status_code=404, detail="Backtest not found.")
    return {
        "id": record.id,
        "symbol": record.symbol,
        "timeframe": record.timeframe,
        "start_date": record.start_date,
        "end_date": record.end_date,
        "metrics": {
            "total_setups": record.total_setups,
            "buy_setups": record.buy_setups,
            "sell_setups": record.sell_setups,
            "no_trade_setups": record.no_trade_setups,
            "winning_setups": record.winning_setups,
            "losing_setups": record.losing_setups,
            "win_rate": record.win_rate,
            "avg_return": record.avg_return,
            "profit_factor": record.profit_factor,
            "max_drawdown": record.max_drawdown,
            "sharpe_ratio": record.sharpe_ratio,
            "avg_risk_reward": record.avg_risk_reward,
            "initial_capital": record.initial_capital,
            "final_capital": record.final_capital,
            "total_return_pct": record.total_return_pct,
        },
        "disclaimer": BACKTEST_DISCLAIMER,
    }
