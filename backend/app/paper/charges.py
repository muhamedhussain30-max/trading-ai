"""Pure Decimal trading-charge estimates backed by dated JSON rate sets."""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

RATE_FILE = Path(__file__).resolve().parents[2] / "config" / "trading_charges.json"
CENT = Decimal("0.01")


def rates_for(trade_date: date, key: str) -> tuple[dict, str, list[str]]:
    config = json.loads(RATE_FILE.read_text(encoding="utf-8"))
    eligible = [item for item in config["effective_sets"] if date.fromisoformat(item["effective_from"]) <= trade_date]
    if not eligible:
        raise ValueError("No trading charge rates exist for this date.")
    selected = max(eligible, key=lambda item: item["effective_from"])
    rates = selected["rates"].get(key)
    if rates is None:
        raise ValueError(f"No configured rates for {key}.")
    return rates, selected["effective_from"], selected["sources"]


def calculate_charges(*, key: str, buy_price: Decimal, sell_price: Decimal, quantity: int,
                      executed_orders: int = 2, trade_date: date | None = None,
                      exercised_intrinsic: Decimal | None = None) -> dict:
    """Calculate a single leg; prices and all money arithmetic remain Decimal."""
    if buy_price < 0 or sell_price < 0 or quantity <= 0 or executed_orders <= 0:
        raise ValueError("Prices must be non-negative and quantity and executed-order count must be positive.")
    rates, effective_from, sources = rates_for(trade_date or date.today(), key)
    config = json.loads(RATE_FILE.read_text(encoding="utf-8"))
    d = lambda name: Decimal(rates.get(name, {"value": "0"})["value"])
    verified = {name: bool(value["verified"]) for name, value in rates.items()}
    buy_value = buy_price * quantity
    sell_value = exercised_intrinsic * quantity if exercised_intrinsic is not None else sell_price * quantity
    turnover = buy_value + sell_value
    charges = {
        "brokerage": d("brokerage_per_order") * executed_orders,
        "stt": (exercised_intrinsic * quantity * d("stt_exercise_intrinsic") if exercised_intrinsic is not None
                else sell_value * d("stt_sell")) + buy_value * d("stt_buy"),
        "exchange_transaction": turnover * d("exchange_transaction"),
        "sebi_turnover": turnover * d("sebi_turnover"),
        "stamp_duty": buy_value * d("stamp_buy"),
        "dp": d("dp_per_scrip_day") if key.endswith("EQUITY_DELIVERY") else Decimal(0),
        "ipft": turnover * d("ipft"),
    }
    charges["gst"] = sum(charges.get(name, Decimal(0)) for name in config["gst_taxable"]) * d("gst")
    total = sum(charges.values())
    gross = sell_value - buy_value
    return {
        "buy_value": buy_value.quantize(CENT, rounding=ROUND_HALF_UP),
        "sell_value": sell_value.quantize(CENT, rounding=ROUND_HALF_UP),
        "gross_pnl": gross.quantize(CENT, rounding=ROUND_HALF_UP),
        "charges": {name: amount.quantize(CENT, rounding=ROUND_HALF_UP) for name, amount in charges.items()},
        "total_charges": total.quantize(CENT, rounding=ROUND_HALF_UP),
        "net_pnl": (gross - total).quantize(CENT, rounding=ROUND_HALF_UP),
        "verified": all(verified.values()) and (exercised_intrinsic is None or verified.get("stt_exercise_intrinsic", False)),
        "unverified_rates": [name for name, ok in verified.items() if not ok] +
                            (["stt_exercise_intrinsic"] if exercised_intrinsic is not None and not verified.get("stt_exercise_intrinsic", False) else []),
        "effective_from": effective_from, "sources": sources,
        "label": "Estimated - actual contract-note charges may differ",
    }


def break_even_exit(*, key: str, buy_price: Decimal, quantity: int, executed_orders: int = 2,
                    trade_date: date | None = None) -> Decimal:
    """Find the smallest exit price whose net result is non-negative."""
    low, high = buy_price, buy_price * 2 + Decimal(100)
    for _ in range(96):
        mid = (low + high) / 2
        result = calculate_charges(key=key, buy_price=buy_price, sell_price=mid,
                                   quantity=quantity, executed_orders=executed_orders, trade_date=trade_date)
        if result["net_pnl"] >= 0:
            high = mid
        else:
            low = mid
    return high.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
