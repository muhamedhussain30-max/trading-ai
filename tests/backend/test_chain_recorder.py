from datetime import date, datetime, timedelta
import json
from zoneinfo import ZoneInfo

from app.options.chain_recorder import (
    _summary_snapshot,
    detect_missed_intervals,
    is_market_open,
    parse_option_chain,
)


IST = ZoneInfo("Asia/Kolkata")


def test_parse_chain_keeps_atm_plus_minus_fifteen_and_quote_fields():
    chain = []
    for strike in range(100, 4100, 100):
        chain.append({
            "strike_price": strike,
            "expiry": "2026-11-03",
            "underlying_spot_price": 2050,
            "call_options": {
                "market_data": {"ltp": 12, "bid_price": 11, "ask_price": 13,
                                "bid_qty": 20, "ask_qty": 30, "volume": 40, "oi": 50},
                "option_greeks": {"iv": 18.5},
            },
            "put_options": {
                "market_data": {"ltp": 14, "bid_price": 13, "ask_price": 15,
                                "bid_qty": 21, "ask_qty": 31, "volume": 41, "oi": 51},
                "option_greeks": {"iv": 19.5},
            },
        })

    rows, gaps = parse_option_chain(
        {"data": chain}, timestamp=datetime(2026, 10, 26, 10, tzinfo=IST),
        expiry="2026-11-03", india_vix=14.2,
    )

    assert len(rows) == 62
    assert {row["strike"] for row in rows} == set(range(500, 3600, 100))
    call = next(row for row in rows if row["option_type"] == "CE")
    put = next(row for row in rows if row["option_type"] == "PE")
    assert (call["ltp"], call["bid"], call["ask"], call["bid_qty"], call["ask_qty"]) == (12, 11, 13, 20, 30)
    assert (call["iv"], call["spot"], call["india_vix"]) == (18.5, 2050, 14.2)
    assert put["option_type"] == "PE"
    assert gaps == []


def test_parse_partial_chain_keeps_available_legs_and_reports_gaps():
    payload = {"data": [{"strike_price": 100, "underlying_spot_price": 100,
                         "call_options": {"market_data": {"ltp": 2}}, "put_options": None}]}
    rows, gaps = parse_option_chain(payload, timestamp=datetime.now(IST), expiry="2026-11-03")
    assert len(rows) == 1
    assert rows[0]["option_type"] == "CE"
    assert any("missing pe leg" in gap.lower() for gap in gaps)


def test_market_hours_use_ist_and_configured_holidays():
    holiday = datetime(2026, 10, 26, 10, 0, tzinfo=IST)
    regular = datetime(2026, 10, 27, 9, 15, tzinfo=IST)
    assert not is_market_open(holiday, {holiday.date()})
    assert not is_market_open(regular.replace(hour=9, minute=14), set())
    assert is_market_open(regular, set())
    assert is_market_open(regular.replace(hour=15, minute=29), set())
    assert not is_market_open(regular.replace(hour=15, minute=30), set())


def test_gap_detection_counts_only_missed_scheduled_slots():
    previous = datetime(2026, 10, 27, 10, 0, tzinfo=IST)
    assert detect_missed_intervals(previous, previous + timedelta(minutes=5), 5) == 0
    assert detect_missed_intervals(previous, previous + timedelta(minutes=16), 5) == 3
    assert detect_missed_intervals(None, previous + timedelta(minutes=16), 5) == 0


def test_snapshot_append_is_idempotent_for_duplicate_rows(monkeypatch, tmp_path):
    import pandas as pd
    import app.options.chain_recorder as recorder

    monkeypatch.setattr(recorder, "LIVE_ROOT", tmp_path / "NIFTY")
    row = {"timestamp": "2026-10-27T10:00:00+05:30", "expiry": "2026-11-03",
           "strike": 25000, "option_type": "CE", "bid": 9, "ask": 11}
    _summary_snapshot(date(2026, 10, 27), [row], [])
    _summary_snapshot(date(2026, 10, 27), [row], [])

    saved = pd.read_parquet(tmp_path / "NIFTY" / "2026-10-27.parquet")
    summary = json.loads((tmp_path / "NIFTY" / "2026-10-27.summary.json").read_text())
    assert len(saved) == 1
    assert summary["snapshots_captured"] == 2
    assert summary["average_spread_pct"] == 20.0
