"""NSE session clock and configured source/timeframe freshness limits."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


@lru_cache(maxsize=1)
def _config() -> dict:
    path = Path(__file__).resolve().parents[2] / "config.yaml"
    with path.open("r", encoding="utf-8") as stream:
        return yaml.safe_load(stream) or {}


def market_calendar() -> dict:
    return _config().get("market_calendar", {})


def market_open_at(value: datetime) -> bool:
    cfg = market_calendar()
    tz = ZoneInfo(cfg.get("timezone", "Asia/Kolkata"))
    local = value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)
    holidays = {date.fromisoformat(str(day)) for day in cfg.get("holidays", [])}
    opening = time.fromisoformat(cfg.get("open", "09:15"))
    closing = time.fromisoformat(cfg.get("close", "15:30"))
    return local.weekday() < 5 and local.date() not in holidays and opening <= local.time() < closing


def active_session_age_seconds(as_of: datetime, now: datetime, cfg: dict | None = None) -> float:
    cfg = cfg or market_calendar()
    tz = ZoneInfo(cfg.get("timezone", "Asia/Kolkata"))
    start = as_of.replace(tzinfo=tz) if as_of.tzinfo is None else as_of.astimezone(tz)
    end = now.replace(tzinfo=tz) if now.tzinfo is None else now.astimezone(tz)
    if end <= start:
        return 0.0
    holidays = {date.fromisoformat(str(day)) for day in cfg.get("holidays", [])}
    opening = time.fromisoformat(cfg.get("open", "09:15"))
    closing = time.fromisoformat(cfg.get("close", "15:30"))
    total = 0.0
    day = start.date()
    while day <= end.date():
        if day.weekday() < 5 and day not in holidays:
            session_start = datetime.combine(day, opening, tz)
            session_end = datetime.combine(day, closing, tz)
            total += max(0.0, (min(end, session_end) - max(start, session_start)).total_seconds())
        day += timedelta(days=1)
    return total


def freshness_limit_seconds(source: str, timeframe: str) -> int | None:
    limits = _config().get("freshness_limits_seconds", {}).get(source, {})
    value = limits.get(timeframe, limits.get("default"))
    return int(value) if value is not None else None
