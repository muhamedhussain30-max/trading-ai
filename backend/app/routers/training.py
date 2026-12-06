"""Manual, resumable model-training controls for the local dashboard."""
from __future__ import annotations

import json
import logging
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.market_data.instruments import registry
from app.training.service import (_status_path, _write_status, acquire_training_lock,
    get_training_attempts, get_training_records, get_training_status,
    record_trained_dataset, record_training_attempt, release_training_lock)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/training", tags=["training"])
_lock = threading.Lock()
_worker: Optional[threading.Thread] = None
_stop_event: Optional[threading.Event] = None


class TrainingRequest(BaseModel):
    symbol: str = Field(default="NIFTY", min_length=1, max_length=30)
    timeframe: str = Field(default="1d", min_length=2, max_length=3)
    resume_anyway: bool = False
    start_fresh: bool = False
    threshold_mode: str = "fixed"
    threshold_pct: float = 0.5
    atr_k: float = 0.5


class ResetRequest(BaseModel):
    symbol: str = Field(default="NIFTY", min_length=1, max_length=30)
    timeframe: str = Field(default="1d", min_length=2, max_length=3)
    confirm: bool = False


def _key(symbol: str, timeframe: str) -> str:
    return f"{symbol.upper()}_{timeframe}"


def _checkpoint_paths(symbol: str, timeframe: str) -> tuple[Path, Path]:
    folder = _status_path(_key(symbol, timeframe)).parent / "checkpoints"
    stem = f"{symbol.upper()}_{timeframe}"
    return folder / f"{stem}.ubj", folder / f"{stem}.json"


def _read_checkpoint(path: Path) -> Optional[dict]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@router.get("/status")
def training_status(symbol: str = "NIFTY", timeframe: str = "1d"):
    global _worker
    symbol = symbol.upper()
    if not registry.get(symbol) or timeframe not in {"5m", "15m", "1h", "1d"}:
        raise HTTPException(status_code=400, detail="Unknown instrument or unsupported timeframe.")
    status = get_training_status(symbol, timeframe)
    records = get_training_records(symbol, timeframe)
    status["trained_dataset_count"] = len(records)
    status["trained_rows_total"] = sum(int(item.get("rows", 0)) for item in records)
    status["trained_records"] = records
    status["training_attempts"] = get_training_attempts(symbol, timeframe)[-100:]
    if status.get("status") in {"RUNNING", "STOPPING", "PREPARING_DATA"} and (_worker is None or not _worker.is_alive()):
        model_path, meta_path = _checkpoint_paths(symbol, timeframe)
        checkpoint = _read_checkpoint(meta_path)
        if model_path.exists() and checkpoint:
            status.update(status="STOPPED", stage="TRAINING",
                          completed_rounds=checkpoint.get("rounds_done", 0),
                          detail=f"Stopped at round {checkpoint.get('rounds_done', 0)} - Start will resume from round {checkpoint.get('rounds_done', 0)}.",
                          checkpoint=checkpoint)
            _write_status(_key(symbol, timeframe), status)
    return status


@router.get("/preview")
def training_preview(symbol: str = "NIFTY", timeframe: str = "1d",
                     threshold_mode: str = "fixed", threshold_pct: float = 0.5,
                     atr_k: float = 0.5):
    symbol = symbol.upper()
    if not registry.get(symbol) or timeframe not in {"5m", "15m", "1h", "1d"}:
        raise HTTPException(status_code=400, detail="Unknown instrument or unsupported timeframe.")
    if threshold_mode not in {"fixed", "atr"} or threshold_pct <= 0 or atr_k <= 0:
        raise HTTPException(status_code=400, detail="Invalid label threshold configuration.")
    from app.data_collection.collector import get_collector
    from app.models.training import preview_label_distribution
    df = get_collector().get_stored_dataframe(symbol, timeframe)
    preview = preview_label_distribution(df, threshold_mode, threshold_pct, atr_k)
    return {"symbol": symbol, "timeframe": timeframe, "threshold_mode": threshold_mode,
            "threshold_pct": threshold_pct, "atr_k": atr_k, **preview}


@router.post("/start")
def start_training(request: TrainingRequest):
    global _worker, _stop_event
    symbol, timeframe = request.symbol.upper(), request.timeframe
    if not registry.get(symbol):
        raise HTTPException(status_code=400, detail=f"Unknown instrument: {symbol}")
    if timeframe not in {"5m", "15m", "1h", "1d"}:
        raise HTTPException(status_code=400, detail="Supported training timeframes: 5m, 15m, 1h, 1d")
    if request.threshold_mode not in {"fixed", "atr"} or request.threshold_pct <= 0 or request.atr_k <= 0:
        raise HTTPException(status_code=400, detail="Invalid label threshold configuration.")

    with _lock:
        if _worker is not None and _worker.is_alive():
            raise HTTPException(status_code=409, detail="A training job is already running.")
        from app.data_collection.collector import get_collector
        from app.models.training import (checkpoint_stale_reason, dataset_hash,
            default_xgb_params, training_params_hash)

        df = get_collector().get_stored_dataframe(symbol, timeframe)
        key = _key(symbol, timeframe)
        model_path, meta_path = _checkpoint_paths(symbol, timeframe)
        metadata = _read_checkpoint(meta_path)
        checkpoint_exists = model_path.exists() or meta_path.exists()
        params_hash = training_params_hash(default_xgb_params(), threshold_pct=request.threshold_pct,
                                           threshold_mode=request.threshold_mode, atr_k=request.atr_k)
        current_data_hash = dataset_hash(df)
        records = get_training_records(symbol, timeframe)
        attempts = get_training_attempts(symbol, timeframe)
        identity = f"{current_data_hash}:{params_hash}"
        if any(item.get("identity") == identity for item in [*records, *attempts]):
            raise HTTPException(status_code=409, detail="This exact dataset and training configuration has already been trained.")
        stale_reason = checkpoint_stale_reason(metadata, model_path.exists(), params_hash, current_data_hash) if checkpoint_exists and not request.start_fresh else None
        if checkpoint_exists and not request.start_fresh:
            if stale_reason and not request.resume_anyway:
                raise HTTPException(status_code=409, detail={"checkpoint_stale": True,
                    "message": "Checkpoint is stale. Choose Resume anyway or Start fresh.",
                    "reason": stale_reason, "rounds_done": metadata.get("rounds_done") if metadata else None})

        model_name = f"xgb_{symbol.lower()}_{timeframe}"
        if not acquire_training_lock(model_name):
            raise HTTPException(status_code=409, detail="Automatic or manual training is already running for this model.")

        if request.start_fresh:
            model_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            metadata = None
        resume_rounds = int(metadata.get("rounds_done", 0)) if metadata and model_path.exists() else 0

        _stop_event = threading.Event()
        stop_event = _stop_event

        def publish(**updates):
            current = get_training_status(symbol, timeframe)
            current.update(updates)
            current.update(symbol=symbol, timeframe=timeframe, updated_at=datetime.now(timezone.utc).isoformat())
            _write_status(key, current)

        def run():
            try:
                from app.models.training import TrainingInterrupted, train_model
                from app.models.xgboost_model import model_registry

                publish(status="RUNNING", stage="LOADING_DATA", stage_complete=None,
                        next_step="BUILDING_FEATURES - Compute technical indicators.",
                        detail="Loading locally stored candles.", dataset_rows=len(df), error=None, traceback=None,
                        completed_rounds=resume_rounds, total_rounds=300,
                        checkpoint=metadata, resume_anyway=bool(stale_reason and request.resume_anyway))
                if stop_event.is_set():
                    publish(status="STOPPED", detail=f"Stopped before training at round {resume_rounds}.")
                    return
                if len(df) < 200:
                    raise ValueError(f"Only {len(df)} stored candles; at least 200 are required.")

                def stage_update(stage_name, detail, **extra):
                    current = get_training_status(symbol, timeframe)
                    previous = current.get("stage")
                    if isinstance(extra.get("data_fetched"), dict):
                        extra["data_fetched"].update(symbol=symbol, timeframe=timeframe)
                    current.update(status="RUNNING", stage=stage_name, detail=detail, **extra)
                    if previous and previous != stage_name:
                        current["stage_complete"] = previous
                    next_map = {
                        "BUILDING_FEATURES": "BUILDING_TARGETS - Create future-return labels.",
                        "BUILDING_TARGETS": "SPLITTING - Create chronological splits and embargo.",
                        "SPLITTING": "TRAINING - Fit the classifier in checkpointed rounds.",
                        "TRAINING": "EVALUATING - Calculate holdout and walk-forward metrics.",
                        "EVALUATING": "PROMOTION - Compare against baseline and incumbent.",
                        "PROMOTION": "DONE - Save report and finalize model status.",
                    }
                    current["next_step"] = next_map.get(stage_name)
                    current["updated_at"] = datetime.now(timezone.utc).isoformat()
                    _write_status(key, current)

                started = datetime.now(timezone.utc)

                def progress(round_number, total, train_loss, valid_loss, checkpoint_time, elapsed):
                    remaining = max(0, total - round_number)
                    current = get_training_status(symbol, timeframe)
                    loss_history = list(current.get("loss_history", []))
                    if train_loss is not None or valid_loss is not None:
                        loss_history.append({"round": round_number, "train": train_loss, "valid": valid_loss})
                    publish(status="STOPPING" if stop_event.is_set() else "RUNNING", stage="TRAINING",
                            detail=f"Fold final split - round {round_number} / {total}.",
                            completed_rounds=round_number, total_rounds=total,
                            train_mlogloss=train_loss, valid_mlogloss=valid_loss,
                            elapsed_seconds=elapsed,
                            eta_seconds=(elapsed / round_number * remaining if round_number else None),
                            loss_history=loss_history[-300:],
                            last_checkpoint_at=checkpoint_time or get_training_status(symbol, timeframe).get("last_checkpoint_at"))

                model_name = f"xgb_{symbol.lower()}_{timeframe}"
                metrics = train_model(df, model_name, str(model_registry._models_dir()),
                    stop_event=stop_event, progress_callback=progress, stage_callback=stage_update,
                    checkpoint_path=str(model_path), checkpoint_metadata={"symbol": symbol, "timeframe": timeframe},
                    resume_rounds=resume_rounds, threshold_pct=request.threshold_pct,
                    threshold_mode=request.threshold_mode, atr_k=request.atr_k)
                if metrics.get("accepted"):
                    model_registry.reload()
                finished_at = datetime.now(timezone.utc).isoformat()
                if metrics.get("accepted"):
                    records = record_trained_dataset(symbol, timeframe, current_data_hash, params_hash,
                                                     len(df), finished_at)
                    attempts = get_training_attempts(symbol, timeframe)
                else:
                    attempt = {"identity": identity, "data_hash": current_data_hash,
                        "params_hash": params_hash, "rows": len(df), "trained_at": finished_at,
                        "test_rows": metrics.get("test_rows", 0),
                        "reasons": metrics.get("gate_reasons", []),
                        "gate_results": metrics.get("gate_results", {}), "metrics": metrics}
                    attempts = record_training_attempt(symbol, timeframe, attempt)
                    records = get_training_records(symbol, timeframe)
                publish(status="DONE" if metrics.get("accepted") else "CANDIDATE_REJECTED", stage="DONE",
                        stage_complete="PROMOTION", next_step=None,
                        detail="Training complete; validated candidate promoted." if metrics.get("accepted")
                        else "Training complete; candidate did not pass the validation gates.",
                        dataset_rows=len(df), metrics=metrics, completed_rounds=metrics.get("rounds_trained", 300), total_rounds=300,
                        walk_forward=metrics.get("walk_forward", []),
                        finished_at=finished_at, trained_dataset_count=len(records),
                        trained_rows_total=sum(int(item.get("rows", 0)) for item in records),
                        trained_records=records, elapsed_seconds=(datetime.now(timezone.utc)-started).total_seconds())
                publish(training_attempts=attempts[-100:])
            except TrainingInterrupted:
                checkpoint = _read_checkpoint(meta_path) or {}
                rounds = int(checkpoint.get("rounds_done", resume_rounds))
                publish(status="STOPPED", stage="TRAINING", completed_rounds=rounds, total_rounds=300,
                        detail=f"Stopped at round {rounds} - Start will resume from round {rounds}.", checkpoint=checkpoint,
                        stopped_at=datetime.now(timezone.utc).isoformat())
            except Exception as exc:
                logger.exception("Manual model training failed for %s/%s", symbol, timeframe)
                publish(status="FAILED", stage="FAILED", detail="Training failed. Start will retry from the last valid checkpoint.",
                        error=str(exc), traceback=traceback.format_exc(), finished_at=datetime.now(timezone.utc).isoformat())
            finally:
                release_training_lock(model_name)

        _worker = threading.Thread(target=run, name=f"train-{symbol}-{timeframe}", daemon=True)
        _worker.start()
    return {"status": "RUNNING", "symbol": symbol, "timeframe": timeframe,
            "resume_from_round": resume_rounds, "checkpoint_stale_override": bool(stale_reason and request.resume_anyway)}


@router.post("/stop")
def stop_training():
    if _worker is None or not _worker.is_alive() or _stop_event is None:
        raise HTTPException(status_code=409, detail="No training job is running.")
    _stop_event.set()
    return {"status": "STOPPING", "detail": "Stop requested; the current boosting round will finish and checkpoint."}


@router.post("/reset")
def reset_training(request: ResetRequest):
    if not request.confirm:
        raise HTTPException(status_code=400, detail="Confirmation is required to delete the saved checkpoint.")
    if not registry.get(request.symbol.upper()) or request.timeframe not in {"5m", "15m", "1h", "1d"}:
        raise HTTPException(status_code=400, detail="Unknown instrument or unsupported timeframe.")
    if _worker is not None and _worker.is_alive():
        raise HTTPException(status_code=409, detail="Stop the active training job before resetting its checkpoint.")
    model_path, meta_path = _checkpoint_paths(request.symbol, request.timeframe)
    model_path.unlink(missing_ok=True)
    meta_path.unlink(missing_ok=True)
    status = get_training_status(request.symbol, request.timeframe)
    status.update(status="IDLE", stage=None, detail="Checkpoint cleared. Start will train from round 0.",
                  completed_rounds=0, total_rounds=300, checkpoint=None)
    _write_status(_key(request.symbol, request.timeframe), status)
    return {"status": "IDLE", "detail": "Training checkpoint deleted."}
