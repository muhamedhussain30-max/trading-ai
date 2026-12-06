"""Rebuild local option archives and run fixed-seed settle-IV execution-aligned research."""
from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from app.options.pooled_training import (  # noqa: E402
    RAW_ROOT,
    load_config,
    settlement_iv_audit,
    train_options_model,
)
from download_bhavcopy import rebuild_from_archives  # noqa: E402


def run(report_path: Path, archive_root: Path | None = None) -> dict:
    config = load_config()
    underlyings = [str(symbol).upper() for symbol in config.get("pooled_underlyings", [])
                   if str(symbol).upper() != "SENSEX"]
    archive_report = rebuild_from_archives(archive_root, underlyings=underlyings)
    pieces = [pd.read_parquet(path) for symbol in underlyings
              for path in sorted((RAW_ROOT / symbol / "1d").glob("*.parquet"))]
    if not pieces:
        raise RuntimeError("Archive rebuild produced no usable daily option chunks.")
    raw = pd.concat(pieces, ignore_index=True)
    raw = raw.drop_duplicates(["timestamp", "underlying", "expiry", "strike", "option_type"], keep="last")
    raw = raw.sort_values(["timestamp", "underlying", "expiry", "strike", "option_type"]).reset_index(drop=True)
    price_audit = settlement_iv_audit(raw)

    def publish(**event):
        stage = event.get("stage")
        if stage in {"BUILDING_CONTRACT_FEATURES", "PROMOTION", "BACKTEST"}:
            print(stage, event.get("detail", ""), flush=True)

    metrics = train_options_model(raw, "1d", threading.Event(), publish,
        target_column="target_iv_change_exec", model_seed=42, write_model=False,
        run_execution_controls=True, iv_source="settlement_price")
    report = {"fixed_seeds": {"python": 42, "numpy": 42, "xgboost_random_state": 42,
                              "xgboost_n_jobs": 1},
        "underlyings": underlyings, "raw_rows": len(raw),
        "date_range": {"start": str(raw.timestamp.min()), "end": str(raw.timestamp.max())},
        "archive_rebuild": archive_report, "settlement_price_audit": price_audit,
        "training": metrics}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", type=Path, help="Defaults to data/options/archive")
    parser.add_argument("--report", type=Path, default=ROOT / "data/options/nifty_settle_iv_training_report.json")
    args = parser.parse_args()
    report = run(args.report, args.archive_root)
    print(json.dumps({"report": str(args.report), "accepted": report["training"]["accepted"],
        "reasons": report["training"]["reasons"], "rmse": report["training"]["rmse"],
        "spearman_ic": report["training"]["spearman_ic"]}, indent=2))


if __name__ == "__main__":
    main()
