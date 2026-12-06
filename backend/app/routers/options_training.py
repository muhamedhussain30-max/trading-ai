"""Controls for the pooled options model, independent of index direction training."""
from __future__ import annotations

import json
import logging
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.options.pooled_training import (OptionsDataSource, OptionsTrainingInterrupted,
    STATUS_ROOT, get_status, load_config, options_dataset_hash, train_options_model,
    options_params_hash, _write_status)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/options-model", tags=["options-model"])
_lock = threading.Lock()
_worker: threading.Thread | None = None
_stop: threading.Event | None = None


class OptionsStart(BaseModel):
    timeframe: str = Field(default="1d", min_length=2, max_length=3)
    underlyings: list[str] = Field(default_factory=lambda: ["NIFTY", "BANKNIFTY", "FINNIFTY"])
    force_retrain: bool = False
    resume_anyway: bool = False
    start_fresh: bool = False


class OptionsReset(BaseModel):
    timeframe: str = "1d"
    confirm: bool = False


def _records_path(timeframe: str) -> Path:
    return STATUS_ROOT / f"OPTIONS_{timeframe}_records.json"


def _read_records(timeframe: str) -> dict[str, Any]:
    try:
        data = json.loads(_records_path(timeframe).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"promoted": [], "attempts": []}
    except (OSError, ValueError):
        return {"promoted": [], "attempts": []}


def _save_records(timeframe: str, records: dict[str, Any]) -> None:
    STATUS_ROOT.mkdir(parents=True, exist_ok=True)
    _records_path(timeframe).write_text(json.dumps(records, indent=2, default=str), encoding="utf-8")


@router.get("/status")
def options_training_status(timeframe: str = "1d"):
    status = get_status(timeframe)
    active_states = {"FETCHING_OPTIONS", "VALIDATING", "BUILDING_CONTRACT_FEATURES", "BUILDING_TARGETS", "SPLITTING", "TRAINING", "EVALUATING", "PROMOTION", "BACKTEST", "STOPPING"}
    if status.get("status") in active_states and (_worker is None or not _worker.is_alive()):
        checkpoint_meta = STATUS_ROOT / "checkpoints" / f"OPTIONS_{timeframe}.ubj.meta.json"
        try:
            saved = json.loads(checkpoint_meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if saved:
            status.update(status="STOPPED", stage="TRAINING", completed_rounds=saved.get("rounds_done", 0), detail=f"Stopped at round {saved.get('rounds_done', 0)} - Start will resume from round {saved.get('rounds_done', 0)}.")
        else:
            status.update(status="STOPPED", detail="Stopped during data fetching. Completed daily chunks are cached and will be skipped on restart.")
        _write_status(status)
    records = _read_records(timeframe)
    status.update(trained_count=len(records["promoted"]), promoted_runs=records["promoted"], attempts=records["attempts"][-100:])
    return status


@router.post("/start")
def start_options_training(request: OptionsStart):
    global _worker, _stop
    config = load_config()
    if request.timeframe not in {"5m", "15m", "1h", "1d"}:
        raise HTTPException(status_code=400, detail="Supported options model timeframes: 5m, 15m, 1h, 1d")
    underlyings = sorted(set(item.upper() for item in request.underlyings))
    if not underlyings or any(item not in config.get("pooled_underlyings", config["underlyings"]) for item in underlyings):
        raise HTTPException(status_code=400, detail="Select one or more configured underlyings.")
    with _lock:
        if _worker is not None and _worker.is_alive():
            raise HTTPException(status_code=409, detail="Options model training is already running.")
        timeframe = request.timeframe
        status = get_status(timeframe)
        records = _read_records(timeframe)
        ckpt_meta = STATUS_ROOT / "checkpoints" / f"OPTIONS_{timeframe}.ubj.meta.json"
        ckpt = STATUS_ROOT / "checkpoints" / f"OPTIONS_{timeframe}.ubj"
        metadata = {}
        try:
            metadata = json.loads(ckpt_meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if request.force_retrain:
            ckpt.unlink(missing_ok=True)
            ckpt_meta.unlink(missing_ok=True)
            metadata = {}
        if request.start_fresh:
            ckpt.unlink(missing_ok=True)
            ckpt_meta.unlink(missing_ok=True)
            metadata = {}
        _stop = threading.Event()
        stop = _stop
        status.update(status="FETCHING_OPTIONS", stage="FETCHING_OPTIONS",
                      detail="Starting pooled options data load.", error=None, metrics=None,
                      gate_reasons=[], completed_rounds=int(metadata.get("rounds_done", 0)),
                      total_rounds=300, updated_at=datetime.now(timezone.utc).isoformat())
        _write_status(status)

        def publish(**updates: Any) -> None:
            current = get_status(timeframe)
            previous = current.get("stage")
            current.update(updates, timeframe=timeframe, underlyings=underlyings, updated_at=datetime.now(timezone.utc).isoformat())
            active_stages = {"FETCHING_OPTIONS", "VALIDATING", "BUILDING_CONTRACT_FEATURES", "BUILDING_TARGETS", "SPLITTING", "TRAINING", "EVALUATING", "PROMOTION", "BACKTEST", "STOPPING"}
            if updates.get("stage") in active_stages and "status" not in updates:
                current["status"] = updates["stage"]
            if updates.get("detail"):
                logs = list(current.get("logs", []))
                logs.append({"at": current["updated_at"], "stage": current.get("stage"), "detail": updates["detail"]})
                current["logs"] = logs[-200:]
            if previous and previous != current.get("stage"):
                current["stage_complete"] = previous
            order = ["FETCHING_OPTIONS", "VALIDATING", "BUILDING_CONTRACT_FEATURES", "BUILDING_TARGETS", "SPLITTING", "TRAINING", "EVALUATING", "PROMOTION", "BACKTEST", "DONE"]
            stage = current.get("stage")
            if stage in order and stage != "DONE":
                current["next_step"] = f"{order[order.index(stage) + 1]} - Continue pooled options model workflow."
            _write_status(current)

        def run() -> None:
            started = datetime.now(timezone.utc)
            try:
                source = OptionsDataSource()
                raw, data_table = source.load(underlyings, timeframe, stop, publish)
                publish(data_table=data_table)
                if stop.is_set():
                    publish(status="STOPPED", detail="Stopped after the current data chunk; completed chunks are cached and will be skipped on restart.", stage="FETCHING_OPTIONS", stopped_at=datetime.now(timezone.utc).isoformat())
                    return
                raw_hash = options_dataset_hash(raw)
                old_record = next((r for r in records["promoted"] if r.get("data_hash") == raw_hash and r.get("underlyings") == underlyings), None)
                if old_record and not request.force_retrain:
                    publish(status="DUPLICATE_DATA", stage="DONE", detail="Same data as last run. Retrain anyway?", existing_run=old_record, data_table=data_table)
                    return
                if ckpt.exists() and not request.start_fresh and metadata:
                    stale = metadata.get("data_hash") != raw_hash or metadata.get("params_hash") != options_params_hash(timeframe)
                    if stale and not request.resume_anyway:
                        publish(status="CHECKPOINT_STALE", stage="TRAINING", detail="checkpoint is stale; choose Resume anyway or Start fresh.", stale_reason="Options data or parameters changed.", completed_rounds=metadata.get("rounds_done", 0))
                        return
                rounds = int(metadata.get("rounds_done", 0)) if ckpt.exists() and not request.start_fresh else 0
                metrics = train_options_model(raw, timeframe, stop, publish, resume_rounds=rounds, resume_anyway=request.resume_anyway, run_execution_controls=True)
                entry = {"trained_at": datetime.now(timezone.utc).isoformat(), "data_hash": raw_hash, "underlyings": underlyings, "metrics": metrics}
                if metrics.get("accepted"):
                    records["promoted"].append(entry)
                else:
                    records["attempts"].append({**entry, "reasons": metrics.get("reasons", [])})
                _save_records(timeframe, records)
                publish(status="DONE" if metrics.get("accepted") else "REJECTED", stage="DONE", detail="Options model promoted." if metrics.get("accepted") else "Options model rejected by validation gates.", metrics=metrics, gate_reasons=metrics.get("reasons", []), trained_count=len(records["promoted"]), elapsed_seconds=(datetime.now(timezone.utc)-started).total_seconds(), data_table=data_table, finished_at=datetime.now(timezone.utc).isoformat())
            except OptionsTrainingInterrupted:
                meta = {}
                try: meta = json.loads(ckpt_meta.read_text(encoding="utf-8"))
                except (OSError, ValueError): pass
                rounds = meta.get("rounds_done", 0)
                publish(status="STOPPED", stage="TRAINING", completed_rounds=rounds, detail=f"Stopped at round {rounds} - Start will resume from round {rounds}.", stopped_at=datetime.now(timezone.utc).isoformat())
            except Exception as exc:
                logger.exception("Pooled options training failed")
                publish(status="FAILED", stage="FAILED", detail="Options training failed. Start will retry from the last checkpoint.", error=str(exc), traceback=traceback.format_exc())

        _worker = threading.Thread(target=run, name=f"options-train-{timeframe}", daemon=True)
        _worker.start()
    return {"status": "FETCHING_OPTIONS", "timeframe": request.timeframe, "underlyings": underlyings}


@router.post("/stop")
def stop_options_training():
    if _worker is None or not _worker.is_alive() or _stop is None:
        raise HTTPException(status_code=409, detail="No options model training job is running.")
    _stop.set()
    return {"status": "STOPPING", "detail": "Stop requested; current data chunk or boosting round will finish."}


@router.post("/reset")
def reset_options_training(request: OptionsReset):
    global _worker
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Confirmation required to reset the options checkpoint.")
    if _worker is not None and _worker.is_alive():
        raise HTTPException(status_code=409, detail="Stop options model training before resetting its checkpoint.")
    ckpt_dir = STATUS_ROOT / "checkpoints"
    (ckpt_dir / f"OPTIONS_{request.timeframe}.ubj").unlink(missing_ok=True)
    (ckpt_dir / f"OPTIONS_{request.timeframe}.ubj.meta.json").unlink(missing_ok=True)
    status = get_status(request.timeframe)
    status.update(status="IDLE", stage=None, detail="Options model checkpoint cleared.", completed_rounds=0, total_rounds=300, checkpoint=None)
    _write_status(status)
    return {"status": "IDLE", "detail": "Options model checkpoint cleared."}
