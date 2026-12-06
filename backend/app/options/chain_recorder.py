"""Standalone, read-only Upstox NIFTY option-chain recorder."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import date, datetime, time as day_time, timedelta
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import pandas as pd
import yaml

from app.market_data.instruments import registry
from app.market_data.freshness import market_calendar

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = ROOT / "backend" / "config.yaml"
LIVE_ROOT = ROOT / "data" / "options" / "live" / "NIFTY"
STATUS_PATH = LIVE_ROOT.parent / ".recorder_status.json"
CONTROL_PATH = LIVE_ROOT.parent / ".recorder_control.json"
PID_PATH = LIVE_ROOT.parent / ".recorder.pid"
STOP_PATH = LIVE_ROOT.parent / ".recorder.stop"
LOG_PATH = LIVE_ROOT.parent / "recorder.log"
IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN = day_time(9, 15)
MARKET_CLOSE = day_time(15, 30)
CHAIN_PATH = "/option/chain"
QUOTE_PATH = "/market-quote/quotes"


class UpstoxTokenExpired(RuntimeError):
    """Raised when Upstox rejects the configured token and it was not rotated."""


class UpstoxRequestError(RuntimeError):
    """An Upstox request failed after bounded retries."""


def load_options_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as stream:
        return yaml.safe_load(stream).get("options_model", {})


def configured_holidays() -> set[date]:
    return {pd.Timestamp(value).date() for value in market_calendar().get("holidays", [])}


def _as_ist(value: datetime) -> datetime:
    return value.replace(tzinfo=IST) if value.tzinfo is None else value.astimezone(IST)


def is_market_open(value: datetime, holidays: set[date]) -> bool:
    local = _as_ist(value)
    cfg = market_calendar()
    opening = day_time.fromisoformat(cfg.get("open", "09:15"))
    closing = day_time.fromisoformat(cfg.get("close", "15:30"))
    return (local.weekday() < 5 and local.date() not in holidays
            and opening <= local.timetz().replace(tzinfo=None) < closing)


def next_snapshot_at(value: datetime, interval_minutes: int,
                     holidays: set[date]) -> datetime:
    if interval_minutes < 1:
        raise ValueError("interval_minutes must be at least 1")
    local = _as_ist(value)
    cfg = market_calendar()
    opening_time = day_time.fromisoformat(cfg.get("open", "09:15"))
    if is_market_open(local, holidays):
        opening = local.replace(hour=opening_time.hour, minute=opening_time.minute, second=0, microsecond=0)
        elapsed = max(0.0, (local - opening).total_seconds())
        step_seconds = interval_minutes * 60
        steps = math.ceil(elapsed / step_seconds)
        candidate = opening + timedelta(seconds=steps * step_seconds)
        if is_market_open(candidate, holidays):
            return candidate
    next_day = local.date() + timedelta(days=1)
    while next_day.weekday() >= 5 or next_day in holidays:
        next_day += timedelta(days=1)
    return datetime.combine(next_day, opening_time, tzinfo=IST)


def detect_missed_intervals(previous_slot: datetime | None, now: datetime,
                            interval_minutes: int) -> int:
    """Count scheduled slots strictly between a prior slot and now."""
    if previous_slot is None or interval_minutes < 1:
        return 0
    elapsed = (_as_ist(now) - _as_ist(previous_slot)).total_seconds()
    interval_seconds = interval_minutes * 60
    if elapsed <= interval_seconds:
        return 0
    return max(0, math.ceil(elapsed / interval_seconds) - 1)


def _number(value: Any) -> float | int | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def parse_option_chain(payload: dict[str, Any] | list[dict[str, Any]], *,
                       timestamp: datetime, expiry: str,
                       india_vix: float | None = None,
                       strikes_each_side: int = 15) -> tuple[list[dict[str, Any]], list[str]]:
    """Normalize a partial Upstox chain and retain ATM +/- N available strikes."""
    raw = payload if isinstance(payload, list) else payload.get("data", [])
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        return [], [f"{expiry}: empty option chain response"]

    parsed: list[tuple[float, dict[str, Any], float | None]] = []
    gaps: list[str] = []
    spots: list[float] = []
    for item in raw:
        if not isinstance(item, dict):
            gaps.append(f"{expiry}: ignored malformed chain row")
            continue
        strike = _number(item.get("strike_price", item.get("strike")))
        if strike is None or strike <= 0:
            gaps.append(f"{expiry}: ignored chain row without valid strike")
            continue
        spot = _number(item.get("underlying_spot_price", item.get("spot")))
        if spot and spot > 0:
            spots.append(float(spot))
        parsed.append((float(strike), item, spot))
    if not parsed:
        return [], gaps + [f"{expiry}: no valid strikes in response"]

    spot_value = spots[0] if spots else None
    strikes = sorted({item[0] for item in parsed})
    if spot_value is None:
        atm_index = (len(strikes) - 1) // 2
        gaps.append(f"{expiry}: underlying spot missing; centered strike window used")
    else:
        atm_index = min(range(len(strikes)), key=lambda index: abs(strikes[index] - spot_value))
    low = max(0, atm_index - strikes_each_side)
    high = min(len(strikes), atm_index + strikes_each_side + 1)
    selected_strikes = set(strikes[low:high])
    expected = 2 * strikes_each_side + 1
    if len(selected_strikes) < expected:
        gaps.append(f"{expiry}: partial strike window ({len(selected_strikes)}/{expected} strikes)")

    timestamp_text = _as_ist(timestamp).isoformat()
    rows: list[dict[str, Any]] = []
    for strike, item, row_spot in parsed:
        if strike not in selected_strikes:
            continue
        actual_expiry = str(item.get("expiry") or expiry)
        for field, option_type in (("call_options", "CE"), ("put_options", "PE")):
            leg = item.get(field)
            if not isinstance(leg, dict):
                gaps.append(f"{actual_expiry} {strike:g} {option_type}: missing {option_type} leg")
                continue
            market = leg.get("market_data") or {}
            greeks = leg.get("option_greeks") or {}
            if not isinstance(market, dict):
                market = {}
            if not isinstance(greeks, dict):
                greeks = {}
            rows.append({
                "timestamp": timestamp_text,
                "expiry": actual_expiry,
                "strike": strike,
                "option_type": option_type,
                "ltp": _number(market.get("ltp")),
                "bid": _number(market.get("bid_price", market.get("bid"))),
                "ask": _number(market.get("ask_price", market.get("ask"))),
                "bid_qty": _number(market.get("bid_qty")),
                "ask_qty": _number(market.get("ask_qty")),
                "volume": _number(market.get("volume")),
                "oi": _number(market.get("oi")),
                "iv": _number(greeks.get("iv")),
                "spot": row_spot if row_spot and row_spot > 0 else spot_value,
                "india_vix": _number(india_vix),
            })
    return rows, gaps


@contextmanager
def _exclusive_file_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if handle.read(1) == b"":
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    os.replace(temporary, path)


def _daily_summary_path(day: date) -> Path:
    return LIVE_ROOT / f"{day.isoformat()}.summary.json"


def _spread_values(rows: Iterable[dict[str, Any]]) -> list[float]:
    values = []
    for row in rows:
        bid, ask = _number(row.get("bid")), _number(row.get("ask"))
        if bid is None or ask is None or bid < 0 or ask < bid:
            continue
        midpoint = (bid + ask) / 2
        if midpoint > 0:
            values.append((ask - bid) / midpoint * 100)
    return values


def _read_json(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else (default or {})
    except (OSError, ValueError):
        return default or {}


def _summary_snapshot(day: date, rows: list[dict[str, Any]], gaps: list[str],
                      missed: int = 0) -> dict[str, Any]:
    """Atomically append one snapshot and update its daily summary."""
    LIVE_ROOT.mkdir(parents=True, exist_ok=True)
    parquet_path = LIVE_ROOT / f"{day.isoformat()}.parquet"
    summary_path = _daily_summary_path(day)
    with _exclusive_file_lock(LIVE_ROOT / ".write.lock"):
        summary = _read_json(summary_path, {
            "date": day.isoformat(), "snapshots_attempted": 0, "snapshots_captured": 0,
            "missed_intervals": 0, "total_rows": 0, "spread_sum_pct": 0.0,
            "spread_observations": 0, "last_snapshot_at": None, "gaps": [],
        })
        summary["snapshots_attempted"] += 1
        summary["missed_intervals"] += int(missed)
        summary["gaps"] = (summary.get("gaps", []) + gaps)[-200:]
        if rows:
            additions = pd.DataFrame(rows)
            snapshot_id = str(rows[0].get("timestamp", ""))
            additions["snapshot_id"] = snapshot_id
            if parquet_path.exists():
                current = pd.read_parquet(parquet_path)
                additions = pd.concat([current, additions], ignore_index=True)
            key = ["timestamp", "expiry", "strike", "option_type"]
            additions = additions.drop_duplicates(key, keep="last")
            temporary = parquet_path.with_name(parquet_path.stem + f".{os.getpid()}.tmp.parquet")
            additions.to_parquet(temporary, index=False)
            os.replace(temporary, parquet_path)
            summary["snapshots_captured"] += 1
            summary["total_rows"] += len(rows)
            spread_values = _spread_values(rows)
            summary["spread_sum_pct"] += sum(spread_values)
            summary["spread_observations"] += len(spread_values)
            summary["last_snapshot_at"] = snapshot_id
        summary["average_spread_pct"] = (
            summary["spread_sum_pct"] / summary["spread_observations"]
            if summary["spread_observations"] else None
        )
        summary["rows_per_snapshot"] = (
            summary["total_rows"] / summary["snapshots_captured"]
            if summary["snapshots_captured"] else 0.0
        )
        _atomic_json(summary_path, summary)
    logger.info("snapshot timestamp=%s date=%s rows=%d gaps=%d missed_intervals=%d",
                rows[0].get("timestamp") if rows else datetime.now(IST).isoformat(),
                day.isoformat(), len(rows), len(gaps), missed)
    for gap in gaps:
        logger.warning("snapshot gap: %s", gap)
    return summary


def _record_missed_slots(day: date, count: int) -> None:
    if count < 1:
        return
    LIVE_ROOT.mkdir(parents=True, exist_ok=True)
    path = _daily_summary_path(day)
    with _exclusive_file_lock(LIVE_ROOT / ".write.lock"):
        summary = _read_json(path, {
            "date": day.isoformat(), "snapshots_attempted": 0, "snapshots_captured": 0,
            "missed_intervals": 0, "total_rows": 0, "spread_sum_pct": 0.0,
            "spread_observations": 0, "last_snapshot_at": None, "gaps": [],
        })
        summary["missed_intervals"] += count
        summary["gaps"] = (summary.get("gaps", []) + [f"missed {count} scheduled interval(s)"])[-200:]
        summary["average_spread_pct"] = (
            summary["spread_sum_pct"] / summary["spread_observations"]
            if summary["spread_observations"] else None
        )
        summary["rows_per_snapshot"] = (
            summary["total_rows"] / summary["snapshots_captured"]
            if summary["snapshots_captured"] else 0.0
        )
        _atomic_json(path, summary)


async def _get_upstox_json(path: str, params: dict[str, str]) -> dict[str, Any]:
    from app.market_data.upstox import get_upstox_client
    return await get_upstox_client()._get(path, params)


def _extract_vix(payload: dict[str, Any]) -> float | None:
    quotes = payload.get("data") or {}
    if not isinstance(quotes, dict):
        return None
    for key, value in quotes.items():
        if "india vix" not in str(key).lower() and "indiavix" not in str(key).lower():
            continue
        if isinstance(value, dict):
            for field in ("last_price", "ltp", "close_price"):
                parsed = _number(value.get(field))
                if parsed is not None and parsed > 0:
                    return float(parsed)
    return None


async def fetch_snapshot(timestamp: datetime
                         ) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch current weekly and monthly chain windows plus the India VIX quote."""
    instrument_key = registry.get_instrument_key("NIFTY")
    if not instrument_key:
        raise UpstoxRequestError("NIFTY index instrument key is unavailable.")
    gaps: list[str] = []
    parsed_chains: list[tuple[list[dict[str, Any]], list[str]]] = []
    for expiry_keyword in ("current_week", "current_month"):
        try:
            payload = await _get_upstox_json(CHAIN_PATH, {
                "instrument_key": instrument_key, "expiry_date": expiry_keyword,
            })
            rows, chain_gaps = parse_option_chain(
                payload, timestamp=timestamp, expiry=expiry_keyword,
            )
            parsed_chains.append((rows, chain_gaps))
            gaps.extend(chain_gaps)
        except (UpstoxRequestError, UpstoxTokenExpired) as exc:
            gaps.append(f"{expiry_keyword}: {exc}")
        await asyncio.sleep(.25)

    try:
        vix_payload = await _get_upstox_json(QUOTE_PATH, {
            "instrument_key": "NSE_INDEX|India VIX",
        })
        vix = _extract_vix(vix_payload)
        if vix is None:
            gaps.append("India VIX quote missing")
    except (UpstoxRequestError, UpstoxTokenExpired) as exc:
        vix = None
        gaps.append(f"India VIX: {exc}")

    combined = [row for rows, _ in parsed_chains for row in rows]
    for row in combined:
        row["india_vix"] = vix
    if combined:
        frame = pd.DataFrame(combined)
        combined = frame.drop_duplicates(
            ["timestamp", "expiry", "strike", "option_type"], keep="last"
        ).to_dict("records")
    return combined, gaps


def _write_status(status: dict[str, Any]) -> None:
    _atomic_json(STATUS_PATH, status)


def set_recorder_intent(interval_minutes: int, desired_running: bool) -> None:
    if not 1 <= interval_minutes <= 60:
        raise ValueError("interval_minutes must be between 1 and 60")
    _atomic_json(CONTROL_PATH, {"desired_running": desired_running,
                               "interval_minutes": interval_minutes})


def get_recorder_status() -> dict[str, Any]:
    status = _read_json(STATUS_PATH, {})
    control = _read_json(CONTROL_PATH, {})
    try:
        pid = int(PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pid = None
    alive = False
    if pid:
        try:
            os.kill(pid, 0)
            saved_pid = int(status.get("pid", -1))
            heartbeat = _parse_iso_datetime(status.get("updated_at"))
            alive = saved_pid == pid and heartbeat is not None and (
                datetime.now(IST) - heartbeat < timedelta(minutes=15)
            )
        except (OSError, ProcessLookupError):
            alive = False
        except (TypeError, ValueError):
            alive = False
    today = datetime.now(IST).date()
    summaries = []
    for path in LIVE_ROOT.glob("*.summary.json"):
        data = _read_json(path)
        if data:
            summaries.append(data)
    today_summary = next((item for item in summaries if item.get("date") == today.isoformat()), {})
    total_days = sum(1 for item in summaries if item.get("snapshots_captured", 0) > 0)
    spread_count = sum(int(item.get("spread_observations", 0)) for item in summaries)
    spread_sum = sum(float(item.get("spread_sum_pct", 0.0)) for item in summaries)
    status.update({
        "status": status.get("status", "STOPPED") if alive else "STOPPED",
        "running": alive,
        "desired_running": bool(control.get("desired_running", False)),
        "interval_minutes": int(control.get("interval_minutes", status.get("interval_minutes", 5))),
        "snapshots_today": int(today_summary.get("snapshots_captured", 0)),
        "missed_intervals_today": int(today_summary.get("missed_intervals", 0)),
        "rows_per_snapshot": today_summary.get("rows_per_snapshot", 0.0),
        "average_spread_pct": spread_sum / spread_count if spread_count else None,
        "total_days_recorded": total_days,
    })
    if not alive:
        status["status"] = "STOPPED"
    return status


_manager_lock = threading.Lock()


def _pid_is_running() -> bool:
    try:
        pid = int(PID_PATH.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        status = _read_json(STATUS_PATH, {})
        heartbeat = _parse_iso_datetime(status.get("updated_at"))
        return (int(status.get("pid", -1)) == pid and heartbeat is not None
                and datetime.now(IST) - heartbeat < timedelta(minutes=15))
    except (OSError, ValueError, ProcessLookupError, TypeError):
        return False


def start_recorder(interval_minutes: int = 5, *, resume: bool = False) -> dict[str, Any]:
    if not 1 <= interval_minutes <= 60:
        raise ValueError("interval_minutes must be between 1 and 60")
    LIVE_ROOT.mkdir(parents=True, exist_ok=True)
    with _manager_lock, _exclusive_file_lock(LIVE_ROOT / ".control.lock"):
        if _pid_is_running():
            current = get_recorder_status()
            if int(current.get("interval_minutes", interval_minutes)) != interval_minutes:
                raise ValueError("Recorder is already running with a different interval; stop it before changing the interval.")
            return current
        LIVE_ROOT.mkdir(parents=True, exist_ok=True)
        STOP_PATH.unlink(missing_ok=True)
        set_recorder_intent(interval_minutes, True)
        _write_status({**_read_json(STATUS_PATH, {}), "status": "STARTING",
                       "interval_minutes": interval_minutes, "updated_at": datetime.now(IST).isoformat()})
        script = ROOT / "scripts" / "record_chain.py"
        log_handle = LOG_PATH.open("a", encoding="utf-8")
        kwargs: dict[str, Any] = {"cwd": str(ROOT), "stdin": subprocess.DEVNULL,
                                  "stdout": log_handle, "stderr": subprocess.STDOUT,
                                  "close_fds": True}
        if os.name == "nt":
            kwargs["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                                       | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
        else:
            kwargs["start_new_session"] = True
        try:
            process = subprocess.Popen([sys.executable, str(script), "run",
                                        "--interval", str(interval_minutes), "--managed"], **kwargs)
        except Exception:
            log_handle.close()
            _atomic_json(CONTROL_PATH, {"desired_running": False, "interval_minutes": interval_minutes})
            raise
        log_handle.close()
        PID_PATH.write_text(str(process.pid), encoding="utf-8")
        status = _read_json(STATUS_PATH, {})
        status.update(pid=process.pid, status="STARTING", running=True,
                      updated_at=datetime.now(IST).isoformat())
        _write_status(status)
        result = get_recorder_status()
        result.update(status="STARTING", running=True, interval_minutes=interval_minutes,
                      desired_running=True, resumed=resume)
        return result


def stop_recorder() -> dict[str, Any]:
    LIVE_ROOT.mkdir(parents=True, exist_ok=True)
    with _manager_lock, _exclusive_file_lock(LIVE_ROOT / ".control.lock"):
        control = _read_json(CONTROL_PATH, {"interval_minutes": 5})
        _atomic_json(CONTROL_PATH, {**control, "desired_running": False})
        if _pid_is_running():
            STOP_PATH.touch()
            status = _read_json(STATUS_PATH, {})
            status.update(status="STOPPING", updated_at=datetime.now(IST).isoformat())
            _write_status(status)
    return get_recorder_status()


def resume_recorder_if_requested() -> dict[str, Any] | None:
    control = _read_json(CONTROL_PATH, {})
    if not control.get("desired_running") or _pid_is_running():
        return None
    return start_recorder(int(control.get("interval_minutes", 5)), resume=True)


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
        return _as_ist(parsed)
    except ValueError:
        return None


async def run_recorder(interval_minutes: int = 5) -> None:
    LIVE_ROOT.mkdir(parents=True, exist_ok=True)
    STOP_PATH.unlink(missing_ok=True)
    holidays = configured_holidays()
    previous_status = _read_json(STATUS_PATH, {})
    last_slot = _parse_iso_datetime(previous_status.get("last_scheduled_for"))
    _write_status({**previous_status, "status": "RUNNING", "running": True,
                   "pid": os.getpid(), "interval_minutes": interval_minutes,
                   "started_at": datetime.now(IST).isoformat(),
                   "updated_at": datetime.now(IST).isoformat(), "error": None})
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")

    stopping = False
    def request_stop(_signum: int, _frame: Any) -> None:
        nonlocal stopping
        stopping = True
        control = _read_json(CONTROL_PATH, {"interval_minutes": interval_minutes})
        set_recorder_intent(int(control.get("interval_minutes", interval_minutes)), False)
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(signum, request_stop)
        except (ValueError, OSError):
            pass

    try:
        while not stopping and not STOP_PATH.exists():
            control = _read_json(CONTROL_PATH, {})
            if not control.get("desired_running", False):
                break
            now = datetime.now(IST)
            candidate = next_snapshot_at(now, interval_minutes, holidays)
            if last_slot and last_slot.date() == candidate.date() and candidate <= last_slot:
                candidate = last_slot + timedelta(minutes=interval_minutes)
                if not is_market_open(candidate, holidays):
                    candidate = next_snapshot_at(candidate, interval_minutes, holidays)
            while datetime.now(IST) < candidate and not stopping and not STOP_PATH.exists():
                status = _read_json(STATUS_PATH, {})
                status.update(status="WAITING", running=True, interval_minutes=interval_minutes,
                              next_snapshot_at=candidate.isoformat(),
                              updated_at=datetime.now(IST).isoformat())
                _write_status(status)
                await asyncio.sleep(min(5.0, max(.1, (candidate - datetime.now(IST)).total_seconds())))
                control = _read_json(CONTROL_PATH, {})
                if not control.get("desired_running", False):
                    stopping = True
            if stopping or STOP_PATH.exists():
                break
            actual = datetime.now(IST)
            missed = detect_missed_intervals(
                last_slot if last_slot and last_slot.date() == actual.date() else None,
                actual, interval_minutes,
            )
            if missed:
                _record_missed_slots(actual.date(), missed)
                logger.warning("missed_intervals date=%s count=%d", actual.date(), missed)
            scheduled_for = candidate
            last_slot = scheduled_for
            status = _read_json(STATUS_PATH, {})
            status.update(status="RUNNING", running=True,
                          last_scheduled_for=scheduled_for.isoformat(),
                          last_attempt_at=actual.isoformat(), updated_at=actual.isoformat())
            _write_status(status)
            gaps: list[str] = []
            rows: list[dict[str, Any]] = []
            try:
                rows, gaps = await fetch_snapshot(actual)
            except (UpstoxRequestError, UpstoxTokenExpired) as exc:
                gaps.append(str(exc))
            except Exception as exc:  # Keep the long-running recorder alive after a malformed response.
                logger.exception("Unexpected option-chain snapshot failure")
                gaps.append(f"unexpected snapshot error: {exc}")
            summary = _summary_snapshot(actual.date(), rows, gaps, missed=0)
            status = _read_json(STATUS_PATH, {})
            status.update(status="RUNNING", running=True,
                          last_snapshot_at=summary.get("last_snapshot_at"),
                          last_attempt_at=actual.isoformat(), last_snapshot_rows=len(rows),
                          snapshots_today=summary.get("snapshots_captured", 0),
                          missed_intervals_today=summary.get("missed_intervals", 0),
                          rows_per_snapshot=summary.get("rows_per_snapshot", 0.0),
                          error=gaps[-1] if not rows and gaps else None,
                          updated_at=datetime.now(IST).isoformat())
            _write_status(status)
    finally:
        status = _read_json(STATUS_PATH, {})
        status.update(status="STOPPED", running=False, stopped_at=datetime.now(IST).isoformat(),
                      updated_at=datetime.now(IST).isoformat())
        _write_status(status)
        STOP_PATH.unlink(missing_ok=True)
        try:
            if PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass


def recorder_status_line() -> str:
    status = get_recorder_status()
    return (f"Recorder {status['status']} | last snapshot {status.get('last_snapshot_at') or '—'} | "
            f"snapshots today {status['snapshots_today']} | days {status['total_days_recorded']} | "
            f"avg spread {status['average_spread_pct'] if status['average_spread_pct'] is not None else '—'}%")
