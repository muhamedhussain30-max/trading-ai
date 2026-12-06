"""
Backtesting engine.

SAFETY RULES:
  • No look-ahead bias — signals use only data available at candle close time.
  • No future candle information used for entries or exits.
  • Historical results clearly labeled as hypothetical.
  • Realistic fill assumptions (next candle open), slippage, and brokerage costs.
"""
from __future__ import annotations

import logging
import math
import uuid
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.indicators.technical import calculate_all_indicators, derive_trend
from app.market_data.parser import candles_to_dataframe
from app.regime.detector import regime_detector
from app.risk.risk_manager import calculate_risk_levels
from app.signals.signal_engine import NO_TRADE, BUY, SELL, signal_engine

logger = logging.getLogger(__name__)

BROKERAGE_PCT = 0.0003   # 0.03% per side
SLIPPAGE_PCT  = 0.0002   # 0.02% per side
STT_PCT       = 0.001    # 0.1% on sell side (equity delivery)


class BacktestEngine:
    """
    Walk-forward backtester.
    Replays the signal engine on historical candles without accessing future data.
    """

    async def run(
        self,
        symbol: str,
        instrument_type: str,
        timeframe: str,
        start_date: str,
        end_date: str,
        initial_capital: float,
        risk_per_trade: float,
        min_confidence: float,
        min_score: float,
        min_rr: float,
    ) -> Dict[str, Any]:
        """
        Execute backtest and return metrics + trade log + equity curve.
        """
        # Load historical data
        df = await self._load_data(symbol, timeframe, start_date, end_date)
        if df is None or len(df) < 100:
            return self._empty_result(symbol, timeframe, start_date, end_date, initial_capital)

        # Filter to date range — handle tz-aware Upstox timestamps
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        df = df.sort_values("timestamp").reset_index(drop=True)

        start = pd.Timestamp(start_date)
        end   = pd.Timestamp(end_date)

        # If timestamps are tz-aware, localise start/end to match
        if df["timestamp"].dt.tz is not None:
            from zoneinfo import ZoneInfo
            tz_str = str(df["timestamp"].dt.tz)
            try:
                tz = ZoneInfo(tz_str)
            except Exception:
                tz = ZoneInfo("Asia/Kolkata")
            start = start.tz_localize(tz) if start.tzinfo is None else start.tz_convert(tz)
            end   = end.tz_localize(tz)   if end.tzinfo   is None else end.tz_convert(tz)

        df = df[(df["timestamp"] >= start) & (df["timestamp"] <= end)].reset_index(drop=True)

        if len(df) < 60:
            return self._empty_result(symbol, timeframe, start_date, end_date, initial_capital)

        # Walk-forward simulation
        capital = initial_capital
        equity_curve = [{"date": str(df["timestamp"].iloc[0].date()), "capital": capital}]
        trade_log = []
        open_trade: Optional[Dict] = None

        # Minimum warmup before first signal
        warmup = 50

        for i in range(warmup, len(df) - 1):
            current_candle = df.iloc[i]
            next_open = df.iloc[i + 1]["open"]
            current_price = current_candle["close"]

            # Check if open trade should be closed
            if open_trade:
                if open_trade["direction"] == BUY:
                    if current_candle["low"] <= open_trade["stop_loss"]:
                        close_price = open_trade["stop_loss"] * (1 - SLIPPAGE_PCT)
                        open_trade = self._close_trade(
                            open_trade, close_price, "SL_HIT", current_candle["timestamp"]
                        )
                        capital += open_trade["pnl"]
                        trade_log.append(open_trade)
                        open_trade = None
                    elif current_candle["high"] >= open_trade["target1"]:
                        close_price = open_trade["target1"] * (1 - SLIPPAGE_PCT)
                        open_trade = self._close_trade(
                            open_trade, close_price, "TARGET_HIT", current_candle["timestamp"]
                        )
                        capital += open_trade["pnl"]
                        trade_log.append(open_trade)
                        open_trade = None

                elif open_trade["direction"] == SELL:
                    if current_candle["high"] >= open_trade["stop_loss"]:
                        close_price = open_trade["stop_loss"] * (1 + SLIPPAGE_PCT)
                        open_trade = self._close_trade(
                            open_trade, close_price, "SL_HIT", current_candle["timestamp"]
                        )
                        capital += open_trade["pnl"]
                        trade_log.append(open_trade)
                        open_trade = None
                    elif current_candle["low"] <= open_trade["target1"]:
                        close_price = open_trade["target1"] * (1 + SLIPPAGE_PCT)
                        open_trade = self._close_trade(
                            open_trade, close_price, "TARGET_HIT", current_candle["timestamp"]
                        )
                        capital += open_trade["pnl"]
                        trade_log.append(open_trade)
                        open_trade = None

            # Generate new signal only if no open trade
            if open_trade is None:
                hist_slice = df.iloc[: i + 1].copy()
                sig = signal_engine.generate_signal(symbol, hist_slice, instrument_type, timeframe)

                if sig["signal"] in (BUY, SELL):
                    conf = sig["confidence"]
                    opp = sig["opportunity_score"]
                    rl = sig.get("risk_levels") or {}
                    rr = rl.get("risk_reward_ratio") or 0.0

                    if conf >= min_confidence and opp >= min_score and rr >= min_rr:
                        entry_price = next_open * (1 + SLIPPAGE_PCT if sig["signal"] == BUY else -SLIPPAGE_PCT)
                        position_size = self._position_size(capital, risk_per_trade, entry_price, rl)

                        open_trade = {
                            "id": str(uuid.uuid4())[:8],
                            "entry_time": str(current_candle["timestamp"]),
                            "entry_price": round(entry_price, 2),
                            "direction": sig["signal"],
                            "stop_loss": rl.get("stop_loss") or entry_price * (0.98 if sig["signal"] == BUY else 1.02),
                            "target1": rl.get("target1") or entry_price * (1.03 if sig["signal"] == BUY else 0.97),
                            "risk_reward": rr,
                            "confidence": conf,
                            "opportunity_score": opp,
                            "position_size": position_size,
                            "capital_at_entry": capital,
                        }

            # Record equity point every candle
            equity_curve.append({
                "date": str(current_candle["timestamp"].date() if hasattr(current_candle["timestamp"], "date") else current_candle["timestamp"]),
                "capital": round(capital, 2),
            })

        # Force close any open trade at end of data
        if open_trade and len(df) > 0:
            last_close = float(df["close"].iloc[-1])
            open_trade = self._close_trade(open_trade, last_close, "EXPIRED", df["timestamp"].iloc[-1])
            capital += open_trade["pnl"]
            trade_log.append(open_trade)

        metrics = self._calculate_metrics(
            trade_log, initial_capital, capital, equity_curve
        )

        return {
            "id": str(uuid.uuid4()),
            "symbol": symbol,
            "timeframe": timeframe,
            "start_date": start_date,
            "end_date": end_date,
            "metrics": metrics,
            "equity_curve": equity_curve[-500:],  # limit for API response
            "trade_log": trade_log[-200:],
            "disclaimer": (
                "Historical backtest results do not guarantee future performance. "
                "Opportunity scores and model confidence are analytical metrics only. "
                "Results assume simplified fill logic with estimated slippage and brokerage."
            ),
        }

    # ------------------------------------------------------------------
    # Trade helpers
    # ------------------------------------------------------------------

    def _close_trade(
        self, trade: Dict, close_price: float, result: str, close_time: Any
    ) -> Dict:
        entry = trade["entry_price"]
        direction = trade["direction"]
        size = trade.get("position_size", 1)

        cost = self._transaction_cost(entry, close_price, size, direction)
        gross_pnl = (close_price - entry) * size if direction == BUY else (entry - close_price) * size
        net_pnl = gross_pnl - cost

        trade["exit_time"] = str(close_time)
        trade["exit_price"] = round(close_price, 2)
        trade["result"] = result
        trade["pnl"] = round(net_pnl, 2)
        trade["pnl_pct"] = round(net_pnl / trade["capital_at_entry"] * 100, 3)
        trade["won"] = net_pnl > 0
        return trade

    def _position_size(
        self, capital: float, risk_pct: float, entry: float, rl: Dict
    ) -> float:
        """Size position based on % capital risk."""
        sl = rl.get("stop_loss")
        if not sl or entry == 0:
            return 1.0
        risk_per_share = abs(entry - sl)
        if risk_per_share == 0:
            return 1.0
        risk_amount = capital * (risk_pct / 100)
        return max(1.0, risk_amount / risk_per_share)

    def _transaction_cost(
        self, entry: float, exit_price: float, size: float, direction: str
    ) -> float:
        entry_cost = entry * size * (BROKERAGE_PCT + SLIPPAGE_PCT)
        exit_cost = exit_price * size * (BROKERAGE_PCT + SLIPPAGE_PCT + STT_PCT)
        return entry_cost + exit_cost

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------

    def _calculate_metrics(
        self,
        trade_log: List[Dict],
        initial_capital: float,
        final_capital: float,
        equity_curve: List[Dict],
    ) -> Dict:
        if not trade_log:
            return self._zero_metrics(initial_capital)

        pnls = [t["pnl"] for t in trade_log]
        winners = [p for p in pnls if p > 0]
        losers = [p for p in pnls if p <= 0]

        win_rate = len(winners) / len(pnls) * 100 if pnls else 0.0
        avg_return = float(np.mean(pnls)) if pnls else 0.0
        gross_profit = sum(winners) if winners else 0.0
        gross_loss = abs(sum(losers)) if losers else 0.0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else (999 if gross_profit > 0 else 0.0)

        # Max drawdown
        capitals = [e["capital"] for e in equity_curve]
        max_dd = self._max_drawdown(capitals)

        # Sharpe (simplified daily returns)
        returns = pd.Series(capitals).pct_change().dropna()
        sharpe = float(returns.mean() / returns.std() * math.sqrt(252)) if returns.std() > 0 else 0.0

        # Consecutive wins/losses
        consec_wins = consec_losses = 0
        max_consec_wins = max_consec_losses = 0
        for t in trade_log:
            if t["won"]:
                consec_wins += 1
                consec_losses = 0
                max_consec_wins = max(max_consec_wins, consec_wins)
            else:
                consec_losses += 1
                consec_wins = 0
                max_consec_losses = max(max_consec_losses, consec_losses)

        buy_setups = sum(1 for t in trade_log if t["direction"] == BUY)
        sell_setups = len(trade_log) - buy_setups

        return {
            "total_setups": len(trade_log),
            "buy_setups": buy_setups,
            "sell_setups": sell_setups,
            "no_trade_setups": 0,
            "winning_setups": len(winners),
            "losing_setups": len(losers),
            "win_rate": round(win_rate, 2),
            "avg_return": round(avg_return, 2),
            "profit_factor": round(profit_factor, 3),
            "max_drawdown": round(max_dd, 2),
            "sharpe_ratio": round(sharpe, 3),
            "avg_risk_reward": round(float(np.mean([t.get("risk_reward", 0) for t in trade_log])), 2),
            "initial_capital": initial_capital,
            "final_capital": round(final_capital, 2),
            "total_return_pct": round((final_capital - initial_capital) / initial_capital * 100, 2),
            "consecutive_wins": max_consec_wins,
            "consecutive_losses": max_consec_losses,
        }

    def _max_drawdown(self, capitals: List[float]) -> float:
        if not capitals:
            return 0.0
        peak = capitals[0]
        max_dd = 0.0
        for c in capitals:
            if c > peak:
                peak = c
            dd = (peak - c) / peak * 100 if peak > 0 else 0.0
            max_dd = max(max_dd, dd)
        return max_dd

    def _zero_metrics(self, initial_capital: float) -> Dict:
        return {
            "total_setups": 0, "buy_setups": 0, "sell_setups": 0,
            "no_trade_setups": 0, "winning_setups": 0, "losing_setups": 0,
            "win_rate": 0.0, "avg_return": 0.0, "profit_factor": 0.0,
            "max_drawdown": 0.0, "sharpe_ratio": 0.0, "avg_risk_reward": 0.0,
            "initial_capital": initial_capital, "final_capital": initial_capital,
            "total_return_pct": 0.0, "consecutive_wins": 0, "consecutive_losses": 0,
        }

    def _empty_result(
        self, symbol: str, timeframe: str, start_date: str, end_date: str, capital: float
    ) -> Dict:
        return {
            "id": str(uuid.uuid4()),
            "symbol": symbol,
            "timeframe": timeframe,
            "start_date": start_date,
            "end_date": end_date,
            "metrics": self._zero_metrics(capital),
            "equity_curve": [],
            "trade_log": [],
            "disclaimer": "Insufficient data for backtest.",
        }

    async def _load_data(
        self, symbol: str, timeframe: str, start_date: str, end_date: str
    ) -> Optional[pd.DataFrame]:
        from app.config import get_settings
        from app.market_data.instruments import registry

        settings = get_settings()
        if settings.is_upstox_configured:
            from app.market_data.upstox import get_upstox_client
            client = get_upstox_client()
            ikey = registry.get_instrument_key(symbol)
            if ikey:
                from datetime import date as dt
                s = dt.fromisoformat(start_date)
                e = dt.fromisoformat(end_date)
                candles = await client.get_historical_candles(ikey, timeframe, from_date=s, to_date=e)
                if candles:
                    return candles_to_dataframe(candles)

        # No live data available — return None, engine will return empty result
        return None


# Singleton
backtest_engine = BacktestEngine()
