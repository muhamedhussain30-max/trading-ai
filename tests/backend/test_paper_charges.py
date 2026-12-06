from datetime import date
from decimal import Decimal

from app.paper.charges import break_even_exit, calculate_charges, rates_for


def test_nse_option_round_trip_has_net_charges_and_break_even():
    profit = calculate_charges(key="NSE_OPTIONS", buy_price=Decimal("100"), sell_price=Decimal("120"), quantity=75)
    loss = calculate_charges(key="NSE_OPTIONS", buy_price=Decimal("100"), sell_price=Decimal("80"), quantity=75)
    assert profit["gross_pnl"] == Decimal("1500.00")
    assert profit["net_pnl"] < profit["gross_pnl"]
    assert loss["net_pnl"] < 0
    assert break_even_exit(key="NSE_OPTIONS", buy_price=Decimal("100"), quantity=75) > Decimal("100")


def test_dated_rates_select_stt_change_and_flag_unverified_bse_rate():
    old, _, _ = rates_for(date(2026, 3, 31), "NSE_OPTIONS")
    new, effective, _ = rates_for(date(2026, 4, 1), "NSE_OPTIONS")
    assert old["stt_sell"]["value"] == "0.001"
    assert new["stt_sell"]["value"] == "0.0015"
    assert effective == "2026-04-01"
    result = calculate_charges(key="BSE_OPTIONS", buy_price=Decimal("100"), sell_price=Decimal("110"), quantity=20)
    assert not result["verified"]
    assert "ipft" in result["unverified_rates"]


def test_final_money_is_rounded_half_up():
    result = calculate_charges(key="NSE_OPTIONS", buy_price=Decimal("100.123"), sell_price=Decimal("100.456"), quantity=1)
    assert result["gross_pnl"] == Decimal("0.33")
    assert all(value == value.quantize(Decimal("0.01")) for value in result["charges"].values())


def test_orders_exercise_and_other_configured_segments():
    one = calculate_charges(key="NSE_OPTIONS", buy_price=Decimal("100"), sell_price=Decimal("100"), quantity=75, executed_orders=1)
    two = calculate_charges(key="NSE_OPTIONS", buy_price=Decimal("100"), sell_price=Decimal("100"), quantity=75, executed_orders=2)
    exercise = calculate_charges(key="NSE_OPTIONS", buy_price=Decimal("100"), sell_price=Decimal("0"), quantity=75,
                                  exercised_intrinsic=Decimal("10"), trade_date=date(2026, 4, 1))
    delivery = calculate_charges(key="NSE_EQUITY_DELIVERY", buy_price=Decimal("100"), sell_price=Decimal("110"), quantity=10)
    intraday = calculate_charges(key="NSE_EQUITY_INTRADAY", buy_price=Decimal("100"), sell_price=Decimal("110"), quantity=10)
    sensex = calculate_charges(key="BSE_OPTIONS", buy_price=Decimal("100"), sell_price=Decimal("110"), quantity=20)
    assert two["charges"]["brokerage"] - one["charges"]["brokerage"] == Decimal("20.00")
    assert exercise["charges"]["stt"] == Decimal("1.13")
    assert exercise["sell_value"] == Decimal("750.00")
    assert exercise["gross_pnl"] == Decimal("-6750.00")
    assert delivery["charges"]["dp"] == Decimal("20.00")
    assert intraday["charges"]["stt"] > 0
    assert not sensex["verified"]
