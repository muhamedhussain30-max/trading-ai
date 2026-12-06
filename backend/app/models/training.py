"""Time-series-aware XGBoost training, checkpointing, and validation."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score, classification_report, confusion_matrix, f1_score,
    log_loss, precision_score, recall_score, roc_auc_score,
)
from sklearn.preprocessing import label_binarize
from xgboost import XGBClassifier

from app.indicators.features import FEATURE_COLUMNS, build_feature_dataframe, build_target

logger = logging.getLogger(__name__)
TOTAL_ROUNDS = 300


class TrainingInterrupted(Exception):
    """Raised after a cooperative stop has been checkpointed."""


def default_xgb_params() -> Dict[str, Any]:
    """Return the stable training configuration used by both UI and CLI."""
    return {
        "n_estimators": TOTAL_ROUNDS, "max_depth": 3, "learning_rate": 0.05,
        "subsample": 0.8, "colsample_bytree": 0.8, "use_label_encoder": False,
        "min_child_weight": 5, "reg_lambda": 1.0,
        "eval_metric": "mlogloss", "random_state": 42, "n_jobs": -1,
        "objective": "multi:softprob", "num_class": 3,
    }


def stable_hash(value: Any) -> str:
    """Hash JSON-compatible values deterministically."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(raw).hexdigest()


def dataset_hash(df: pd.DataFrame) -> str:
    """Hash every candle so identical boundaries cannot hide changed data."""
    row_hashes = pd.util.hash_pandas_object(df, index=True, categorize=True).values
    digest = hashlib.sha256()
    digest.update(json.dumps([str(column) for column in df.columns], separators=(",", ":")).encode())
    digest.update(row_hashes.tobytes())
    return digest.hexdigest()


def training_params_hash(
    params: Optional[Dict[str, Any]] = None, forward_periods: int = 5,
    threshold_pct: float = 0.5, threshold_mode: str = "fixed", atr_k: float = 0.5,
) -> str:
    """Hash model and target settings for safe checkpoint matching."""
    effective = dict(params or default_xgb_params())
    effective["n_estimators"] = int(effective.get("n_estimators", TOTAL_ROUNDS))
    return stable_hash({**effective, "forward_periods": forward_periods,
                        "threshold_pct": threshold_pct, "threshold_mode": threshold_mode, "atr_k": atr_k,
                        "target_version": 3})


def resume_rounds_to_train(total_rounds: int, rounds_done: int) -> int:
    """Return remaining boosting rounds without exceeding the configured total."""
    return max(0, int(total_rounds) - max(0, int(rounds_done)))


def checkpoint_stale_reason(
    metadata: Optional[dict[str, Any]], model_exists: bool,
    params_hash: str, data_hash: str,
) -> Optional[str]:
    """Describe why a saved checkpoint cannot be resumed without consent."""
    if not model_exists or not metadata:
        return "Checkpoint file or metadata is missing or unreadable."
    if metadata.get("params_hash") != params_hash:
        return "Training parameters, label rules, or trainer version changed."
    if metadata.get("data_hash") != data_hash:
        return "Stored candle data changed since this checkpoint was saved."
    return None


def time_series_split(
    df: pd.DataFrame, train_ratio: float = 0.70, val_ratio: float = 0.15,
    forward_gap: int = 0,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Chronological split with forward-label embargo rows removed."""
    n = len(df)
    train_end = int(n * train_ratio)
    val_end = int(n * (train_ratio + val_ratio))
    gap = max(0, int(forward_gap))
    return (df.iloc[:max(0, train_end - gap)],
            df.iloc[train_end:max(train_end, val_end - gap)], df.iloc[val_end:])


def chronological_split_indices(n: int, forward_gap: int = 0) -> dict[str, list[int]]:
    """Return the deterministic final-split row indices for checkpointing."""
    train, val, test = time_series_split(pd.DataFrame({"i": range(n)}), forward_gap=forward_gap)
    return {"train": train.index.tolist(), "val": val.index.tolist(), "test": test.index.tolist()}


def walk_forward_splits(n: int, folds: int = 5, embargo: int = 5) -> list[tuple[list[int], list[int]]]:
    """Build expanding train windows and non-overlapping test windows."""
    min_train = max(1, int(n * 0.5))
    usable = n - min_train - (folds * embargo)
    width = usable // folds
    if width < 1:
        raise ValueError("Not enough rows for five walk-forward folds and embargoes.")
    result = []
    for fold in range(folds):
        test_start = min_train + fold * (width + embargo)
        train_end = test_start - embargo
        test_end = n if fold == folds - 1 else test_start + width
        train_idx = list(range(train_end))
        test_idx = list(range(test_start, test_end))
        if train_idx and test_idx:
            result.append((train_idx, test_idx))
    return result


def _class_balance(y: pd.Series) -> dict[str, dict[str, float | int]]:
    names = {0: "DOWN", 1: "NEUTRAL", 2: "UP"}
    total = len(y)
    return {names[i]: {"count": int((y == i).sum()), "percent": float((y == i).sum() / total * 100) if total else 0.0}
            for i in (2, 1, 0)}


def preview_label_distribution(df: pd.DataFrame, threshold_mode: str = "fixed",
                              threshold_pct: float = 0.5, atr_k: float = 0.5) -> dict[str, Any]:
    """Preview eligible training-label balance using the same rows as train_model."""
    features = build_feature_dataframe(df)
    target = build_target(df, threshold_pct=threshold_pct, threshold_mode=threshold_mode, atr_k=atr_k)
    combined = features.copy()
    combined["target"] = target.to_numpy()[:len(combined)]
    combined["raw_position"] = np.arange(len(combined))
    combined = combined.dropna(subset=FEATURE_COLUMNS + ["target"])
    holdout_start = int(len(df) * 0.90)
    eligible = combined[combined.raw_position < max(0, holdout_start - 5)]
    return {"rows": len(eligible), "class_balance": _class_balance(eligible.target.astype(int))}


def _date_range(df: pd.DataFrame, raw_positions: list[int], raw_timestamps: pd.Series) -> dict[str, Optional[str]]:
    positions = [int(df.iloc[i]["raw_position"]) for i in raw_positions] if raw_positions else []
    values = raw_timestamps.iloc[positions] if positions else []
    return {"first": str(values.iloc[0]) if len(values) else None,
            "last": str(values.iloc[-1]) if len(values) else None}


def train_model(
    df: pd.DataFrame,
    model_name: str = "xgb_stocks",
    output_dir: str = "../models",
    forward_periods: int = 5,
    threshold_pct: float = 0.5,
    xgb_params: Optional[Dict[str, Any]] = None,
    stop_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[..., None]] = None,
    stage_callback: Optional[Callable[..., None]] = None,
    checkpoint_path: Optional[str] = None,
    checkpoint_metadata: Optional[dict[str, Any]] = None,
    resume_rounds: int = 0,
    threshold_mode: str = "fixed",
    atr_k: float = 0.5,
) -> Dict[str, Any]:
    """Fit an XGBoost direction classifier; old CLI calls remain supported."""
    if threshold_mode not in {"fixed", "atr"}:
        raise ValueError("threshold_mode must be 'fixed' or 'atr'.")
    params = dict(xgb_params or default_xgb_params())
    total_rounds = int(params.get("n_estimators", TOTAL_ROUNDS))
    params["n_estimators"] = total_rounds
    start_time = datetime.now(timezone.utc)

    def stage(name: str, detail: str, **extra: Any) -> None:
        if stage_callback:
            stage_callback(name, detail, **extra)

    stage("BUILDING_FEATURES", "Computing the existing 23 technical features.")
    features_df = build_feature_dataframe(df)
    stage("BUILDING_TARGETS", "Creating forward-return labels.")
    target = build_target(df, forward_periods, threshold_pct, threshold_mode=threshold_mode, atr_k=atr_k)

    # The final 10% of raw candles is reserved before any split or selection.
    raw_ts = pd.to_datetime(df["timestamp"], errors="coerce") if "timestamp" in df.columns else pd.Series(df.index)
    holdout_start = int(len(df) * 0.90)
    combined = features_df.copy()
    combined["target"] = target.to_numpy()[:len(combined)]
    combined["raw_position"] = np.arange(len(combined))
    combined = combined.dropna(subset=FEATURE_COLUMNS + ["target"]).reset_index(drop=True)
    dropped = len(df) - len(combined)
    model_rows = combined[(combined.raw_position < max(0, holdout_start - forward_periods))].reset_index(drop=True)
    holdout = combined[combined.raw_position >= holdout_start].reset_index(drop=True)
    stage("SPLITTING", "Creating chronological train, validation, test, and untouched holdout sets.",
          data_fetched={"symbol": model_name, "candle_count": len(df),
                        "first_timestamp": str(raw_ts.iloc[0]) if len(raw_ts) else None,
                        "last_timestamp": str(raw_ts.iloc[-1]) if len(raw_ts) else None,
                        "rows_dropped": dropped, "class_balance": _class_balance(model_rows.target.astype(int))})
    if len(model_rows) < 200:
        raise ValueError(f"Insufficient data after preprocessing and holdout reserve: {len(model_rows)} rows")
    if len(holdout) == 0:
        raise ValueError("Untouched final 10% holdout has no usable rows.")

    X_all = model_rows[FEATURE_COLUMNS]
    y_all = model_rows.target.astype(int)
    split_idx = chronological_split_indices(len(model_rows), forward_periods)
    X_train, X_val, X_test = (X_all.iloc[split_idx[k]] for k in ("train", "val", "test"))
    y_train, y_val, y_test = (y_all.iloc[split_idx[k]] for k in ("train", "val", "test"))
    if min(len(X_train), len(X_val), len(X_test)) == 0:
        raise ValueError("Not enough rows after chronological split and label embargo")
    split_details = {
        "train_rows": len(X_train), "val_rows": len(X_val), "test_rows": len(X_test),
        "train_dates": _date_range(model_rows, split_idx["train"], raw_ts),
        "val_dates": _date_range(model_rows, split_idx["val"], raw_ts),
        "test_dates": _date_range(model_rows, split_idx["test"], raw_ts),
        "embargo_rows": int(forward_periods * 2),
        "untouched_holdout_rows": len(holdout),
        "untouched_holdout_dates": {"first": str(raw_ts.iloc[holdout.raw_position.iloc[0]]),
                                    "last": str(raw_ts.iloc[holdout.raw_position.iloc[-1]])},
        "split_indices": split_idx,
    }
    stage("TRAINING", f"Fitting XGBoost, round {resume_rounds} / {total_rounds} complete.",
          split_sizes={k: v for k, v in split_details.items() if k != "split_indices"})

    checkpoint = Path(checkpoint_path) if checkpoint_path else None
    meta = dict(checkpoint_metadata or {})

    def save_checkpoint(booster: Any, rounds_done: int) -> str:
        if checkpoint is None:
            return datetime.now(timezone.utc).isoformat()
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        tmp_model = checkpoint.with_name(checkpoint.stem + ".tmp.ubj")
        booster.save_model(str(tmp_model))
        os.replace(tmp_model, checkpoint)
        payload = {**meta, "rounds_done": rounds_done, "total_rounds": total_rounds,
                   "params_hash": training_params_hash(params, forward_periods, threshold_pct, threshold_mode, atr_k),
                   "data_hash": dataset_hash(df), "split_indices": split_idx,
                   "timestamp": datetime.now(timezone.utc).isoformat()}
        meta_path = checkpoint.with_suffix(".json")
        tmp_meta = meta_path.with_suffix(".tmp")
        tmp_meta.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_meta, meta_path)
        return payload["timestamp"]

    callbacks = []
    if checkpoint is not None or stop_event is not None or progress_callback is not None:
        from xgboost.callback import TrainingCallback

        class ProgressCallback(TrainingCallback):
            def after_iteration(self, booster, epoch, evals_log):
                rounds_done = resume_rounds + epoch + 1
                train_loss = evals_log.get("validation_0", {}).get("mlogloss", [None])[-1]
                valid_loss = evals_log.get("validation_1", {}).get("mlogloss", [None])[-1]
                logger.info("%s round %d train log loss %.6f valid log loss %.6f",
                            model_name, rounds_done, train_loss, valid_loss)
                checkpoint_time = None
                should_stop = bool(stop_event and stop_event.is_set() and rounds_done < total_rounds)
                if rounds_done % 25 == 0 or should_stop:
                    checkpoint_time = save_checkpoint(booster, rounds_done)
                if progress_callback:
                    progress_callback(rounds_done, total_rounds, train_loss, valid_loss, checkpoint_time,
                                      (datetime.now(timezone.utc) - start_time).total_seconds())
                return should_stop

        callbacks.append(ProgressCallback())

    if resume_rounds >= total_rounds:
        model = XGBClassifier(**params)
        model.load_model(str(checkpoint))
    else:
        remaining = max(1, resume_rounds_to_train(total_rounds, resume_rounds))
        fit_params = {**params, "n_estimators": remaining, "callbacks": callbacks or None,
                      "early_stopping_rounds": 30}
        model = XGBClassifier(**fit_params)
        model.fit(X_train, y_train, eval_set=[(X_train, y_train), (X_val, y_val)],
                  verbose=True, xgb_model=str(checkpoint) if resume_rounds and checkpoint else None)
    if stop_event is not None and stop_event.is_set() and model.get_booster().num_boosted_rounds() < total_rounds:
        # callback already persisted the exact completed round.
        raise TrainingInterrupted("Training stopped after saving a resumable checkpoint.")

    stage("EVALUATING", "Evaluating the fixed test split, walk-forward folds, and untouched holdout.")
    y_pred = model.predict(X_test)
    y_proba = model.predict_proba(X_test)
    accuracy = float(accuracy_score(y_test, y_pred))
    f1 = float(f1_score(y_test, y_pred, average="weighted", zero_division=0))
    precision = float(precision_score(y_test, y_pred, average="weighted", zero_division=0))
    recall = float(recall_score(y_test, y_pred, average="weighted", zero_division=0))
    candidate_log_loss = float(log_loss(y_test, y_proba, labels=[0, 1, 2]))
    try:
        y_bin = label_binarize(y_test, classes=[0, 1, 2])
        roc_auc = float(roc_auc_score(y_bin, y_proba, multi_class="ovr", average="macro"))
    except Exception:
        roc_auc = None

    majority = int(y_train.mode().iloc[0])
    baseline_prediction = np.full(len(y_test), majority)
    baseline_f1 = float(f1_score(y_test, baseline_prediction, average="weighted", zero_division=0))
    prior_probs = np.bincount(y_train.to_numpy(), minlength=3).astype(float) / len(y_train)
    baseline_probs = np.tile(prior_probs, (len(y_test), 1))
    baseline_logloss = float(log_loss(y_test, baseline_probs, labels=[0, 1, 2]))
    uniform_logloss = float(np.log(3.0))
    incumbent_f1 = None
    incumbent_logloss = None
    model_file = Path(output_dir) / f"{model_name}.pkl"
    if model_file.exists():
        try:
            incumbent = joblib.load(model_file)
            incumbent_proba = incumbent.predict_proba(X_test)
            incumbent_f1 = float(f1_score(y_test, incumbent.predict(X_test), average="weighted", zero_division=0))
            incumbent_logloss = float(log_loss(y_test, incumbent_proba, labels=[0, 1, 2]))
        except Exception:
            incumbent_f1, incumbent_logloss = None, None

    calibration = []
    p_up = y_proba[:, 2]
    for low in np.linspace(0, 0.8, 5):
        high = low + 0.2
        mask = (p_up >= low) & ((p_up < high) if high < 1 else (p_up <= high))
        calibration.append({"lower": float(low), "upper": float(high), "count": int(mask.sum()),
                            "mean_predicted_p_up": float(p_up[mask].mean()) if mask.any() else None,
                            "actual_up_rate": float((y_test.to_numpy()[mask] == 2).mean()) if mask.any() else None})

    # Five expanding-window folds; the last 10% remains excluded.
    wf_results = []
    for fold_no, (tr_idx, te_idx) in enumerate(walk_forward_splits(len(X_all), 5, forward_periods), start=1):
        if stop_event and stop_event.is_set():
            raise TrainingInterrupted("Training stopped between walk-forward folds.")
        fold_model = XGBClassifier(**params, callbacks=None, early_stopping_rounds=30)
        fold_val_end = min(len(X_all), max(te_idx[0], tr_idx[-1] + 1 + max(1, len(tr_idx) // 7)))
        fold_val_idx = list(range(tr_idx[-1] + 1, fold_val_end))
        fold_train_idx = tr_idx[:-len(fold_val_idx)] if fold_val_idx else tr_idx
        if not fold_val_idx:
            fold_val_idx = te_idx
        fold_model.fit(X_all.iloc[fold_train_idx], y_all.iloc[fold_train_idx],
                       eval_set=[(X_all.iloc[fold_train_idx], y_all.iloc[fold_train_idx]),
                                 (X_all.iloc[fold_val_idx], y_all.iloc[fold_val_idx])], verbose=False)
        fold_proba = fold_model.predict_proba(X_all.iloc[te_idx])
        fold_pred = fold_model.predict(X_all.iloc[te_idx])
        y_fold = y_all.iloc[te_idx]
        fold_majority = int(y_all.iloc[fold_train_idx].mode().iloc[0])
        base_pred = np.full(len(te_idx), fold_majority)
        fold_prior = np.bincount(y_all.iloc[fold_train_idx].to_numpy(), minlength=3).astype(float) / len(fold_train_idx)
        base_probs = np.tile(fold_prior, (len(te_idx), 1))
        wf_results.append({"fold": fold_no,
                           "weighted_f1": float(f1_score(y_fold, fold_pred, average="weighted", zero_division=0)),
                           "log_loss": float(log_loss(y_fold, fold_proba, labels=[0, 1, 2])),
                           "accuracy": float(accuracy_score(y_fold, fold_pred)),
                           "baseline_weighted_f1": float(f1_score(y_fold, base_pred, average="weighted", zero_division=0)),
                           "baseline_log_loss": float(log_loss(y_fold, base_probs, labels=[0, 1, 2])),
                           "baseline_accuracy": float(accuracy_score(y_fold, base_pred)),
                           "train_rows": len(tr_idx), "test_rows": len(te_idx)})
        stage("EVALUATING", f"Walk-forward fold {fold_no} / 5 complete.", walk_forward=wf_results)

    holdout_metrics = {"name": "untouched holdout", "rows": len(holdout)}
    X_holdout = holdout[FEATURE_COLUMNS]
    y_holdout = holdout.target.astype(int)
    holdout_proba = model.predict_proba(X_holdout)
    holdout_pred = model.predict(X_holdout)
    holdout_metrics.update({"accuracy": float(accuracy_score(y_holdout, holdout_pred)),
                            "weighted_f1": float(f1_score(y_holdout, holdout_pred, average="weighted", zero_division=0)),
                            "log_loss": float(log_loss(y_holdout, holdout_proba, labels=[0, 1, 2]))})

    rounds_trained = int(model.get_booster().num_boosted_rounds())
    metrics: Dict[str, Any] = {
        "model_name": model_name, "accuracy": accuracy, "f1": f1, "precision": precision, "recall": recall,
        "roc_auc": roc_auc, "log_loss": candidate_log_loss, "baseline_log_loss": baseline_logloss,
        "prior_baseline_log_loss": baseline_logloss, "uniform_log_loss": uniform_logloss,
        "train_class_prior": {str(i): float(prior_probs[i]) for i in range(3)},
        "rounds_trained": rounds_trained,
        "train_rows": len(X_train), "val_rows": len(X_val), "test_rows": len(X_test),
        "features": FEATURE_COLUMNS, "classification_report": classification_report(y_test, y_pred, output_dict=True),
        "confusion_matrix": confusion_matrix(y_test, y_pred).tolist(), "forward_periods": forward_periods,
        "threshold_pct": threshold_pct, "threshold_mode": threshold_mode, "atr_k": atr_k,
        "trained_at": datetime.now(timezone.utc).isoformat(), "baseline_f1": baseline_f1,
        "incumbent_f1": incumbent_f1, "incumbent_log_loss": incumbent_logloss,
        "accepted": False, "calibration": calibration, "walk_forward": wf_results,
        "untouched_holdout": holdout_metrics, "data_summary": {"raw_candles": len(df),
          "first_timestamp": str(raw_ts.iloc[0]) if len(raw_ts) else None,
          "last_timestamp": str(raw_ts.iloc[-1]) if len(raw_ts) else None, "rows_dropped": dropped,
          "class_balance": _class_balance(y_all)}, "splits": split_details,
    }
    stage("PROMOTION", "Applying F1, prior log-loss, and same-test incumbent gates.")
    gate_reasons = []
    f1_pass = f1 > baseline_f1
    prior_loss_pass = candidate_log_loss < baseline_logloss
    incumbent_f1_pass = None if incumbent_f1 is None else f1 >= incumbent_f1
    incumbent_loss_pass = None if incumbent_logloss is None else candidate_log_loss <= incumbent_logloss
    test_rows_pass = len(X_test) > 0
    if not f1_pass: gate_reasons.append(f"F1 {f1:.6f} did not beat majority baseline {baseline_f1:.6f}")
    if not prior_loss_pass: gate_reasons.append(f"log loss {candidate_log_loss:.6f} did not beat prior baseline {baseline_logloss:.6f}")
    if incumbent_f1_pass is False: gate_reasons.append(f"F1 {f1:.6f} did not match incumbent {incumbent_f1:.6f}")
    if incumbent_loss_pass is False: gate_reasons.append(f"log loss {candidate_log_loss:.6f} exceeded incumbent {incumbent_logloss:.6f}")
    if not test_rows_pass: gate_reasons.append("test rows 0; at least one test row is required")
    accepted = not gate_reasons
    metrics["gate_reasons"] = gate_reasons
    metrics["gate_results"] = {
        "f1": {"candidate": f1, "majority_baseline": baseline_f1, "passed": f1_pass},
        "log_loss_vs_prior_baseline": {"candidate": candidate_log_loss, "prior_baseline": baseline_logloss,
                                        "uniform_baseline": uniform_logloss, "passed": prior_loss_pass},
        "incumbent": {"candidate_f1": f1, "incumbent_f1": incumbent_f1, "f1_passed": incumbent_f1_pass,
                      "candidate_log_loss": candidate_log_loss, "incumbent_log_loss": incumbent_logloss,
                      "log_loss_passed": incumbent_loss_pass},
        "test_rows": {"count": len(X_test), "minimum": 1, "passed": test_rows_pass},
    }
    metrics["best_iteration"] = int(getattr(model, "best_iteration", total_rounds - 1)) + 1
    metrics["accepted"] = bool(accepted)
    if checkpoint is not None:
        save_checkpoint(model.get_booster(), rounds_trained)
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    candidate_file = out_path / f"{model_name}.candidate.pkl"
    # XGBoost stores callback instances on the sklearn wrapper; the callback is
    # local to this function and is intentionally removed before serialization.
    model.set_params(callbacks=None)
    joblib.dump(model, candidate_file)
    if accepted:
        os.replace(candidate_file, model_file)
        logger.info("Validated model promoted to: %s", model_file)
    else:
        candidate_file.unlink(missing_ok=True)
        logger.warning("Candidate rejected; current model retained: %s", model_file)
    metrics_file = out_path / f"{model_name}_metrics.json"
    metrics_tmp = metrics_file.with_suffix(".tmp")
    metrics_tmp.write_text(json.dumps(metrics, indent=2, default=str), encoding="utf-8")
    os.replace(metrics_tmp, metrics_file)
    stage("DONE", "Training and validation finished.", metrics=metrics)
    return metrics
