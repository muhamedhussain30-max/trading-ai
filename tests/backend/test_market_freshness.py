import base64
import json
from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from app.market_data.broadcaster import MarketDataBroadcaster
from app.market_data.freshness import active_session_age_seconds, freshness_limit_seconds, market_open_at
from app.market_data.upstox import UpstoxReadOnlyClient

IST = ZoneInfo("Asia/Kolkata")


def test_calendar_respects_configured_nse_hours_holidays_and_weekends():
    assert market_open_at(datetime(2026, 10, 26, 10, 0, tzinfo=IST))
    assert not market_open_at(datetime(2026, 10, 20, 10, 0, tzinfo=IST))
    assert not market_open_at(datetime(2026, 10, 24, 10, 0, tzinfo=IST))


def test_active_session_age_skips_weekends_and_closed_hours():
    start = datetime(2026, 10, 23, 15, 30, tzinfo=IST)
    end = datetime(2026, 10, 26, 9, 45, tzinfo=IST)
    assert active_session_age_seconds(start, end) == 1800


def test_freshness_limit_is_source_and_timeframe_specific():
    assert freshness_limit_seconds("upstox_rest", "1m") != freshness_limit_seconds("upstox_rest", "5m")
    assert freshness_limit_seconds("option_quote", "default") == 120


def test_expiring_jwt_countdown_does_not_expose_token():
    payload = base64.urlsafe_b64encode(json.dumps({"exp": 4_000_000_000}).encode()).decode().rstrip("=")
    client = UpstoxReadOnlyClient.__new__(UpstoxReadOnlyClient)
    client._settings = Mock(upstox_access_token=f"header.{payload}.signature")
    assert client.token_expiry_seconds() > 0
    client._settings.upstox_access_token = "opaque-token"
    assert client.token_expiry_seconds() is None


def test_global_status_marks_any_subscribed_stale_feed():
    broadcaster = MarketDataBroadcaster()
    broadcaster._upstox.get_market_status = lambda: "OPEN"
    queue = object()
    broadcaster._symbol_queues["NIFTY"].add(queue)
    result = broadcaster.get_global_status()
    assert result["feed_stale"]
    assert result["stale_feeds"][0]["symbol"] == "NIFTY"
