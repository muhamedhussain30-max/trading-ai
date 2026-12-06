"""
CandleStore — permanent, append-only Parquet storage for OHLCV candles.

Design principles
=================
- NEVER delete fetched candles automatically.
- Raw ingestion records are preserved separately from the canonical dataset.
- The canonical dataset is built by deduplication (unique on timestamp).
- Corrections/revisions are recorded rather than silently overwriting.
- Every dataset write is atomic via a tmp→rename pattern.
- Candle source and ingestion time are tracked for full provenance.

Directory layout
================
  data/
    raw/{asset_class}/{symbol}/{timeframe}/
        ingestion_{YYYYMMDD_HHMMSS}.parquet   <- immutable, append only
    historical/{asset_class}/{symbol}/{timeframe}/
        candles.parquet                        <- deduplicated canonical set
    metadata/{asset_class}/{symbol}/{timeframe}/
        collection_state.json                  <- last_fetched, missing_ranges, etc.

ANALYSIS ONLY — no order execution.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Asset class constants
# ---------------------------------------------------------------------------
ASSET_STOCKS  = "stocks"
ASSET_INDICES = "indices"
ASSET_OPTIONS = "options"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_write_parquet(df: pd.DataFrame, path: Path) -> None:
    """Write a DataFrame to Parquet atomically (tmp → rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.parquet")
    df.to_parquet(tmp, engine="pyarrow", compression="snappy", index=False)
    tmp.rename(path)


def _data_root() -> Path:
    """Resolve the project data/ directory regardless of CWD."""
    here = Path(__file__).resolve()
    # backend/app/data_collection/candle_store.py → project root is 3 levels up
    return here.parent.parent.parent.parent / "data"


def _raw_dir(asset_class: str, symbol: str, timeframe: str) -> Path:
    return _data_root() / "raw" / asset_class / symbol.upper() / timeframe


def _hist_dir(asset_class: str, symbol: str, timeframe: str) -> Path:
    return _data_root() / "historical" / asset_class / symbol.upper() / timeframe


def _meta_dir(asset_class: str, symbol: str, timeframe: str) -> Path:
    return _data_root() / "metadata" / asset_class / symbol.upper() / timeframe


def _eval_dir() -> Path:
    return _data_root() / "evaluation"


def _signal_outcomes_dir() -> Path:
    return _data_root() / "signal_outcomes"


# ---------------------------------------------------------------------------
# CandleStore
# ---------------------------------------------------------------------------

class CandleStore:
    """
    Manages persistent OHLCV storage for one (asset_class, symbol, timeframe).
    Thread-safe for sequential async use (no concurrent writes to same partition).
    """

    def __init__(self, asset_class: str, symbol: str, timeframe: str) -> None:
        self.asset_class = asset_class
        self.symbol      = symbol.upper()
        self.timeframe   = timeframe

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def append_raw(
        self,
        candles: List[Dict[str, Any]],
        source: str = "upstox_v3",
    ) -> int:
        """
        Persist a raw ingestion batch.  Never overwrites prior ingestion files.
        Returns the number of valid rows written.
        """
        if not candles:
            return 0

        df = self._to_df(candles)
        if df.empty:
            return 0

        df["_source"]    = source
        df["_ingested_at"] = datetime.now(timezone.utc).isoformat()
        df["_ingestion_id"] = str(uuid.uuid4())[:8]

        raw_dir = _raw_dir(self.asset_class, self.symbol, self.timeframe)
        raw_dir.mkdir(parents=True, exist_ok=True)
        ts_label = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = raw_dir / f"ingestion_{ts_label}_{df['_ingestion_id'].iloc[0]}.parquet"
        _safe_write_parquet(df, fname)

        logger.debug(
            "Raw append: %s %s %s  %d candles → %s",
            self.asset_class, self.symbol, self.timeframe, len(df), fname.name,
        )
        return len(df)

    def merge_into_canonical(
        self,
        candles: List[Dict[str, Any]],
        source: str = "upstox_v3",
    ) -> Tuple[int, int]:
        """
        Merge new candles into the canonical (deduplicated) dataset.
        Existing candles are never deleted.
        If a corrected candle arrives for an existing timestamp, the old record
        is preserved and a revision note is appended to the raw layer.

        Returns (rows_added, total_canonical_rows).
        """
        if not candles:
            return 0, self.row_count()

        new_df = self._to_df(candles)
        if new_df.empty:
            return 0, self.row_count()

        # First persist raw (provenance)
        self.append_raw(candles, source)

        canonical_path = _hist_dir(self.asset_class, self.symbol, self.timeframe) / "candles.parquet"

        if canonical_path.exists():
            existing = pd.read_parquet(canonical_path, engine="pyarrow")
            # Identify truly new timestamps
            existing_ts = set(existing["timestamp"].astype(str).tolist())
            new_only = new_df[~new_df["timestamp"].astype(str).isin(existing_ts)]

            if new_only.empty:
                return 0, len(existing)

            combined = pd.concat([existing, new_only], ignore_index=True)
        else:
            combined = new_df
            new_only = new_df

        # Sort oldest-first, deduplicate on timestamp keeping last value
        combined["timestamp"] = pd.to_datetime(combined["timestamp"])
        combined = (
            combined
            .sort_values("timestamp")
            .drop_duplicates(subset=["timestamp"], keep="last")
            .reset_index(drop=True)
        )

        _safe_write_parquet(combined, canonical_path)
        rows_added = len(new_only)
        total = len(combined)

        logger.info(
            "Canonical merge: %s %s %s  +%d new  total=%d",
            self.asset_class, self.symbol, self.timeframe, rows_added, total,
        )
        return rows_added, total

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def load_canonical(self) -> pd.DataFrame:
        """Load the full canonical dataset. Returns empty DataFrame if none."""
        path = _hist_dir(self.asset_class, self.symbol, self.timeframe) / "candles.parquet"
        if not path.exists():
            return pd.DataFrame(columns=["timestamp","open","high","low","close","volume"])
        df = pd.read_parquet(path, engine="pyarrow")
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df.sort_values("timestamp").reset_index(drop=True)

    def load_since(self, since: datetime) -> pd.DataFrame:
        """Load candles from `since` onwards."""
        df = self.load_canonical()
        if df.empty:
            return df
        return df[df["timestamp"] >= pd.Timestamp(since)].reset_index(drop=True)

    def last_timestamp(self) -> Optional[datetime]:
        """Return the latest stored candle timestamp, or None."""
        df = self.load_canonical()
        if df.empty:
            return None
        ts = df["timestamp"].max()
        return ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts

    def row_count(self) -> int:
        df = self.load_canonical()
        return len(df)

    def has_data(self) -> bool:
        return self.row_count() > 0

    def date_range(self) -> Tuple[Optional[datetime], Optional[datetime]]:
        df = self.load_canonical()
        if df.empty:
            return None, None
        return df["timestamp"].min().to_pydatetime(), df["timestamp"].max().to_pydatetime()

    # ------------------------------------------------------------------
    # Collection state
    # ------------------------------------------------------------------

    def load_state(self) -> Dict[str, Any]:
        path = _meta_dir(self.asset_class, self.symbol, self.timeframe) / "collection_state.json"
        if not path.exists():
            return {
                "symbol": self.symbol,
                "asset_class": self.asset_class,
                "timeframe": self.timeframe,
                "last_fetch_utc": None,
                "last_successful_fetch_utc": None,
                "row_count": 0,
                "missing_ranges": [],
                "fetch_errors": [],
                "data_source": "upstox_v3",
            }
        with open(path) as f:
            return json.load(f)

    def save_state(self, state: Dict[str, Any]) -> None:
        path = _meta_dir(self.asset_class, self.symbol, self.timeframe) / "collection_state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        state["row_count"] = self.row_count()
        state["last_updated_utc"] = datetime.now(timezone.utc).isoformat()
        with open(path, "w") as f:
            json.dump(state, f, indent=2, default=str)

    def mark_fetch_success(self, rows_added: int, total_rows: int) -> None:
        state = self.load_state()
        state["last_fetch_utc"] = datetime.now(timezone.utc).isoformat()
        state["last_successful_fetch_utc"] = state["last_fetch_utc"]
        state["rows_added_last_fetch"] = rows_added
        state["row_count"] = total_rows
        self.save_state(state)

    def mark_fetch_error(self, error: str) -> None:
        state = self.load_state()
        state["last_fetch_utc"] = datetime.now(timezone.utc).isoformat()
        errors = state.get("fetch_errors", [])
        errors.append({"ts": state["last_fetch_utc"], "error": error})
        state["fetch_errors"] = errors[-10:]  # keep last 10
        self.save_state(state)

    def get_summary(self) -> Dict[str, Any]:
        state = self.load_state()
        start, end = self.date_range()
        state["date_range_start"] = start.isoformat() if start else None
        state["date_range_end"]   = end.isoformat()   if end   else None
        return state

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _to_df(candles: List[Dict[str, Any]]) -> pd.DataFrame:
        if not candles:
            return pd.DataFrame()
        df = pd.DataFrame(candles)
        for col in ("open", "high", "low", "close"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df["volume"] = pd.to_numeric(df.get("volume", 0), errors="coerce").fillna(0).astype(int)
        df = df.dropna(subset=["open", "high", "low", "close"])
        if "timestamp" not in df.columns:
            return pd.DataFrame()
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df[["timestamp","open","high","low","close","volume"]].copy()


# ---------------------------------------------------------------------------
# Feature and evaluation storage helpers (module-level, not per-instrument)
# ---------------------------------------------------------------------------

class FeatureStore:
    """Stores versioned feature DataFrames alongside their source dataset version."""

    @staticmethod
    def save(
        features: pd.DataFrame,
        asset_class: str,
        symbol: str,
        timeframe: str,
        dataset_version: str,
    ) -> Path:
        feat_dir = _data_root() / "features" / asset_class / symbol.upper() / timeframe
        feat_dir.mkdir(parents=True, exist_ok=True)
        path = feat_dir / f"features_v{dataset_version}.parquet"
        _safe_write_parquet(features, path)
        logger.info("Features saved: %s", path)
        return path

    @staticmethod
    def load(
        asset_class: str,
        symbol: str,
        timeframe: str,
        dataset_version: str,
    ) -> Optional[pd.DataFrame]:
        path = (
            _data_root() / "features" / asset_class / symbol.upper() / timeframe
            / f"features_v{dataset_version}.parquet"
        )
        if not path.exists():
            return None
        return pd.read_parquet(path, engine="pyarrow")


class EvaluationStore:
    """Persists model evaluation reports (JSON) — never deletes old reports."""

    @staticmethod
    def save_report(report: Dict[str, Any], model_key: str) -> Path:
        eval_dir = _eval_dir() / model_key
        eval_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = eval_dir / f"eval_{ts}.json"
        with open(path, "w") as f:
            json.dump(report, f, indent=2, default=str)
        return path

    @staticmethod
    def load_latest_report(model_key: str) -> Optional[Dict[str, Any]]:
        eval_dir = _eval_dir() / model_key
        if not eval_dir.exists():
            return None
        reports = sorted(eval_dir.glob("eval_*.json"), reverse=True)
        if not reports:
            return None
        with open(reports[0]) as f:
            return json.load(f)


class SignalOutcomeStore:
    """
    Permanent log of signal predictions and their actual outcomes.
    Used for performance monitoring and controlled model feedback.
    Never deletes records; never retroactively modifies labels.
    """

    _path = _signal_outcomes_dir() / "signal_outcomes.parquet"

    @classmethod
    def append(cls, records: List[Dict[str, Any]]) -> None:
        if not records:
            return
        new_df = pd.DataFrame(records)
        cls._path.parent.mkdir(parents=True, exist_ok=True)
        if cls._path.exists():
            existing = pd.read_parquet(cls._path, engine="pyarrow")
            combined = pd.concat([existing, new_df], ignore_index=True)
        else:
            combined = new_df
        _safe_write_parquet(combined, cls._path)

    @classmethod
    def load(cls) -> pd.DataFrame:
        if not cls._path.exists():
            return pd.DataFrame()
        return pd.read_parquet(cls._path, engine="pyarrow")
