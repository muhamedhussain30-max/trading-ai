"""Capital-aware option shortlist using live, timestamped quotes only."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
import yaml

from app.market_data.freshness import freshness_limit_seconds
from app.market_data.instruments import OPTION_ELIGIBLE, registry
from app.market_data.upstox import get_upstox_client
from app.options.analyzer import options_analyzer
from app.paper.charges import break_even_exit, calculate_charges
from app.signals.signal_engine import BUY, NO_TRADE, SELL, signal_engine

CONFIG = yaml.safe_load((Path(__file__).resolve().parents[2] / "config.yaml").read_text(encoding="utf-8"))
PAPER_CONFIG = CONFIG.get("paper_trading", {})


async def suggest_options(capital: Decimal, underlying: str = "NIFTY", research: bool = False) -> dict:
    if underlying not in OPTION_ELIGIBLE:
        raise ValueError(f"Unsupported option underlying: {underlying}")
    client = get_upstox_client()
    key = registry.get_instrument_key(underlying)
    expiries = await client.get_option_expiry_dates(key) if key else []
    today = date.today()
    valid = sorted(e for e in expiries if date.fromisoformat(e) >= today)
    if not valid:
        return {"status": "NO_TRADE", "candidates": [], "rejected": {}, "message": "No live option expiry is available."}
    nearest = valid[0]
    same_month = [e for e in valid if e[:7] == nearest[:7]]
    selected_expiries = list(dict.fromkeys([nearest, same_month[-1] if same_month else nearest]))
    cfg = CONFIG.get("options_model", {})
    lot_size = int(cfg.get("lot_sizes", {}).get(underlying, 1))
    strike_step = Decimal(str(cfg.get("strike_steps", {}).get(underlying, 1)))
    window = int(PAPER_CONFIG.get("strike_window", 3))
    min_dte = int(PAPER_CONFIG.get("min_dte", 2))
    min_volume = int(PAPER_CONFIG.get("min_volume", 1))
    min_oi = int(PAPER_CONFIG.get("min_oi", 1))
    max_spread = Decimal(str(PAPER_CONFIG.get("max_spread_pct", 8)))
    max_capital_pct = Decimal(str(PAPER_CONFIG.get("max_capital_per_trade_pct", 90))) / 100
    rejects = {k: 0 for k in ("stale", "dte", "volume", "oi", "spread", "quote", "affordability", "gate")}
    candidates, contract_count, unaffordable = [], 0, []
    analysis = await options_analyzer._get_underlying_data(underlying)
    gate = signal_engine.generate_signal(underlying, analysis, "INDEX" if registry.is_index(underlying) else "STOCK") if analysis is not None else {
        "signal": NO_TRADE, "failed_conditions": ["underlying candles unavailable"], "freshness_status": "UNKNOWN", "timeframe_votes": {}, "regime": "UNKNOWN", "sample_size": 0,
    }
    for expiry in selected_expiries:
        chain_data = await options_analyzer.get_option_chain(underlying, expiry)
        if not chain_data.get("chain"):
            continue
        spot = Decimal(str(chain_data.get("underlying_ltp") or 0))
        if spot <= 0:
            continue
        atm = (spot / strike_step).quantize(Decimal("1")) * strike_step
        strikes = {float(atm + strike_step * offset) for offset in range(-window, window + 1)}
        legs = [row.get(side) for row in chain_data["chain"] if row["strike"] in strikes for side in ("call", "put")]
        legs = [leg for leg in legs if leg and leg.get("instrument_key")]
        quotes = await client.get_quotes([leg["instrument_key"] for leg in legs])
        for row in sorted(chain_data["chain"], key=lambda item: abs(Decimal(str(item["strike"])) - spot)):
            if row["strike"] not in strikes:
                continue
            dte = (date.fromisoformat(expiry) - today).days
            for opt_type, side in (("CE", "call"), ("PE", "put")):
                leg = row.get(side)
                if not leg or not leg.get("instrument_key"):
                    continue
                contract_count += 1
                if dte < min_dte:
                    rejects["dte"] += 1; continue
                quote = quotes.get(leg["instrument_key"]) or next((q for q in quotes.values() if q.get("instrument_token") == leg["instrument_key"]), None)
                if not quote or not quote.get("last_trade_time"):
                    rejects["quote"] += 1; continue
                try:
                    traded_at = datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000, timezone.utc)
                    age = (datetime.now(timezone.utc) - traded_at).total_seconds()
                except (TypeError, ValueError, OSError):
                    rejects["quote"] += 1; continue
                if age < 0 or age > (freshness_limit_seconds("option_quote", "default") or 120):
                    rejects["stale"] += 1; continue
                depth = quote.get("depth") or {}
                bids, asks = depth.get("buy") or [], depth.get("sell") or []
                bid = Decimal(str(bids[0].get("price", 0))) if bids else Decimal(0)
                ask = Decimal(str(asks[0].get("price", 0))) if asks else Decimal(0)
                premium = Decimal(str(quote.get("last_price") or 0))
                volume, oi = int(quote.get("volume") or 0), int(quote.get("oi") or 0)
                if bid <= 0 or ask < bid or premium <= 0:
                    rejects["quote"] += 1; continue
                if volume < min_volume:
                    rejects["volume"] += 1; continue
                if oi < min_oi:
                    rejects["oi"] += 1; continue
                spread_pct = (ask - bid) / premium * 100
                if spread_pct > max_spread:
                    rejects["spread"] += 1; continue
                exchange_key = "BSE_OPTIONS" if underlying == "SENSEX" else "NSE_OPTIONS"
                costs = calculate_charges(key=exchange_key, buy_price=ask, sell_price=ask, quantity=lot_size)
                needed = ask * lot_size + costs["total_charges"]
                if needed > capital * max_capital_pct:
                    rejects["affordability"] += 1; unaffordable.append(needed); continue
                direction = BUY if opt_type == "CE" else SELL
                gate_passed = gate.get("signal") == direction and gate.get("freshness_status") == "FRESH"
                if not gate_passed:
                    rejects["gate"] += 1
                    if not research:
                        continue
                greeks = leg
                be = break_even_exit(key=exchange_key, buy_price=ask, quantity=lot_size)
                underlying_be = Decimal(str(row["strike"])) + be if opt_type == "CE" else Decimal(str(row["strike"])) - be
                target_pct = Decimal(str(PAPER_CONFIG.get("target_premium_pct", 20))) / 100
                stop_pct = Decimal(str(PAPER_CONFIG.get("stop_premium_pct", 15))) / 100
                tick = Decimal(str(PAPER_CONFIG.get("minimum_tick_size", "0.05")))
                target_price = ((ask * (1 + target_pct) / tick).to_integral_value(rounding="ROUND_CEILING")) * tick
                stop_price = max(Decimal(0), ((ask * (1 - stop_pct) / tick).to_integral_value(rounding="ROUND_FLOOR")) * tick)
                target_result = calculate_charges(key=exchange_key, buy_price=ask, sell_price=target_price, quantity=lot_size)
                stop_result = calculate_charges(key=exchange_key, buy_price=ask, sell_price=stop_price, quantity=lot_size)
                model_meta = gate.get("ml_prediction") or {}
                liquidity_score = (min(volume / float(PAPER_CONFIG.get("liquidity_score_max_volume", 100000)), 1)
                                   + min(oi / float(PAPER_CONFIG.get("liquidity_score_max_oi", 100000)), 1)) * 50
                candidates.append({
                    "instrument_key": leg["instrument_key"], "underlying": underlying, "expiry": expiry,
                    "dte": dte, "strike": row["strike"], "option_type": opt_type, "lot_size": lot_size,
                    "bid": float(bid), "ask": float(ask), "premium": float(premium), "spread_pct": float(spread_pct),
                    "volume": volume, "oi": oi, "iv": greeks.get("iv"), "delta": greeks.get("delta"), "theta": greeks.get("theta"),
                    "theta_pct_per_day": float(abs(Decimal(str(greeks.get("theta") or 0))) / premium * 100),
                    "break_even_exit": float(be), "break_even_premium_pct": float((be - ask) / ask * 100),
                    "underlying_points_to_break_even": float(abs(underlying_be - spot)),
                    "iv_rank": None,
                    "target_scenario": {"price": float(target_price), "gross": float(target_result["gross_pnl"]),
                                        "charges": float(target_result["total_charges"]), "net": float(target_result["net_pnl"])},
                    "stop_scenario": {"price": float(stop_price), "gross": float(stop_result["gross_pnl"]),
                                      "charges": float(stop_result["total_charges"]), "net": float(stop_result["net_pnl"])},
                    "estimated_cost_one_lot": float(needed), "estimated_charges_one_lot": float(costs["total_charges"]),
                    "unverified_rates": costs["unverified_rates"], "gate_passed": gate_passed,
                    "status": "VALIDATED" if gate_passed else "UNVALIDATED",
                    "failed_conditions": gate.get("failed_conditions", []),
                    "research_warning": "UNVALIDATED - not a recommendation" if not gate_passed else None,
                    "score_components": {"spread_pct": float(spread_pct), "volume": volume, "oi": oi,
                                         "liquidity_score": round(liquidity_score, 2)},
                    "reasons": ["Fresh timestamped quote", f"Spread {spread_pct:.2f}% within {max_spread}% limit",
                                f"Volume {volume} and OI {oi} pass configured minimums",
                                f"One lot fits within {max_capital_pct * 100}% of capital"],
                    "expected_net_result": None, "model_sample_size": (model_meta.get("oos_metrics") or {}).get("test_rows", 0),
                    "model_provenance": gate.get("validation_status"), "quote_timestamp": traded_at.isoformat(), "quote_age_seconds": round(age, 1),
                    "model_id": model_meta.get("model_name"), "model_version": model_meta.get("model_version"),
                })
    candidates.sort(key=lambda x: (x["gate_passed"], -x["spread_pct"], x["volume"], x["oi"]), reverse=True)
    status = "OK" if candidates else "NO_TRADE"
    return {"status": status, "underlying": underlying, "capital": str(capital), "research_mode": research,
            "candidates": candidates[:5], "contract_count": contract_count, "rejected": rejects,
            "capital_needed_one_lot": float(unaffordable[0]) if unaffordable else None,
            "gate": {"signal": gate.get("signal"), "failed_conditions": gate.get("failed_conditions", []),
                     "freshness_status": gate.get("freshness_status"), "timeframe_votes": gate.get("timeframe_votes"), "regime": gate.get("regime")},
            "message": "Highest-ranked by configured liquidity and spread criteria; expected net result is unavailable without a validated return model." if candidates else "NO_TRADE: no affordable contract passed the configured checks."}
