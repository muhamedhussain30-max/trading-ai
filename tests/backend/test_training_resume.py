import json
import threading

import numpy as np
import pandas as pd
import pytest

from app.indicators.features import FEATURE_COLUMNS
from app.models import training
from app.training import service


def test_resume_rounds_sum_to_total():
    done = 100
    additional = training.resume_rounds_to_train(300, done)
    assert done + additional == 300
    assert additional == 200


def test_stale_checkpoint_detection():
    metadata = {"params_hash": "params-a", "data_hash": "data-a"}
    assert training.checkpoint_stale_reason(metadata, True, "params-a", "data-a") is None
    assert "parameters" in training.checkpoint_stale_reason(metadata, True, "params-b", "data-a")
    assert "candle data" in training.checkpoint_stale_reason(metadata, True, "params-a", "data-b")
    assert "missing" in training.checkpoint_stale_reason(None, True, "params-a", "data-a")


def test_walk_forward_embargo_has_no_index_overlap():
    folds = training.walk_forward_splits(1200, folds=5, embargo=7)
    assert len(folds) == 5
    for train_indices, test_indices in folds:
        assert set(train_indices).isdisjoint(test_indices)
        assert max(train_indices) < min(test_indices)
        assert min(test_indices) - max(train_indices) - 1 >= 7


def test_target_leaves_unavailable_future_labels_missing():
    from app.indicators.features import build_target

    df = pd.DataFrame({"close": np.linspace(100, 110, 30), "high": np.linspace(101, 111, 30),
                       "low": np.linspace(99, 109, 30)})
    target = build_target(df, forward_periods=5)
    assert target.iloc[:-5].notna().all()
    assert target.iloc[-5:].isna().all()


def test_status_json_schema(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_status_path", lambda key: tmp_path / f"{key}.json")
    service._write_status("NIFTY_1d", {"symbol": "NIFTY", "timeframe": "1d", "status": "STOPPED",
        "stage": "TRAINING", "completed_rounds": 100, "total_rounds": 300,
        "detail": "Stopped at round 100 - Start will resume from round 100."})
    loaded = service.get_training_status("NIFTY", "1d")
    assert set(("symbol", "timeframe", "status", "stage", "completed_rounds", "total_rounds", "detail")) <= loaded.keys()
    assert json.loads((tmp_path / "NIFTY_1d.json").read_text())["status"] == "STOPPED"


def test_stopped_model_is_never_promoted(tmp_path, monkeypatch):
    class FakeBooster:
        rounds = 0

        def num_boosted_rounds(self):
            return self.rounds

        def save_model(self, path):
            with open(path, "wb") as stream:
                stream.write(b"partial-booster")

    class FakeClassifier:
        def __init__(self, **kwargs):
            self.callbacks = kwargs.get("callbacks") or []
            self.booster = FakeBooster()

        def fit(self, *args, **kwargs):
            self.booster.rounds = 1
            logs = {"validation_0": {"mlogloss": [0.9]}, "validation_1": {"mlogloss": [1.0]}}
            for callback in self.callbacks:
                if callback.after_iteration(self.booster, 0, logs):
                    break
            return self

        def get_booster(self):
            return self.booster

    monkeypatch.setattr(training, "XGBClassifier", FakeClassifier)
    monkeypatch.setattr(training, "build_feature_dataframe", lambda df: pd.DataFrame(
        np.ones((len(df), len(FEATURE_COLUMNS))), columns=FEATURE_COLUMNS, index=df.index))
    monkeypatch.setattr(training, "build_target", lambda df, *args, **kwargs: pd.Series(
        np.arange(len(df)) % 3, index=df.index))
    monkeypatch.setattr(training.joblib, "dump", lambda model, path: open(path, "wb").write(b"candidate"))
    df = pd.DataFrame({"timestamp": pd.date_range("2020-01-01", periods=1000), "close": np.arange(1000) + 100})
    stop = threading.Event()
    stop.set()
    checkpoint = tmp_path / "NIFTY_1d.ubj"
    with pytest.raises(training.TrainingInterrupted):
        training.train_model(df, model_name="xgb_stopped", output_dir=str(tmp_path), stop_event=stop,
            checkpoint_path=str(checkpoint), checkpoint_metadata={"symbol": "NIFTY", "timeframe": "1d"})
    assert checkpoint.exists()
    assert json.loads(checkpoint.with_suffix(".json").read_text())["rounds_done"] == 1
    assert not (tmp_path / "xgb_stopped.pkl").exists()
    assert not (tmp_path / "xgb_stopped.candidate.pkl").exists()


def test_resume_continues_exactly_from_saved_round(tmp_path, monkeypatch):
    calls = []

    class FakeBooster:
        def __init__(self, rounds=0):
            self.rounds = rounds

        def num_boosted_rounds(self):
            return self.rounds

        def save_model(self, path):
            with open(path, "wb") as stream:
                stream.write(str(self.rounds).encode())

    class FakeClassifier:
        def __init__(self, **kwargs):
            self.n_estimators = kwargs.get("n_estimators", 300)
            self.callbacks = kwargs.get("callbacks") or []
            self.booster = FakeBooster()

        def fit(self, *args, **kwargs):
            base = 100 if kwargs.get("xgb_model") else 0
            self.booster.rounds = base
            calls.append((self.n_estimators, base))
            count = self.n_estimators
            logs = {"validation_0": {"mlogloss": [1.0]}, "validation_1": {"mlogloss": [1.0]}}
            for epoch in range(count):
                self.booster.rounds += 1
                for callback in self.callbacks:
                    callback.after_iteration(self.booster, epoch, logs)
            return self

        def get_booster(self):
            return self.booster

        def predict(self, X):
            return np.zeros(len(X), dtype=int)

        def predict_proba(self, X):
            return np.full((len(X), 3), 1 / 3)

        def set_params(self, **kwargs):
            return self

    monkeypatch.setattr(training, "XGBClassifier", FakeClassifier)
    monkeypatch.setattr(training, "build_feature_dataframe", lambda df: pd.DataFrame(
        np.ones((len(df), len(FEATURE_COLUMNS))), columns=FEATURE_COLUMNS, index=df.index))
    monkeypatch.setattr(training, "build_target", lambda df, *args, **kwargs: pd.Series(
        np.arange(len(df)) % 3, index=df.index))
    df = pd.DataFrame({"timestamp": pd.date_range("2020-01-01", periods=1000), "close": np.arange(1000) + 100})
    checkpoint = tmp_path / "NIFTY_1d.ubj"
    checkpoint.write_bytes(b"100")
    monkeypatch.setattr(training.joblib, "dump", lambda model, path: open(path, "wb").write(b"candidate"))
    result = training.train_model(df, model_name="xgb_resume", output_dir=str(tmp_path),
        checkpoint_path=str(checkpoint), checkpoint_metadata={"symbol": "NIFTY", "timeframe": "1d"},
        resume_rounds=100)
    assert calls[0] == (200, 100)
    assert 100 + calls[0][0] == 300
    assert result["untouched_holdout"]["name"] == "untouched holdout"
