from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_tasks: dict[str, asyncio.Task] = {}
_training_locks: dict[str, threading.Lock] = {}
_training_locks_guard = threading.Lock()


def acquire_training_lock(key: str) -> bool:
    """Claim a symbol/timeframe training slot across manual and automatic jobs."""
    with _training_locks_guard:
        lock = _training_locks.setdefault(key, threading.Lock())
    return lock.acquire(blocking=False)


def release_training_lock(key: str) -> None:
    """Release a claimed symbol/timeframe training slot."""
    with _training_locks_guard:
        lock = _training_locks.get(key)
    if lock and lock.locked():
        lock.release()


def _status_path(key: str) -> Path:
    root = Path(__file__).resolve().parents[3] / "data" / "training_status"
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{key}.json"


def get_training_status(symbol: str, timeframe: str) -> dict[str, Any]:
    key = f"{symbol.upper()}_{timeframe}"
    path = _status_path(key)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {"symbol": symbol.upper(), "timeframe": timeframe, "status": "NOT_STARTED"}


def _training_records_path(symbol: str, timeframe: str) -> Path:
    return _status_path(f"{symbol.upper()}_{timeframe}").with_name(f"{symbol.upper()}_{timeframe}_records.json")


def get_training_records(symbol: str, timeframe: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(_training_records_path(symbol, timeframe).read_text(encoding="utf-8"))
        if isinstance(data, list):  # legacy format: all completed runs were counted
            return data
        return data.get("promoted", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []


def get_training_attempts(symbol: str, timeframe: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(_training_records_path(symbol, timeframe).read_text(encoding="utf-8"))
        return data.get("attempts", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []


def _write_training_ledger(symbol: str, timeframe: str, promoted: list[dict[str, Any]],
                           attempts: list[dict[str, Any]]) -> None:
    _training_records_path(symbol, timeframe).write_text(
        json.dumps({"promoted": promoted, "attempts": attempts}, indent=2), encoding="utf-8")


def record_trained_dataset(symbol: str, timeframe: str, data_hash: str,
                           params_hash: str, rows: int, trained_at: str) -> list[dict[str, Any]]:
    records = get_training_records(symbol, timeframe)
    identity = f"{data_hash}:{params_hash}"
    if not any(item.get("identity") == identity for item in records):
        records.append({"identity": identity, "data_hash": data_hash, "params_hash": params_hash,
                        "rows": rows, "trained_at": trained_at})
        _write_training_ledger(symbol, timeframe, records, get_training_attempts(symbol, timeframe))
    return records


def record_training_attempt(symbol: str, timeframe: str, entry: dict[str, Any]) -> list[dict[str, Any]]:
    attempts = get_training_attempts(symbol, timeframe)
    attempts.append(entry)
    _write_training_ledger(symbol, timeframe, get_training_records(symbol, timeframe), attempts)
    return attempts


def _write_status(key: str, value: dict[str, Any]) -> None:
    path = _status_path(key)
    # Unique per writer: manual progress and automatic collection can update
    # this status concurrently on Windows, where a shared .tmp rename can fail.
    tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(value, indent=2, default=str), encoding="utf-8")
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.01)
    finally:
        tmp.unlink(missing_ok=True)


def schedule_model_training(symbol: str, timeframe: str, asset_class: str) -> None:
    """Queue training after collection; each symbol/timeframe has one worker."""
    sym = symbol.upper()
    key = f"{sym}_{timeframe}"
    if asset_class == "options":
        _write_status(key, {"symbol": sym, "timeframe": timeframe, "status": "INSUFFICIENT_FEATURES",
                            "message": "Option contract features are not yet compatible with the stock OHLCV model schema."})
        return
    if timeframe == "1M":
        _write_status(key, {"symbol": sym, "timeframe": timeframe, "status": "UNSUPPORTED_TIMEFRAME",
                            "message": "Monthly candles are stored but no monthly model key is registered."})
        return
    task = _tasks.get(key)
    if task and not task.done():
        return
    _tasks[key] = asyncio.create_task(_train_if_needed(sym, timeframe, asset_class))


async def _train_if_needed(symbol: str, timeframe: str, asset_class: str) -> None:
    from app.data_collection.collector import get_collector, MIN_CANDLES_FOR_TRAINING
    from app.models.xgboost_model import model_registry

    key = f"{symbol}_{timeframe}"
    status = get_training_status(symbol, timeframe)
    df = get_collector().get_stored_dataframe(symbol, timeframe)
    minimum = max(200, MIN_CANDLES_FOR_TRAINING.get(timeframe, 300))
    if len(df) < minimum:
        _write_status(key, {"symbol": symbol, "timeframe": timeframe, "status": "INSUFFICIENT_DATA",
                            "rows": len(df), "minimum_rows": minimum})
        return

    from app.models.training import dataset_hash, default_xgb_params, training_params_hash
    data_hash = dataset_hash(df)
    params_hash = training_params_hash(default_xgb_params())
    records = get_training_records(symbol, timeframe)
    attempts = get_training_attempts(symbol, timeframe)
    identity = f"{data_hash}:{params_hash}"
    if any(item.get("identity") == identity for item in [*records, *attempts]):
        return

    prior_rows = int(status.get("dataset_rows", 0) or 0)
    if prior_rows and len(df) < prior_rows + 100:
        return

    model_name = f"xgb_{symbol.lower()}_{timeframe}"
    if not acquire_training_lock(model_name):
        return

    try:
        _write_status(key, {"symbol": symbol, "timeframe": timeframe, "status": "TRAINING",
                            "rows": len(df), "started_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()})
        from app.models.training import train_model
        model_dir = model_registry._models_dir()
        metrics = await asyncio.to_thread(train_model, df, model_name, str(model_dir))
        if metrics.get("accepted"):
            records = record_trained_dataset(symbol, timeframe, data_hash, params_hash, len(df),
                                             __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat())
            model_registry.reload()
            state = "MODEL_READY"
        else:
            record_training_attempt(symbol, timeframe, {"identity": f"{data_hash}:{params_hash}",
                "data_hash": data_hash, "params_hash": params_hash, "rows": len(df),
                "trained_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
                "test_rows": metrics.get("test_rows", 0), "reasons": metrics.get("gate_reasons", []),
                "gate_results": metrics.get("gate_results", {}), "metrics": metrics})
            records = get_training_records(symbol, timeframe)
            state = "CANDIDATE_REJECTED"
        _write_status(key, {"symbol": symbol, "timeframe": timeframe, "status": state,
                            "dataset_rows": len(df), "metrics": metrics,
                            "trained_dataset_count": len(records),
                            "trained_rows_total": sum(int(item.get("rows", 0)) for item in records),
                            "training_attempts": get_training_attempts(symbol, timeframe)})
    except Exception as exc:
        logger.exception("Automatic training failed for %s/%s", symbol, timeframe)
        _write_status(key, {"symbol": symbol, "timeframe": timeframe, "status": "TRAINING_FAILED",
                            "dataset_rows": len(df), "error": str(exc)})
    finally:
        release_training_lock(model_name)
