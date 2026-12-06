from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.paper import suggestions
from app.routers.paper import suggest
from app.schemas import ChargeEstimateRequest, PaperStartRequest, PaperSuggestRequest


class FakeClient:
    async def get_option_expiry_dates(self, key):
        return ["2026-11-05", "2026-11-26"]

    async def get_quotes(self, keys):
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        return {key: {"last_trade_time": now_ms, "last_price": 100, "volume": 5000, "oi": 10000,
                      "depth": {"buy": [{"price": 99}], "sell": [{"price": 101}]}}
                for key in keys}


@pytest.mark.anyio
async def test_research_mode_labels_unvalidated_and_default_respects_signal_gate(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(suggestions, "get_upstox_client", lambda: client)
    monkeypatch.setattr(suggestions.options_analyzer, "_get_underlying_data", lambda _: _none())

    async def chain(symbol, expiry):
        return {"underlying_ltp": 22500, "chain": [{"strike": 22500,
                "call": {"instrument_key": f"{expiry}-CE", "iv": 15, "delta": .5, "theta": -2},
                "put": {"instrument_key": f"{expiry}-PE", "iv": 16, "delta": -.5, "theta": -2}}]}
    monkeypatch.setattr(suggestions.options_analyzer, "get_option_chain", chain)

    research = await suggestions.suggest_options(Decimal("500000"), "NIFTY", True)
    assert research["status"] == "OK"
    assert len(research["candidates"]) == 4
    assert all(row["status"] == "UNVALIDATED" for row in research["candidates"])
    assert all(row["expected_net_result"] is None for row in research["candidates"])
    assert all(row["target_scenario"]["net"] > row["stop_scenario"]["net"] for row in research["candidates"])

    validated = await suggestions.suggest_options(Decimal("500000"), "NIFTY", False)
    assert validated["status"] == "NO_TRADE"
    assert validated["candidates"] == []


@pytest.mark.anyio
async def test_suggest_surfaces_upstox_rate_limit(monkeypatch):
    request = httpx.Request("GET", "https://api.upstox.com/v3/option/contract")
    response = httpx.Response(429, request=request)
    error = httpx.HTTPStatusError("Too Many Requests", request=request, response=response)

    async def rate_limited(*_args):
        raise error

    monkeypatch.setattr("app.routers.paper.suggest_options", rate_limited)
    with pytest.raises(HTTPException) as raised:
        await suggest(PaperSuggestRequest(capital=Decimal("1000")))
    assert raised.value.status_code == 429
    assert "Upstox rate limit" in raised.value.detail


async def _none():
    return None


def test_paper_request_schemas_reject_bad_precision_and_enums():
    with pytest.raises(ValidationError):
        PaperSuggestRequest(capital="1000.001")
    with pytest.raises(ValidationError):
        PaperStartRequest(capital="1000", mode="live")
    with pytest.raises(ValidationError):
        ChargeEstimateRequest(segment="NSE_OPTIONS", buy_price="1.00001", sell_price="1", quantity=75)


def test_paper_session_and_calculator_routes_are_registered():
    from app.main import app
    paths = app.openapi()["paths"]
    assert "post" in paths["/api/paper/suggest"]
    assert "post" in paths["/api/paper/start"] and "post" in paths["/api/paper/stop"]
    assert "get" in paths["/api/paper/status"] and "post" in paths["/api/paper/charges"]
