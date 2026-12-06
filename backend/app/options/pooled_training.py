"""Pooled historical options model. Kept separate from the index direction model."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import random
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import yaml
from scipy.optimize import brentq
from scipy.stats import norm, spearmanr
from xgboost import XGBRegressor
from sklearn.metrics import mean_squared_error

from app.data_collection.collector import get_collector
from app.indicators.features import FEATURE_COLUMNS, build_feature_dataframe

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = ROOT / "backend" / "config.yaml"
RAW_ROOT = ROOT / "data" / "options" / "raw"
STATUS_ROOT = ROOT / "data" / "training_status"
OPTION_RAW_COLUMNS = ["timestamp", "underlying", "expiry", "strike", "option_type", "open", "high", "low", "close", "volume", "open_interest", "bid", "ask", "spot", "india_vix", "settlement_price", "underlying_price"]


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as stream:
        return yaml.safe_load(stream).get("options_model", {})


def _write_status(status: dict[str, Any]) -> None:
    STATUS_ROOT.mkdir(parents=True, exist_ok=True)
    path = STATUS_ROOT / f"OPTIONS_{status.get('timeframe', '1d')}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def get_status(timeframe: str = "1d") -> dict[str, Any]:
    path = STATUS_ROOT / f"OPTIONS_{timeframe}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "IDLE", "timeframe": timeframe, "stage": None, "detail": "Ready."}


def _normalize_chunk(df: pd.DataFrame, underlying: str, *, include_stats: bool = False):
    frame = df.copy()
    frame.columns = [str(c).strip().lower().replace(" ", "_") for c in frame.columns]
    aliases = {"date": "timestamp", "datetime": "timestamp", "symbol": "underlying", "expiry_date": "expiry", "oi": "open_interest", "ltp": "close", "option": "option_type", "type": "option_type", "underlying_value": "spot", "undrlygpric": "underlying_price", "undlyngpric": "underlying_price", "ivix": "india_vix", "settle_pr": "settlement_price", "sttlmpric": "settlement_price"}
    frame = frame.rename(columns={k: v for k, v in aliases.items() if k in frame.columns and v not in frame.columns})
    missing = set(OPTION_RAW_COLUMNS) - set(frame.columns) - {"bid", "ask", "india_vix", "settlement_price", "underlying_price"}
    if missing:
        raise ValueError(f"Missing option archive columns: {', '.join(sorted(missing))}")
    for col in ("bid", "ask", "india_vix", "settlement_price", "underlying_price"):
        if col not in frame:
            frame[col] = np.nan
    raw_bid = frame["bid"] if "bid" in frame else pd.Series(np.nan, index=frame.index)
    raw_ask = frame["ask"] if "ask" in frame else pd.Series(np.nan, index=frame.index)
    quote_missing = raw_bid.isna() | raw_ask.isna()
    if "_eod_slippage_assumption" in frame:
        quote_missing |= frame["_eod_slippage_assumption"].fillna(False).astype(bool)
    frame = frame[OPTION_RAW_COLUMNS]
    frame["_eod_slippage_assumption"] = quote_missing
    frame["underlying"] = frame["underlying"].fillna(underlying).astype(str).str.upper()
    frame["option_type"] = frame["option_type"].astype(str).str.upper().replace({"CALL": "CE", "PUT": "PE"})
    frame["timestamp"] = pd.to_datetime(frame.timestamp, errors="coerce", utc=True).dt.tz_localize(None)
    frame["expiry"] = pd.to_datetime(frame.expiry, errors="coerce", utc=True).dt.tz_localize(None).dt.normalize()
    numeric = ["strike", "open", "high", "low", "close", "volume", "open_interest", "bid", "ask", "spot", "india_vix", "settlement_price", "underlying_price"]
    for col in numeric:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    valid = frame.timestamp.notna() & frame.expiry.notna() & frame.underlying.isin(load_config()["underlyings"]) & frame.option_type.isin(["CE", "PE"])
    for col in ["strike", "open", "high", "low", "close", "volume", "open_interest", "spot"]:
        valid &= frame[col].notna() & np.isfinite(frame[col])
    quote_missing = frame.bid.isna() | frame.ask.isna()
    valid &= quote_missing | ((frame.bid >= 0) & (frame.ask >= frame.bid))
    valid &= (frame.strike > 0) & (frame.spot > 0) & (frame.close > 0) & (frame.volume >= 0) & (frame.open_interest >= 0)
    stats = {"input_rows": len(frame), "invalid_rows": int((~valid).sum()), "expiry_filter_dropped": 0,
             "unselected_expiry_rows_dropped": 0,
             "strike_window_dropped": 0, "slippage_assumption_rows": int(quote_missing.sum())}
    bad = stats["invalid_rows"]
    frame = frame.loc[valid].copy()
    if not frame.empty:
        cfg = load_config()
        frame["_monthly"] = frame.apply(lambda r: int((r.expiry + pd.Timedelta(days=((int(cfg["expiry_weekdays"][r.underlying]) - r.expiry.weekday()) % 7 or 7))).month != r.expiry.month), axis=1)
        selected = []
        for (_, _), group in frame.groupby(["timestamp", "underlying"]):
            session = group.timestamp.iloc[0].normalize()
            upcoming = group.loc[group.expiry >= session]
            stats["expiry_filter_dropped"] += len(group) - len(upcoming)
            chosen_expiries = []
            for monthly in (0, 1):
                dates = sorted(upcoming.loc[upcoming._monthly.eq(monthly), "expiry"].unique())
                if len(dates): chosen_expiries.append(dates[0])
            if not chosen_expiries: continue
            scoped = group[group.expiry.isin(chosen_expiries)].copy()
            stats["unselected_expiry_rows_dropped"] += len(upcoming) - len(scoped)
            step = float(cfg["strike_steps"][scoped.underlying.iloc[0]])
            in_window = ((scoped.strike - scoped.spot) / step).round().abs() <= int(cfg["strike_window"])
            stats["strike_window_dropped"] += int((~in_window).sum())
            scoped = scoped[in_window]
            selected.append(scoped)
        frame = pd.concat(selected, ignore_index=True) if selected else frame.iloc[0:0]
        frame = frame.drop(columns=["_monthly"], errors="ignore")
    result = frame.sort_values(["timestamp", "underlying", "expiry", "strike", "option_type"]).reset_index(drop=True)
    cfg = load_config()
    slip = float(cfg.get("eod_slippage_pct", 0.5)) / 100.0
    quote_missing = result.bid.isna() | result.ask.isna()
    result["_eod_slippage_assumption"] = result.get("_eod_slippage_assumption", False) | quote_missing
    result["bid"] = result.bid.fillna(result.close * (1.0 - slip))
    result["ask"] = result.ask.fillna(result.close * (1.0 + slip))
    result["india_vix"] = result.india_vix.fillna(float(cfg.get("default_india_vix", 15.0)))
    stats["slippage_assumption_rows"] = int(result["_eod_slippage_assumption"].sum())
    return (result, bad, stats) if include_stats else (result, bad)


class OptionsDataSource:
    """Reads archived bhavcopy files and persists validated restartable daily chunks."""
    def __init__(self) -> None:
        self.config = load_config()

    def _archives(self, underlying: str) -> list[Path]:
        paths: list[Path] = []
        for entry in self.config.get("bhavcopy_paths", {}).values():
            base = (CONFIG_PATH.parent / entry).resolve()
            if base.is_file():
                paths.append(base)
            elif base.exists():
                paths.extend(p for p in base.rglob("*") if p.suffix.lower() in {".csv", ".parquet", ".pq"})
        parsed = RAW_ROOT / underlying / "1d"
        if parsed.exists():
            paths.extend(p for p in parsed.glob("*.parquet") if p.is_file())
        return sorted(set(paths))

    def load(self, underlyings: list[str], timeframe: str, stop: threading.Event,
             publish: Any) -> tuple[pd.DataFrame, dict[str, Any]]:
        files = [(sym, path) for sym in underlyings for path in self._archives(sym)]
        if not files:
            raise RuntimeError("Historical option data unavailable on this plan. Configure an NSE/BSE bhavcopy CSV or Parquet archive in config.yaml.")
        total = len(files)
        all_chunks: list[pd.DataFrame] = []
        summary: dict[str, Any] = {s: {"rows": 0, "days": set(), "expiries": set(), "strikes": set(), "CE": 0, "PE": 0, "bad_rows_skipped": 0, "eod_slippage_rows": 0} for s in underlyings}
        for idx, (sym, path) in enumerate(files, 1):
            if stop.is_set():
                break
            try:
                raw = pd.read_parquet(path) if path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(path)
                rows, bad = _normalize_chunk(raw, sym)
                rows = rows[rows.underlying == sym]
                if rows.empty:
                    continue
                summary[sym]["bad_rows_skipped"] += bad
                for chunk_no, (day, daily) in enumerate(rows.groupby(rows.timestamp.dt.strftime("%Y-%m-%d")), 1):
                    if stop.is_set():
                        break
                    dest = RAW_ROOT / sym / timeframe / f"{day}.parquet"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if dest.exists():
                        cached = pd.read_parquet(dest)
                    else:
                        cached = daily
                        cached.to_parquet(dest, index=False)
                    all_chunks.append(cached)
                    info = summary[sym]
                    info["rows"] += len(cached)
                    info["days"].add(day)
                    info["expiries"].update(cached.expiry.astype(str).unique())
                    info["strikes"].update(cached.strike.unique())
                    info["CE"] += int((cached.option_type == "CE").sum())
                    info["PE"] += int((cached.option_type == "PE").sum())
                    info["eod_slippage_rows"] += int(cached.get("_eod_slippage_assumption", pd.Series(False, index=cached.index)).fillna(False).astype(bool).sum())
                    bad_in_chunk = bad if chunk_no == 1 else 0
                    publish(stage="FETCHING_OPTIONS", detail=f"Loaded {sym} {day} (archive {idx}/{total}, day chunk {chunk_no}), {len(cached):,} rows, skipped {bad_in_chunk} bad rows.", chunks_done=idx, chunks_total=total)
            except Exception as exc:
                logger.warning("Skipping invalid options archive chunk %s: %s", path, exc)
                publish(stage="FETCHING_OPTIONS", detail=f"Skipping bad archive chunk {path.name}: {exc}", chunks_done=idx, chunks_total=total)
        if not all_chunks:
            if stop.is_set():
                raise OptionsTrainingInterrupted
            raise RuntimeError("Historical option data unavailable on this plan. No usable configured NSE/BSE bhavcopy rows were found.")
        frame = pd.concat(all_chunks, ignore_index=True).drop_duplicates(["timestamp", "underlying", "expiry", "strike", "option_type"], keep="last")
        for info in summary.values():
            info["days"] = sorted(info["days"])
            info["expiries"] = sorted(info["expiries"])
            info["strikes"] = len(info["strikes"])
        return frame.sort_values(["timestamp", "underlying", "expiry", "strike", "option_type"]).reset_index(drop=True), summary


def _bs_price(spot: float, strike: float, years: float, rate: float, vol: float, is_call: bool) -> float:
    if min(spot, strike, years, vol) <= 0:
        return max(spot - strike, 0.0) if is_call else max(strike - spot, 0.0)
    d1 = (math.log(spot / strike) + (rate + vol * vol / 2) * years) / (vol * math.sqrt(years))
    d2 = d1 - vol * math.sqrt(years)
    return spot * norm.cdf(d1) - strike * math.exp(-rate * years) * norm.cdf(d2) if is_call else strike * math.exp(-rate * years) * norm.cdf(-d2) - spot * norm.cdf(-d1)


def _implied_vol(price: float, spot: float, strike: float, years: float, rate: float, is_call: bool) -> float:
    if min(price, spot, strike, years) <= 0:
        return np.nan
    try:
        return float(brentq(lambda vol: _bs_price(spot, strike, years, rate, vol, is_call) - price, 1e-4, 5.0, maxiter=100))
    except (ValueError, RuntimeError):
        return np.nan


def _greeks(spot: float, strike: float, years: float, rate: float, iv: float, is_call: bool) -> tuple[float, float, float, float]:
    if min(spot, strike, years, iv) <= 0:
        return (np.nan,) * 4
    root = math.sqrt(years)
    d1 = (math.log(spot / strike) + (rate + iv * iv / 2) * years) / (iv * root)
    d2 = d1 - iv * root
    delta = norm.cdf(d1) if is_call else norm.cdf(d1) - 1
    gamma = norm.pdf(d1) / (spot * iv * root)
    theta = (-(spot * norm.pdf(d1) * iv / (2 * root)) - (rate * strike * math.exp(-rate * years) * norm.cdf(d2 if is_call else -d2) * (1 if is_call else -1))) / 365
    vega = spot * norm.pdf(d1) * root / 100
    return float(delta), float(gamma), float(theta), float(vega)


def settlement_iv_audit(raw: pd.DataFrame) -> dict[str, Any]:
    """Compare close and settlement IVs, matched CE/PE at identical moneyness."""
    frame = raw.copy()
    frame["timestamp"] = pd.to_datetime(frame.timestamp, errors="coerce")
    frame["expiry"] = pd.to_datetime(frame.expiry, errors="coerce")
    fallback_spot = pd.to_numeric(frame["spot"], errors="coerce") if "spot" in frame else pd.Series(np.nan, index=frame.index)
    file_spot = pd.to_numeric(frame["underlying_price"], errors="coerce") if "underlying_price" in frame else pd.Series(np.nan, index=frame.index)
    frame["iv_spot"] = file_spot.where(file_spot.gt(0), fallback_spot)
    frame["dte_years"] = ((frame.expiry.dt.normalize() - frame.timestamp.dt.normalize()).dt.days.clip(lower=1) / 365)
    frame["abs_moneyness"] = np.log(frame.strike.astype(float) / frame.iv_spot)
    frame["abs_moneyness"] = frame.abs_moneyness.abs()
    for price_col, iv_col in (("close", "close_iv"), ("settlement_price", "settlement_iv")):
        prices = pd.to_numeric(frame[price_col], errors="coerce") if price_col in frame else pd.Series(np.nan, index=frame.index)
        frame[iv_col] = [
            _implied_vol(float(price), float(row.iv_spot), float(row.strike), float(row.dte_years), .06,
                         row.option_type == "CE")
            if pd.notna(price) and float(price) > 0 and pd.notna(row.iv_spot) and float(row.iv_spot) > 0
            else np.nan for price, row in zip(prices, frame.itertuples())]
    contract = ["underlying", "expiry", "strike", "option_type"]
    frame = frame.sort_values(contract + ["timestamp"]).reset_index(drop=True)
    settle = pd.to_numeric(frame["settlement_price"], errors="coerce") if "settlement_price" in frame else pd.Series(np.nan, index=frame.index)
    valid_settle = settle.where(settle.gt(0))
    previous = valid_settle.groupby([frame[col] for col in contract], dropna=False).shift(1)
    stale = valid_settle.eq(previous) & valid_settle.notna() & previous.notna()
    comparable = valid_settle.notna() & previous.notna()

    def matched_mean(iv_col: str) -> dict[str, Any]:
        valid = frame.dropna(subset=[iv_col, "iv_spot", "abs_moneyness"])
        wide = valid.pivot_table(index=["underlying", "timestamp", "expiry", "strike"],
            columns="option_type", values=iv_col, aggfunc="mean")
        if not {"CE", "PE"}.issubset(wide.columns):
            return {"matched_pairs": 0, "CE_minus_PE_vol_points": None}
        pairs = wide.dropna(subset=["CE", "PE"])
        diff = (pairs.CE - pairs.PE) * 100
        return {"matched_pairs": int(len(pairs)), "CE_minus_PE_vol_points": float(diff.mean()) if len(diff) else None,
            "median_CE_minus_PE_vol_points": float(diff.median()) if len(diff) else None}

    stale_by_type = {}
    for side in ("CE", "PE"):
        mask = frame.option_type.eq(side)
        stale_by_type[side] = {"comparable_rows": int((comparable & mask).sum()),
            "stale_equal_previous_settle_rows": int((stale & mask).sum()),
            "stale_pct": float((stale & mask).sum() / (comparable & mask).sum() * 100)
            if (comparable & mask).sum() else None}
    return {"iv_source": "close price vs settlement price; file underlying_price is preferred spot, cached spot is fallback",
        "rows": int(len(frame)), "close_iv_valid_rows": int(frame.close_iv.notna().sum()),
        "settlement_iv_valid_rows": int(frame.settlement_iv.notna().sum()),
        "stale_settle_comparable_rows": int(comparable.sum()), "stale_settle_rows": int(stale.sum()),
        "stale_settle_pct": float(stale.sum() / comparable.sum() * 100) if comparable.sum() else None,
        "stale_settle_by_option_type": stale_by_type,
        "matched_moneyness": {"matching": "same underlying, timestamp, expiry and strike (identical absolute moneyness)",
            "close_iv_CE_minus_PE_vol_points": matched_mean("close_iv")["CE_minus_PE_vol_points"],
            "close_iv_matched_pairs": matched_mean("close_iv")["matched_pairs"],
            "settlement_iv_CE_minus_PE_vol_points": matched_mean("settlement_iv")["CE_minus_PE_vol_points"],
            "settlement_iv_matched_pairs": matched_mean("settlement_iv")["matched_pairs"]}}


OPTION_FEATURES = ["moneyness", "abs_moneyness", "strike_steps_atm", "option_type_flag", "underlying_id", "dte_trading_days", "dte_calendar_days", "is_expiry_day", "is_last_2_days", "expiry_type", "iv", "delta", "gamma", "theta", "vega", "iv_rank", "iv_percentile", "iv_minus_vix", "put_call_skew", "term_structure", "open_interest", "change_in_oi", "oi_change_pct", "volume", "volume_oi_ratio", "bid_ask_spread_pct", "pcr", "max_pain_distance", "vix_change_1d", *FEATURE_COLUMNS]
RIDGE_FEATURES = ["iv_rank", "iv_minus_vix", "dte_trading_days", "moneyness", "vix_change_1d"]
LABEL_COLUMNS = ["target_iv_change", "target_iv_change_exec", "target_option_return"]


def build_options_features(raw: pd.DataFrame, timeframe: str, forward: int | None = None,
                           iv_source: str = "mid") -> pd.DataFrame:
    cfg = load_config()
    n = int(forward or cfg.get("forward_candles", 5))
    frame = raw.copy().sort_values(["underlying", "expiry", "strike", "option_type", "timestamp"]).reset_index(drop=True)
    for col in ("bid", "ask", "india_vix"):
        if col not in frame:
            frame[col] = np.nan
    frame["india_vix"] = pd.to_numeric(frame.india_vix, errors="coerce").fillna(float(cfg.get("default_india_vix", 15.0)))
    frame["timestamp"] = pd.to_datetime(frame.timestamp, utc=True).dt.tz_localize(None)
    frame["expiry"] = pd.to_datetime(frame.expiry, utc=True).dt.tz_localize(None).dt.normalize()
    frame["moneyness"] = np.log(frame.strike / frame.spot)
    frame["abs_moneyness"] = frame.moneyness.abs()
    frame["strike_steps_atm"] = (frame.strike - frame.spot).div(frame.underlying.map(cfg["strike_steps"])).round()
    frame["option_type_flag"] = (frame.option_type == "CE").astype(int)
    frame["underlying_id"] = frame.underlying.map({sym: i for i, sym in enumerate(cfg["underlyings"])})
    frame["dte_calendar_days"] = (frame.expiry - frame.timestamp.dt.normalize()).dt.days.clip(lower=0)
    frame["dte_trading_days"] = frame.apply(lambda r: len(pd.bdate_range(r.timestamp.normalize(), r.expiry)) - 1, axis=1).clip(lower=0)
    frame["is_expiry_day"] = (frame.dte_calendar_days == 0).astype(int)
    frame["is_last_2_days"] = frame.dte_trading_days.le(2).astype(int)
    frame["expiry_type"] = frame.apply(lambda r: int((r.expiry + pd.Timedelta(days=((int(cfg["expiry_weekdays"][r.underlying]) - r.expiry.weekday()) % 7 or 7))).month != r.expiry.month), axis=1)
    slip = float(cfg.get("eod_slippage_pct", 0.5)) / 100.0
    raw_bid = pd.to_numeric(frame["bid"], errors="coerce")
    raw_ask = pd.to_numeric(frame["ask"], errors="coerce")
    quote_missing = frame.bid.isna() | frame.ask.isna()
    if "_eod_slippage_assumption" in frame:
        quote_missing |= frame["_eod_slippage_assumption"].fillna(False).astype(bool)
    frame["_eod_slippage_assumption"] = quote_missing
    frame["bid"] = pd.to_numeric(raw_bid, errors="coerce").fillna(frame.close * (1.0 - slip))
    frame["ask"] = pd.to_numeric(raw_ask, errors="coerce").fillna(frame.close * (1.0 + slip))
    frame["mid"] = (frame.bid + frame.ask) / 2
    if iv_source not in {"mid", "close", "settlement_price"}:
        raise ValueError("iv_source must be 'mid', 'close', or 'settlement_price'")
    if iv_source not in frame:
        frame[iv_source] = np.nan
    iv_prices = pd.to_numeric(frame[iv_source], errors="coerce")
    frame["iv"] = [
        _implied_vol(float(price), float(row.spot), float(row.strike), max(float(row.dte_calendar_days), 1) / 365,
                     0.06, row.option_type == "CE") if pd.notna(price) else np.nan
        for price, row in zip(iv_prices, frame.itertuples())]
    greeks = frame.apply(lambda r: _greeks(r.spot, r.strike, max(r.dte_calendar_days, 1) / 365, 0.06, r.iv, r.option_type == "CE"), axis=1, result_type="expand")
    frame[["delta", "gamma", "theta", "vega"]] = greeks
    groups = ["underlying", "expiry", "strike", "option_type"]
    frame["iv_rank"] = frame.groupby(groups).iv.transform(lambda s: s.expanding().apply(lambda a: (a.iloc[-1] - a.min()) / (a.max() - a.min()) if a.max() != a.min() else 0.5))
    frame["iv_percentile"] = frame.groupby(groups).iv.transform(lambda s: s.expanding().rank(pct=True))
    frame["iv_minus_vix"] = frame.iv - frame.india_vix / 100
    vix_by_ts = frame.groupby(["underlying", "timestamp"]).india_vix.first()
    vix_change = vix_by_ts.groupby(level=0).pct_change()
    frame["vix_change_1d"] = [vix_change.get((r.underlying, r.timestamp), np.nan) for r in frame.itertuples()]
    by_ts_exp = frame.groupby(["timestamp", "underlying", "expiry"])
    put_iv = by_ts_exp.apply(lambda g: g.loc[g.option_type.eq("PE"), "iv"].mean(), include_groups=False)
    call_iv = by_ts_exp.apply(lambda g: g.loc[g.option_type.eq("CE"), "iv"].mean(), include_groups=False)
    frame["put_call_skew"] = [put_iv.get((r.timestamp, r.underlying, r.expiry), np.nan) - call_iv.get((r.timestamp, r.underlying, r.expiry), np.nan) for r in frame.itertuples()]
    frame["term_structure"] = frame.groupby(["timestamp", "underlying", "strike", "option_type"]).iv.transform(lambda s: s - s.mean())
    frame["change_in_oi"] = frame.groupby(groups).open_interest.diff()
    frame["oi_change_pct"] = frame.change_in_oi / frame.groupby(groups).open_interest.shift(1).replace(0, np.nan)
    frame["volume_oi_ratio"] = frame.volume / frame.open_interest.replace(0, np.nan)
    frame["bid_ask_spread_pct"] = (frame.ask - frame.bid) / frame.mid.replace(0, np.nan) * 100
    oi = frame.groupby(["timestamp", "underlying", "expiry", "option_type"]).open_interest.transform("sum")
    put_oi = frame.assign(_oi=np.where(frame.option_type.eq("PE"), frame.open_interest, 0)).groupby(["timestamp", "underlying", "expiry"])._oi.transform("sum")
    call_oi = frame.assign(_oi=np.where(frame.option_type.eq("CE"), frame.open_interest, 0)).groupby(["timestamp", "underlying", "expiry"])._oi.transform("sum")
    frame["pcr"] = put_oi / call_oi.replace(0, np.nan)
    frame["max_pain_distance"] = 0.0
    for _, positions in frame.groupby(["timestamp", "underlying", "expiry"]).groups.items():
        g = frame.loc[positions]
        strikes = np.sort(g.strike.unique())
        if len(strikes):
            losses = []
            for settlement in strikes:
                call_loss = ((settlement - g.loc[g.option_type.eq("CE"), "strike"]).clip(lower=0) * g.loc[g.option_type.eq("CE"), "open_interest"]).sum()
                put_loss = ((g.loc[g.option_type.eq("PE"), "strike"] - settlement).clip(lower=0) * g.loc[g.option_type.eq("PE"), "open_interest"]).sum()
                losses.append(call_loss + put_loss)
            pain = strikes[int(np.argmin(losses))]
            frame.loc[positions, "max_pain_distance"] = (frame.loc[positions, "spot"] - pain) / frame.loc[positions, "spot"]
    # Preserve the existing index feature schema by joining per-underlying features at the same timestamp.
    joined_features = []
    collector = get_collector()
    for sym in frame.underlying.unique():
        candles = collector.get_stored_dataframe(sym, timeframe)
        if candles.empty:
            continue
        candles = candles.copy()
        # Bhavcopy timestamps are session dates while stored index candles carry
        # the India timezone. Preserve the candle's local session date for the join.
        candles["timestamp"] = pd.to_datetime(candles.timestamp, errors="coerce").dt.tz_localize(None).dt.normalize()
        features = build_feature_dataframe(candles)
        features["timestamp"] = candles.timestamp.to_numpy()[:len(features)]
        features["underlying"] = sym
        joined_features.append(features)
    if joined_features:
        index_features = pd.concat(joined_features, ignore_index=True)
        frame = frame.merge(index_features, on=["underlying", "timestamp"], how="left", suffixes=("", "_index"))
    else:
        for col in FEATURE_COLUMNS:
            frame[col] = np.nan
    frame = option_targets_by_contract(frame, n, float(cfg.get("eod_slippage_pct", 0.5)))
    frame.loc[frame.dte_trading_days < n, LABEL_COLUMNS] = np.nan
    filter_counts = {"input_rows": int(len(frame))}
    volume_ok = frame.volume > 0
    frame = frame[volume_ok].copy()
    filter_counts["volume_rows_dropped"] = int((~volume_ok).sum())
    oi_ok = frame.open_interest >= float(cfg["minimum_open_interest"])
    frame = frame[oi_ok].copy()
    filter_counts["minimum_open_interest_rows_dropped"] = int((~oi_ok).sum())
    spread_ok = frame._eod_slippage_assumption | (frame.bid_ask_spread_pct <= float(cfg["maximum_spread_pct"]))
    frame = frame[spread_ok].copy()
    filter_counts["spread_rows_dropped"] = int((~spread_ok).sum())
    moneyness_ok = frame.abs_moneyness <= float(cfg["max_abs_moneyness"])
    frame = frame[moneyness_ok].copy()
    filter_counts["moneyness_rows_dropped"] = int((~moneyness_ok).sum())
    frame = frame.replace([np.inf, -np.inf], np.nan)
    frame.attrs["filter_counts"] = filter_counts
    return frame


def assert_no_lookahead(raw: pd.DataFrame, timeframe: str, forward: int = 5,
                        iv_source: str = "mid") -> None:
    """Mutate future raw prices and ensure earlier feature rows remain unchanged."""
    if len(raw) < 8:
        return
    timestamps = pd.to_datetime(raw.timestamp, utc=True).dt.tz_localize(None).sort_values().unique()
    cut = min(len(timestamps) - 1, max(1, int(len(timestamps) * 0.6)))
    feature_args = {} if iv_source == "mid" else {"iv_source": iv_source}
    before = build_options_features(raw, timeframe, forward, **feature_args).sort_values(["timestamp", "underlying", "expiry", "strike", "option_type"])
    changed = raw.copy()
    cutoff = timestamps[cut]
    future = pd.to_datetime(changed.timestamp, utc=True).dt.tz_localize(None) > cutoff
    mutable = ["close", "high", "low", "volume", "open_interest", "bid", "ask", "india_vix", "settlement_price"]
    mutable = [name for name in mutable if name in changed]
    changed[mutable] = changed[mutable].astype(float)
    changed.loc[future, mutable] = changed.loc[future, mutable] * 1.7
    after = build_options_features(changed, timeframe, forward, **feature_args).sort_values(["timestamp", "underlying", "expiry", "strike", "option_type"])
    keys = ["timestamp", "underlying", "expiry", "strike", "option_type"]
    left = before.loc[before.timestamp <= cutoff, keys + OPTION_FEATURES].reset_index(drop=True)
    right = after.loc[after.timestamp <= cutoff, keys + OPTION_FEATURES].reset_index(drop=True)
    if not left[keys].equals(right[keys]) or not np.allclose(left[OPTION_FEATURES].to_numpy(float), right[OPTION_FEATURES].to_numpy(float), equal_nan=True, rtol=1e-8, atol=1e-8):
        raise ValueError("Lookahead audit failed: a pre-cutoff feature changed when future rows were perturbed.")


def options_dataset_hash(frame: pd.DataFrame) -> str:
    return hashlib.sha256(pd.util.hash_pandas_object(frame, index=True).values.tobytes()).hexdigest()


def options_params_hash(timeframe: str) -> str:
    payload = {"timeframe": timeframe, "config": load_config(), "target_version": 3,
               "folds": 5, "embargo": "forward_candles", "rounds": 500,
               "objective": "reg:squarederror", "max_depth": 3, "learning_rate": .03,
               "min_child_weight": 10, "subsample": .8, "colsample_bytree": .8,
               "reg_lambda": 10.0, "early_stopping_rounds": 30,
               "features": OPTION_FEATURES, "ridge_features": RIDGE_FEATURES,
               "seed": 42, "numpy_seed": 42, "fold_order": [1, 2, 3, 4, 5], "n_jobs": 1}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def checkpoint_resume_round(metadata: dict[str, Any], data_hash: str, params_hash: str,
                            resume_anyway: bool = False) -> int:
    if (metadata.get("data_hash") != data_hash or metadata.get("params_hash") != params_hash) and not resume_anyway:
        raise ValueError("Options checkpoint is stale.")
    return max(0, int(metadata.get("rounds_done", 0)))


def option_targets_by_contract(frame: pd.DataFrame, forward: int, slippage_pct: float | None = None) -> pd.DataFrame:
    out = frame.copy()
    slip = float(load_config().get("eod_slippage_pct", 0.5) if slippage_pct is None else slippage_pct) / 100.0
    raw_bid = out["bid"] if "bid" in out else pd.Series(np.nan, index=out.index)
    raw_ask = out["ask"] if "ask" in out else pd.Series(np.nan, index=out.index)
    missing_quotes = raw_bid.isna() | raw_ask.isna()
    if "_eod_slippage_assumption" in out:
        missing_quotes |= out["_eod_slippage_assumption"].fillna(False).astype(bool)
    if "close" in out:
        close = pd.to_numeric(out.close, errors="coerce")
    elif not missing_quotes.any():
        close = (pd.to_numeric(raw_bid, errors="coerce") + pd.to_numeric(raw_ask, errors="coerce")) / 2
    else:
        raise ValueError("Close price is required to apply configured slippage when quotes are missing.")
    out["bid"] = pd.to_numeric(raw_bid, errors="coerce").fillna(close * (1.0 - slip))
    out["ask"] = pd.to_numeric(raw_ask, errors="coerce").fillna(close * (1.0 + slip))
    out["_eod_slippage_assumption"] = missing_quotes
    contract = ["underlying", "expiry", "strike", "option_type"]
    grouped_iv = out.groupby(contract, sort=False).iv
    out["target_iv_change"] = grouped_iv.shift(-forward) - out.iv
    out["target_iv_change_exec"] = grouped_iv.shift(-(forward + 1)) - grouped_iv.shift(-1)
    out["target_option_return"] = out.groupby(contract).bid.shift(-forward) / out.ask.replace(0, np.nan) - 1
    return out


def options_gate_reasons(rmse: float, ic: float, baseline_rmse: float, baseline_ic: float,
                         incumbent_rmse: float | None, incumbent_ic: float | None,
                         test_timestamps: int, stopped: bool = False,
                         ridge_rmse: float | None = None) -> list[str]:
    reasons = []
    if stopped: reasons.append("training stopped before all rounds and validation completed")
    if rmse >= baseline_rmse: reasons.append(f"test RMSE {rmse:.6f} did not beat train-mean prior baseline {baseline_rmse:.6f}")
    if ic <= baseline_ic: reasons.append(f"test Spearman IC {ic:.6f} did not beat baseline {baseline_ic:.6f}")
    if incumbent_rmse is not None and (rmse > incumbent_rmse or ic < (incumbent_ic if incumbent_ic is not None else -1)):
        reasons.append("candidate did not match incumbent on the same test rows")
    if ridge_rmse is not None and rmse >= ridge_rmse:
        reasons.append(f"no gain over a linear baseline: XGBoost RMSE {rmse:.6f} did not beat Ridge RMSE {ridge_rmse:.6f}")
    if test_timestamps < 500: reasons.append(f"pooled OOS has {test_timestamps} timestamps; at least 500 required")
    return reasons


def _timestamp_ic_metrics(frame: pd.DataFrame, prediction: np.ndarray, horizon: int) -> dict[str, Any]:
    scored = frame[["timestamp", "option_type", "target_iv_change"]].copy()
    scored["prediction"] = prediction
    def summarize(part: pd.DataFrame) -> dict[str, Any]:
        values = []
        for _, group in part.groupby("timestamp", sort=True):
            if len(group) >= 2 and group.target_iv_change.nunique() > 1 and group.prediction.nunique() > 1:
                value = spearmanr(group.target_iv_change, group.prediction).statistic
                if np.isfinite(value):
                    values.append(float(value))
        arr = np.asarray(values, dtype=float)
        if not len(arr):
            return {"timestamp_count": 0, "mean_ic": 0.0, "std_ic": 0.0, "t_stat": 0.0, "positive_pct": 0.0}
        mean = float(arr.mean())
        std = float(arr.std(ddof=1)) if len(arr) > 1 else 0.0
        # Newey-West HAC estimate for the standard error of the mean IC.
        centered = arr - mean
        def nw_t(lag_limit: int) -> float:
            lag_max = min(max(0, int(lag_limit)), len(arr) - 1)
            long_run = float(np.dot(centered, centered) / len(arr))
            for lag in range(1, lag_max + 1):
                gamma = float(np.dot(centered[lag:], centered[:-lag]) / len(arr))
                long_run += 2 * (1 - lag / (lag_max + 1)) * gamma
            se = math.sqrt(max(long_run, 0.0) / len(arr))
            return mean / se if se > 0 else 0.0
        offsets = []
        stride = max(1, int(horizon))
        for offset in range(stride):
            sample = arr[offset::stride]
            sample_std = float(sample.std(ddof=1)) if len(sample) > 1 else 0.0
            offsets.append({"offset": offset, "timestamp_count": len(sample),
                            "mean_ic": float(sample.mean()) if len(sample) else 0.0,
                            "t_stat": float(sample.mean() / (sample_std / math.sqrt(len(sample))))
                            if len(sample) > 1 and sample_std > 0 else 0.0})
        offset_t = [item["t_stat"] for item in offsets]
        return {"timestamp_count": len(arr), "mean_ic": mean, "std_ic": std,
                "t_stat": nw_t(max(0, int(horizon) - 1)),
                "newey_west_t_stat_lag_2h": nw_t(2 * int(horizon)),
                "non_overlapping": {"offsets": offsets,
                    "mean_t_stat": float(np.mean(offset_t)) if offset_t else 0.0,
                    "min_t_stat": float(np.min(offset_t)) if offset_t else 0.0,
                    "max_t_stat": float(np.max(offset_t)) if offset_t else 0.0},
                "positive_pct": float((arr > 0).mean() * 100)}
    all_stats = summarize(scored)
    by_type = {str(kind): summarize(group) for kind, group in scored.groupby("option_type")}
    all_stats["effective_sample_size"] = all_stats["timestamp_count"] / max(1, int(horizon))
    for stats in by_type.values():
        stats["effective_sample_size"] = stats["timestamp_count"] / max(1, int(horizon))
    return {"all": all_stats, "by_option_type": by_type,
            "method": "Old Newey-West lag horizon-1, plus non-overlapping offsets and Newey-West lag 2*horizon"}


def select_nonzero_training_features(feature_columns: list[str], gain_importance: dict[str, float]) -> tuple[list[str], list[str]]:
    """Select features using only the supplied training-fold model's gain values."""
    retained = [name for name in feature_columns if float(gain_importance.get(name, 0.0)) > 0.0]
    dropped = [name for name in feature_columns if name not in retained]
    return retained or list(feature_columns), dropped if retained else []


def _placebo_reports(oos: pd.DataFrame, full_frame: pd.DataFrame, horizon: int) -> dict[str, Any]:
    rng = np.random.default_rng(20261023)
    y = oos.target_iv_change.to_numpy(float)
    pred = oos.prediction.to_numpy(float)
    within = y.copy()
    for _, indices in oos.groupby("timestamp", sort=True).indices.items():
        within[indices] = rng.permutation(within[indices])
    shifted = full_frame.groupby(["underlying", "expiry", "strike", "option_type"], sort=False).target_iv_change.shift(-20)
    shifted_y = shifted.iloc[oos._frame_index.to_numpy()].to_numpy(float)
    shuffled_pred = pred.copy()
    for _, indices in oos.groupby(["underlying", "expiry", "strike", "option_type"], sort=False).indices.items():
        shuffled_pred[indices] = rng.permutation(shuffled_pred[indices])
    def measure(target: np.ndarray, estimate: np.ndarray) -> dict[str, Any]:
        valid = np.isfinite(target) & np.isfinite(estimate)
        subset = oos.loc[valid, ["timestamp", "option_type"]].copy()
        subset["target_iv_change"] = target[valid]
        ic = _timestamp_ic_metrics(subset, estimate[valid], horizon)
        return {"rows": int(valid.sum()), "rmse": float(mean_squared_error(target[valid], estimate[valid]) ** .5) if valid.any() else None,
                "mean_ic": ic["all"]["mean_ic"], "leak_flag_abs_ic_ge_0_10": bool(abs(ic["all"]["mean_ic"]) >= .10)}
    return {"within_timestamp_target_shuffle": measure(within, pred),
            "target_shift_forward_20_trading_rows_per_contract": measure(shifted_y, pred),
            "prediction_timestamp_shuffle_within_contract": measure(y, shuffled_pred),
            "near_edge_threshold_abs_ic": .10}


def _decile_rows(frame: pd.DataFrame, score_column: str, *, top: bool) -> pd.DataFrame:
    """Select ceil(10%) independently by timestamp and, when present, option type."""
    groups = ["timestamp"] + (["option_type"] if "option_type" in frame else [])
    pieces = []
    for _, group in frame.groupby(groups, sort=True, dropna=False):
        count = max(1, int(math.ceil(len(group) * .10)))
        pieces.append(group.nlargest(count, score_column) if top else group.nsmallest(count, score_column))
    return pd.concat(pieces, ignore_index=True) if pieces else frame.iloc[:0].copy()


def _non_overlapping_t_stats(spread: pd.Series, horizon: int) -> dict[str, Any]:
    spread = spread.sort_index()
    valid = spread.dropna()
    offsets = []
    for offset in range(max(1, int(horizon))):
        sample = spread.iloc[offset::max(1, int(horizon))].dropna().astype(float)
        std = float(sample.std(ddof=1)) if len(sample) > 1 else 0.0
        offsets.append({"offset": offset, "n": len(sample), "mean": float(sample.mean()) if len(sample) else None,
                        "t_stat": float(sample.mean() / (std / math.sqrt(len(sample))))
                        if len(sample) > 1 and std > 0 else None})
    sample_sd = float(valid.std(ddof=1)) if len(valid) > 1 else 0.0
    return {"sample_size": int(len(valid)), "excluded_missing_timestamps": int(len(spread) - len(valid)),
            "overall_t_stat": float(valid.mean() / (sample_sd / math.sqrt(len(valid))))
            if len(valid) > 1 and sample_sd > 0 else None,
            "offsets": offsets,
            "mean_offset_t_stat": float(np.mean([row["t_stat"] for row in offsets if row["t_stat"] is not None]))
            if any(row["t_stat"] is not None for row in offsets) else None}


def calculate_cost_backtest(ranked: pd.DataFrame, costs: dict[str, float], lot_sizes: dict[str, int]) -> dict[str, Any]:
    lot = ranked.underlying.map(lot_sizes).astype(float)
    buy_value = ranked.ask * lot
    sell_value = buy_value * (1 + ranked.target_option_return)
    exchange = (buy_value + sell_value) * float(costs["exchange_rate"])
    brokerage = 2 * float(costs["brokerage_per_order"])
    sebi = (buy_value + sell_value) * float(costs["sebi_per_crore"]) / 10_000_000
    stamp = buy_value * float(costs["stamp_buy_rate"])
    stt = sell_value * float(costs["stt_sell_rate"])
    gst = (brokerage + exchange) * float(costs["gst_rate"])
    trades = ranked.copy()
    trades["gross_pnl"] = trades.target_option_return * buy_value
    trades["net_pnl"] = trades.gross_pnl - brokerage - exchange - sebi - stamp - stt - gst
    equity = trades.sort_values("timestamp").net_pnl.cumsum()
    drawdown = equity - equity.cummax()
    std = trades.net_pnl.std(ddof=1)
    return {"trades": len(trades), "gross_pnl": float(trades.gross_pnl.sum()), "net_pnl": float(trades.net_pnl.sum()), "win_rate": float((trades.net_pnl > 0).mean()) if len(trades) else 0.0, "max_drawdown": float(drawdown.min()) if len(drawdown) else 0.0, "sharpe": float(trades.net_pnl.mean() / std * math.sqrt(252)) if std and np.isfinite(std) else 0.0, "by_dte": {str(name): float(group.net_pnl.sum()) for name, group in trades.groupby(pd.cut(trades.dte_calendar_days, [0, 2, 7, 30, 10000], include_lowest=True), observed=True)}, "by_expiry_type": {"monthly": float(trades.loc[trades.expiry_type.eq(1), "net_pnl"].sum()), "weekly": float(trades.loc[trades.expiry_type.eq(0), "net_pnl"].sum())}}


def _cost_aware_oos_backtest(oos: pd.DataFrame, raw: pd.DataFrame, costs: dict[str, float], lot_sizes: dict[str, int], horizon: int) -> dict[str, Any]:
    """Close-signal, next-session entry, horizon-session exit; all cash P&L is per configured lot."""
    calendar = sorted(pd.to_datetime(raw.timestamp).dropna().unique())
    date_index = {pd.Timestamp(day): i for i, day in enumerate(calendar)}
    keys = ["underlying", "expiry", "strike", "option_type", "timestamp"]
    prices = raw[keys + ["close"]].copy()
    prices["timestamp"] = pd.to_datetime(prices.timestamp)
    price_map = {(r.underlying, pd.Timestamp(r.expiry), float(r.strike), r.option_type, pd.Timestamp(r.timestamp)): float(r.close)
                 for r in prices.itertuples(index=False)}
    scored = oos[oos.dte_calendar_days.gt(1)].copy()
    scored = scored.sort_values(["timestamp", "prediction"], ascending=[True, False])
    rows = []
    for timestamp, group in scored.groupby("timestamp", sort=True):
        idx = date_index.get(pd.Timestamp(timestamp))
        if idx is None or idx + horizon + 1 >= len(calendar):
            continue
        top = group.head(max(1, int(math.ceil(len(group) * .10))))
        bottom = group.tail(max(1, int(math.ceil(len(group) * .10))))
        entry_day, exit_day = pd.Timestamp(calendar[idx + 1]), pd.Timestamp(calendar[idx + horizon + 1])
        for row in top.itertuples():
            entry = price_map.get((row.underlying, pd.Timestamp(row.expiry), float(row.strike), row.option_type, entry_day))
            exit_ = price_map.get((row.underlying, pd.Timestamp(row.expiry), float(row.strike), row.option_type, exit_day))
            if entry and exit_ and row.dte_calendar_days > horizon:
                rows.append({"timestamp": entry_day, "year": entry_day.year, "dte": row.dte_calendar_days,
                    "option_type": row.option_type, "gross_pnl": (exit_ - entry) * lot_sizes[row.underlying],
                    "entry": entry, "exit": exit_, "side": 1, "underlying": row.underlying})
    long_trades = pd.DataFrame(rows)
    paired = []
    for timestamp, group in scored.groupby("timestamp", sort=True):
        idx = date_index.get(pd.Timestamp(timestamp))
        if idx is None or idx + horizon + 1 >= len(calendar): continue
        top = group.head(max(1, int(math.ceil(len(group) * .10))))
        bottom = group.tail(max(1, int(math.ceil(len(group) * .10))))
        used = set()
        for hi in top.itertuples():
            candidates = [(abs(float(hi.moneyness) - float(lo.moneyness)), lo) for lo in bottom.itertuples()
                          if lo.expiry == hi.expiry and lo.option_type == hi.option_type and lo.Index not in used
                          and abs(float(hi.moneyness) - float(lo.moneyness)) < .01
                          and float(lo.vega) > 0 and float(hi.vega) > 0]
            if not candidates: continue
            _, lo = min(candidates, key=lambda item: item[0]); used.add(lo.Index)
            entry_day, exit_day = pd.Timestamp(calendar[idx + 1]), pd.Timestamp(calendar[idx + horizon + 1])
            legs = []
            short_weight = float(hi.vega) / float(lo.vega)
            for row, side, weight in ((hi, 1, 1.0), (lo, -1, short_weight)):
                if row.dte_calendar_days <= max(1, horizon): continue
                entry = price_map.get((row.underlying, pd.Timestamp(row.expiry), float(row.strike), row.option_type, entry_day))
                exit_ = price_map.get((row.underlying, pd.Timestamp(row.expiry), float(row.strike), row.option_type, exit_day))
                if entry and exit_: legs.append({"timestamp": entry_day, "year": entry_day.year, "dte": row.dte_calendar_days,
                    "option_type": row.option_type, "gross_pnl": (exit_ - entry) * lot_sizes[row.underlying] * side * weight,
                    "entry": entry, "exit": exit_, "side": side, "weight": weight,
                    "net_delta_entry": float(row.delta) * lot_sizes[row.underlying] * side * weight,
                    "underlying": row.underlying})
            if len(legs) == 2:
                pair_id = len(paired) // 2
                for leg in legs:
                    leg["trade_id"] = pair_id
                paired.extend(legs)
    def summarize(trades: pd.DataFrame, slip: float) -> dict[str, Any]:
        if trades.empty: return {"trades": 0, "legs": 0, "gross_pnl": 0.0, "net_pnl": 0.0, "win_rate": 0.0, "max_drawdown": 0.0, "sharpe": 0.0}
        t = trades.copy()
        lot = t.underlying.map(lot_sizes).astype(float) * t.get("weight", pd.Series(1.0, index=t.index)).astype(float)
        buy = np.where(t.side.eq(1), t.entry * (1 + slip), t.exit * (1 + slip)) * lot
        sell = np.where(t.side.eq(1), t.exit * (1 - slip), t.entry * (1 - slip)) * lot
        turnover = buy + sell
        brokerage = 2 * float(costs["brokerage_per_order"])
        exchange = turnover * float(costs["exchange_rate"])
        sebi = turnover * float(costs["sebi_per_crore"]) / 10_000_000
        stamp = buy * float(costs["stamp_buy_rate"])
        stt = sell * float(costs["stt_sell_rate"])
        gst = (brokerage + exchange) * float(costs["gst_rate"])
        slippage_cost = slip * (t.entry.to_numpy(float) + t.exit.to_numpy(float)) * lot.to_numpy(float)
        t["gross_pnl"] = t.gross_pnl - slippage_cost
        t["net_pnl"] = t.gross_pnl - slippage_cost - brokerage - exchange - sebi - stamp - stt - gst
        daily = t.groupby("timestamp").net_pnl.sum().sort_index()
        equity = daily.cumsum(); dd = equity - equity.cummax()
        std = daily.std(ddof=1)
        if "trade_id" in t:
            trade_pnl = t.groupby("trade_id").net_pnl.sum()
            win_rate = float((trade_pnl > 0).mean() * 100)
        else:
            win_rate = float((t.net_pnl > 0).mean() * 100)
        out = {"trades": int(len(t) if "trade_id" not in t else t.trade_id.nunique()), "legs": int(len(t)),
            "gross_pnl": float(t.gross_pnl.sum()), "net_pnl": float(t.net_pnl.sum()),
            "win_rate": win_rate, "max_drawdown": float(dd.min()),
            "sharpe": float(daily.mean() / std * math.sqrt(252)) if std and np.isfinite(std) else 0.0}
        if "net_delta_entry" in t:
            entry_delta = t.groupby("trade_id").net_delta_entry.sum()
            out["net_delta_at_entry_per_pair_mean"] = float(entry_delta.mean())
            out["net_delta_at_entry_per_pair_median"] = float(entry_delta.median())
        for label, groups in (("by_dte_bucket", t.assign(dte_bucket=pd.cut(t.dte, [1, 7, 30, 10**6], labels=["2-7", "8-30", "31+"], include_lowest=True)).groupby("dte_bucket", observed=True)),
                              ("by_year", t.groupby("year")), ("by_option_type", t.groupby("option_type"))):
            out[label] = {str(k): {"gross_pnl": float(g.gross_pnl.sum()), "net_pnl": float(g.net_pnl.sum()), "trades_or_legs": len(g)} for k, g in groups}
        return out
    result = {}
    for strategy, trades in (("long_top_decile", long_trades), ("top_bottom_matched_pair", pd.DataFrame(paired))):
        result[strategy] = {f"slippage_{pct:g}pct": summarize(trades, pct / 100) for pct in (.5, 1.0)}
    result["assumptions"] = {"entry": "next available session close", "exit": f"close after {horizon} trading sessions", "quote": "close-based EOD execution; gross P&L includes assumed slippage, net additionally subtracts full fees and taxes", "pair": "same expiry and same option type, absolute moneyness gap < 0.01, short leg weighted to net-vega-neutral; margin ignored", "exclude_dte_calendar_days_lte": 1}
    return result


def _execution_control_backtests(oos: pd.DataFrame, full_frame: pd.DataFrame, raw: pd.DataFrame,
                                 costs: dict[str, float], lot_sizes: dict[str, int], horizon: int) -> dict[str, Any]:
    """Compare signals and P&L using the same OOS rows and t+1 to t+1+N execution."""
    rng_seed = 71643
    calendar = sorted(pd.to_datetime(raw.timestamp).dropna().unique())
    date_ix = {pd.Timestamp(day): i for i, day in enumerate(calendar)}
    contract_cols = ["underlying", "expiry", "strike", "option_type"]
    price_rows = raw.copy()
    price_rows["timestamp"] = pd.to_datetime(price_rows.timestamp)
    price_map = {(r.underlying, pd.Timestamp(r.expiry), float(r.strike), r.option_type, pd.Timestamp(r.timestamp)):
                 (float(r.close), float(r.spot)) for r in price_rows.itertuples()}
    feature_map = {(r.underlying, pd.Timestamp(r.expiry), float(r.strike), r.option_type, pd.Timestamp(r.timestamp)): r
                   for r in full_frame.itertuples()}
    oos = oos.loc[oos.dte_calendar_days.gt(1)].copy()
    if "liquidity_bucket" not in oos:
        cfg = load_config()
        volume_cut = oos.groupby("timestamp").volume.transform("median")
        oi_cut = oos.groupby("timestamp").open_interest.transform(
            lambda values: max(float(cfg["minimum_open_interest"]), float(values.median())))
        oos["liquidity_bucket"] = np.where((oos.volume >= volume_cut) & (oos.open_interest >= oi_cut), "high", "low")

    def materialize(signals: pd.DataFrame, random_draws: int = 0) -> list[dict[str, Any]]:
        trades = []
        for _, row in signals.iterrows():
            stamp = pd.Timestamp(row.timestamp)
            idx = date_ix.get(stamp)
            if idx is None or idx + horizon + 1 >= len(calendar):
                continue
            entry_day, exit_day = pd.Timestamp(calendar[idx + 1]), pd.Timestamp(calendar[idx + horizon + 1])
            key = (row.underlying, pd.Timestamp(row.expiry), float(row.strike), row.option_type)
            entry_rec = price_map.get((*key, entry_day)); exit_rec = price_map.get((*key, exit_day))
            entry_feat = feature_map.get((*key, entry_day)); exit_feat = feature_map.get((*key, exit_day))
            if entry_rec is None or exit_rec is None or entry_feat is None or exit_feat is None:
                continue
            if float(row.dte_calendar_days) <= horizon + 1:
                continue
            lot = float(lot_sizes[row.underlying])
            entry_close, spot_entry = entry_rec; exit_close, spot_exit = exit_rec
            record = {"signal_timestamp": stamp, "timestamp": entry_day, "exit_timestamp": exit_day,
                "underlying": row.underlying, "option_type": row.option_type, "expiry": row.expiry,
                "strike": float(row.strike), "dte": float(row.dte_calendar_days), "moneyness": float(row.moneyness),
                "volume": float(row.volume), "open_interest": float(row.open_interest),
                "prediction": float(row.prediction), "vega_rank_score": float(row.prediction * row.vega),
                "lot": lot, "entry": entry_close, "exit": exit_close, "spot_entry": spot_entry,
                "spot_exit": spot_exit, "gross_option_pnl": (exit_close - entry_close) * lot,
                "delta": float(entry_feat.delta), "vega": float(entry_feat.vega),
                "theta": float(entry_feat.theta), "iv_entry": float(entry_feat.iv), "vega_entry": float(entry_feat.vega),
                "iv_exit": float(exit_feat.iv), "trade_days": max(1, (exit_day - entry_day).days)}
            trades.append(record)
        return trades

    groups = list(oos.groupby(["timestamp", "option_type"], sort=True))
    top_rows, bottom_rows, atm_rows, vega_rows = [], [], [], []
    for _, group in groups:
        count = max(1, int(math.ceil(len(group) * .10)))
        top_rows.append(group.nlargest(count, "prediction"))
        bottom_rows.append(group.nsmallest(count, "prediction"))
        atm = group.loc[group.moneyness.abs().lt(.02)]
        if not atm.empty: atm_rows.append(atm.nlargest(max(1, int(math.ceil(len(atm) * .10))), "prediction"))
        vega_rows.append(group.assign(_rank_score=group.prediction * group.vega).nlargest(count, "_rank_score"))
    signals = {"top_decile": pd.concat(top_rows, ignore_index=True), "bottom_decile": pd.concat(bottom_rows, ignore_index=True),
        "all_contracts": oos.copy(), "top_decile_atm": pd.concat(atm_rows, ignore_index=True) if atm_rows else oos.iloc[:0],
        "vega_weighted_top_decile": pd.concat(vega_rows, ignore_index=True)}
    global_n = max(1, int(math.ceil(len(oos) * .10)))
    signals["global_top_decile"] = oos.nlargest(global_n, "prediction")
    signals["global_bottom_decile"] = oos.nsmallest(global_n, "prediction")
    rng = np.random.default_rng(rng_seed)
    random_samples = []
    for seed in range(100):
        seed_rng = np.random.default_rng(seed)
        parts = []
        for _, group in groups:
            n = max(1, int(math.ceil(len(group) * .10)))
            chosen = seed_rng.choice(group.index.to_numpy(), size=min(n, len(group)), replace=False)
            parts.append(group.loc[chosen])
        random_samples.append((seed, pd.concat(parts, ignore_index=True)))

    def fee_pnl(t: pd.DataFrame, slip: float) -> tuple[np.ndarray, np.ndarray]:
        lot = t.lot.to_numpy(float)
        entry = t.entry.to_numpy(float); exit_ = t.exit.to_numpy(float)
        gross = t.gross_option_pnl.to_numpy(float) - slip * (entry + exit_) * lot
        buy = entry * (1 + slip) * lot; sell = exit_ * (1 - slip) * lot
        brokerage = 2 * float(costs["brokerage_per_order"])
        exchange = (buy + sell) * float(costs["exchange_rate"])
        sebi = (buy + sell) * float(costs["sebi_per_crore"]) / 10_000_000
        stamp = buy * float(costs["stamp_buy_rate"])
        stt = sell * float(costs["stt_sell_rate"])
        gst = (brokerage + exchange) * float(costs["gst_rate"])
        net = gross - brokerage - exchange - sebi - stamp - stt - gst
        return gross, net

    def summarise(trades: list[dict[str, Any]], slip: float) -> dict[str, Any]:
        t = pd.DataFrame(trades)
        if t.empty: return {"trades": 0, "gross_pnl": 0.0, "net_pnl": 0.0, "win_rate_pct": 0.0, "sharpe": 0.0, "max_drawdown": 0.0}
        gross, net = fee_pnl(t, slip)
        daily = pd.Series(net, index=pd.to_datetime(t.timestamp)).groupby(level=0).sum().sort_index()
        equity = daily.cumsum(); dd = equity - equity.cummax(); std = daily.std(ddof=1)
        return {"trades": len(t), "gross_pnl": float(gross.sum()), "net_pnl": float(net.sum()),
            "win_rate_pct": float((net > 0).mean() * 100),
            "sharpe": float(daily.mean() / std * math.sqrt(252)) if std and np.isfinite(std) else 0.0,
            "max_drawdown": float(dd.min()) if len(dd) else 0.0}

    def timestamp_return_spread(top_trades: list[dict[str, Any]], bottom_trades: list[dict[str, Any]], slip: float) -> dict[str, Any]:
        def returns(trades: list[dict[str, Any]]) -> pd.Series:
            t = pd.DataFrame(trades)
            if t.empty:
                return pd.Series(dtype=float)
            _, net = fee_pnl(t, slip)
            premium = t.entry.to_numpy(float) * t.lot.to_numpy(float)
            t["return_on_premium"] = net / np.maximum(premium, 1e-12)
            return t.groupby(pd.to_datetime(t.timestamp).dt.normalize()).return_on_premium.mean().sort_index()
        top_ret, bottom_ret = returns(top_trades), returns(bottom_trades)
        paired = pd.concat([top_ret.rename("top"), bottom_ret.rename("bottom")], axis=1)
        spread = paired.top - paired.bottom
        expected_entry_dates = []
        for signal_stamp in sorted(pd.to_datetime(oos.timestamp).dropna().unique()):
            idx = date_ix.get(pd.Timestamp(signal_stamp))
            if idx is not None and idx + horizon + 1 < len(calendar):
                expected_entry_dates.append(pd.Timestamp(calendar[idx + 1]))
        spread = spread.reindex(pd.DatetimeIndex(expected_entry_dates).drop_duplicates().sort_values())
        non_overlap = _non_overlapping_t_stats(spread, horizon)
        valid_spread = spread.dropna()
        return {"timestamps": len(valid_spread), "sample_size": len(valid_spread),
            "excluded_timestamps_without_valid_top_and_bottom": int(oos.timestamp.nunique() - len(valid_spread)),
            "mean": float(valid_spread.mean()) if len(valid_spread) else None,
            "median": float(valid_spread.median()) if len(valid_spread) else None,
            "win_rate_pct": float((valid_spread > 0).mean() * 100) if len(valid_spread) else None,
            "t_stat": non_overlap["overall_t_stat"],
            "non_overlapping_5_day_samples": non_overlap["offsets"],
            "non_overlapping_mean_t_stat": non_overlap["mean_offset_t_stat"]}

    output: dict[str, Any] = {"random_decile": {"seeds": 100, "seed_base": 0}, "same_oos_rows": int(len(oos))}
    for name, selected in signals.items():
        trades = materialize(selected)
        output[name] = {f"slippage_{pct:g}pct": summarise(trades, pct / 100) for pct in (0.0, .5, 1.0)}
    top_execution = materialize(signals["top_decile"])
    bottom_execution = materialize(signals["bottom_decile"])
    output["per_timestamp_top_minus_bottom_return_on_premium"] = {
        f"slippage_{pct:g}pct": timestamp_return_spread(top_execution, bottom_execution, pct / 100)
        for pct in (0.0, .5, 1.0)}
    def coverage(selected: pd.DataFrame) -> dict[str, Any]:
        by_side = {}
        for side, subset in selected.groupby("option_type", sort=True):
            entry_valid = exit_valid = both = 0
            for row in subset.itertuples():
                ix = date_ix.get(pd.Timestamp(row.timestamp))
                if ix is None or ix + horizon + 1 >= len(calendar):
                    continue
                entry_day = pd.Timestamp(calendar[ix + 1]); exit_day = pd.Timestamp(calendar[ix + horizon + 1])
                key = (row.underlying, pd.Timestamp(row.expiry), float(row.strike), row.option_type)
                entry_rec, exit_rec = price_map.get((*key, entry_day)), price_map.get((*key, exit_day))
                has_entry = entry_rec is not None and np.isfinite(entry_rec[0]) and entry_rec[0] > 0
                has_exit = exit_rec is not None and np.isfinite(exit_rec[0]) and exit_rec[0] > 0
                entry_valid += int(has_entry); exit_valid += int(has_exit); both += int(has_entry and has_exit)
            by_side[str(side)] = {"selected": len(subset), "valid_entry": entry_valid, "valid_exit": exit_valid,
                "valid_entry_and_exit": both, "coverage_pct": 100 * both / len(subset) if len(subset) else None}
        total = len(selected); valid = sum(item["valid_entry_and_exit"] for item in by_side.values())
        selected_dates = set(pd.to_datetime(selected.timestamp).dt.normalize())
        valid_dates = set()
        for side, subset in selected.groupby("option_type", sort=True):
            for row in subset.itertuples():
                ix = date_ix.get(pd.Timestamp(row.timestamp))
                if ix is None or ix + horizon + 1 >= len(calendar): continue
                entry_day, exit_day = pd.Timestamp(calendar[ix + 1]), pd.Timestamp(calendar[ix + horizon + 1])
                key = (row.underlying, pd.Timestamp(row.expiry), float(row.strike), row.option_type)
                a, b = price_map.get((*key, entry_day)), price_map.get((*key, exit_day))
                if a is not None and b is not None and a[0] > 0 and b[0] > 0:
                    valid_dates.add(pd.Timestamp(row.timestamp).normalize())
        return {"selected": total, "valid_entry_and_exit": valid,
            "coverage_pct": 100 * valid / total if total else None, "selected_timestamps": len(selected_dates),
            "timestamps_with_at_least_one_valid_trade": len(valid_dates),
            "timestamps_without_any_valid_trade": len(selected_dates - valid_dates),
            "missing_trade_timestamps_excluded_from_return_means": True, "by_option_type": by_side}
    output["coverage"] = {"top_decile": coverage(signals["top_decile"]),
        "bottom_decile": coverage(signals["bottom_decile"])}
    def composition(selected: pd.DataFrame, trades: list[dict[str, Any]], slip: float) -> dict[str, Any]:
        t = pd.DataFrame(trades)
        if t.empty:
            return {"trades": 0, "distinct_dates": 0}
        gross, net = fee_pnl(t, slip)
        t["pnl"] = net
        t["premium"] = t.entry
        t["dte_bucket"] = pd.cut(t.dte, [0, 7, 30, 90, np.inf], labels=["1-7", "8-30", "31-90", "91+"], include_lowest=True)
        t["abs_moneyness_bucket"] = pd.cut(t.moneyness.abs(), [0, .02, .05, .10, np.inf], labels=["<2%", "2-5%", "5-10%", ">10%"], include_lowest=True)
        dates = t.groupby(pd.to_datetime(t.timestamp).dt.normalize()).pnl.sum().sort_values()
        total_pnl = float(t.pnl.sum())
        return {"trades": len(t), "CE_share_pct": float((t.option_type == "CE").mean() * 100),
            "dte_bucket_shares_pct": {str(k): float(v * 100) for k, v in t.dte_bucket.value_counts(normalize=True, dropna=False).items()},
            "abs_moneyness_bucket_shares_pct": {str(k): float(v * 100) for k, v in t.abs_moneyness_bucket.value_counts(normalize=True, dropna=False).items()},
            "mean_premium": float(t.premium.mean()), "distinct_dates": int(t.timestamp.dt.normalize().nunique()),
            "worst_5_dates_pnl_share_pct": float(dates.head(5).sum() / total_pnl * 100) if total_pnl else None}
    composition_sets = {"top": signals["top_decile"], "bottom": signals["bottom_decile"], "all": signals["all_contracts"]}
    output["composition"] = {name: composition(rows, materialize(rows), .01) for name, rows in composition_sets.items()}
    rand_results = {}
    for pct in (0.0, .5, 1.0):
        results = [summarise(materialize(sample), pct / 100) for _, sample in random_samples]
        rand_results[f"slippage_{pct:g}pct"] = {key: {"mean": float(np.mean([x[key] for x in results])),
            "p05": float(np.quantile([x[key] for x in results], .05)), "p95": float(np.quantile([x[key] for x in results], .95))}
            for key in ("gross_pnl", "net_pnl", "win_rate_pct", "sharpe")}
    output["random_decile"].update(rand_results)
    liquidity_report = {}
    for bucket, bucket_frame in oos.groupby("liquidity_bucket", sort=True):
        bucket_signals = []
        for _, group in bucket_frame.groupby(["timestamp", "option_type"], sort=True):
            bucket_signals.append(group.nlargest(max(1, int(math.ceil(len(group) * .10))), "prediction"))
        selected = pd.concat(bucket_signals, ignore_index=True) if bucket_signals else bucket_frame.iloc[:0]
        trades = materialize(selected)
        bucket_ic = _timestamp_ic_metrics(bucket_frame, bucket_frame.prediction.to_numpy(float), horizon)
        liquidity_report[str(bucket)] = {"rows": len(bucket_frame), "timestamps": int(bucket_frame.timestamp.nunique()),
            "mean_ic": bucket_ic["all"]["mean_ic"],
            "top_decile_net_pnl_slippage_0_5pct": summarise(trades, .005)["net_pnl"],
            "top_decile_trades": len(trades)}
    output["by_liquidity_bucket"] = liquidity_report
    # P&L attribution from entry Greeks; residual captures gamma, vanna, vol convexity and model/price mismatch.
    for name in ("top_decile", "bottom_decile"):
        trades = pd.DataFrame(materialize(signals[name]))
        totals = {"trades": len(trades), "delta_pnl": 0.0, "vega_pnl": 0.0, "theta_pnl": 0.0, "residual_pnl": 0.0}
        if not trades.empty:
            actual = trades.gross_option_pnl.to_numpy(float)
            delta = trades.delta.to_numpy(float) * (trades.spot_exit.to_numpy(float) - trades.spot_entry.to_numpy(float)) * trades.lot.to_numpy(float)
            vega = trades.vega.to_numpy(float) * ((trades.iv_exit.to_numpy(float) - trades.iv_entry.to_numpy(float)) * 100) * trades.lot.to_numpy(float)
            theta = trades.theta.to_numpy(float) * trades.trade_days.to_numpy(float) * trades.lot.to_numpy(float)
            totals.update({"realized_delta_iv_vol_points_mean": float(((trades.iv_exit - trades.iv_entry) * 100).mean()),
                "delta_iv_vol_points_median": float(((trades.iv_exit - trades.iv_entry) * 100).median()),
                "round_trip_cost_vol_points_at_1pct_mean": float((.01 * (trades.entry + trades.exit) / trades.vega_entry.replace(0, np.nan)).replace([np.inf, -np.inf], np.nan).mean()),
                "delta_pnl": float(delta.sum()), "vega_pnl": float(vega.sum()),
                "theta_pnl": float(theta.sum()), "residual_pnl": float((actual - delta - vega - theta).sum())})
        output[name + "_greek_attribution"] = totals
    output["top_bottom_realized_delta_iv_spread_vol_points"] = (
        output["top_decile_greek_attribution"].get("realized_delta_iv_vol_points_mean", 0.0) -
        output["bottom_decile_greek_attribution"].get("realized_delta_iv_vol_points_mean", 0.0))
    # Hedge with the underlying; option slippage applies only to the option legs.
    hedged = pd.DataFrame(materialize(signals["top_decile"]))
    hedge_report = {"entry_only": {}, "daily_rebalanced": {}}
    if not hedged.empty:
        delta_hedge = -hedged.delta.to_numpy(float) * hedged.lot.to_numpy(float) * (hedged.spot_exit.to_numpy(float) - hedged.spot_entry.to_numpy(float))
        entry_turnover = 2 * abs(hedged.delta.to_numpy(float) * hedged.lot.to_numpy(float) * hedged.spot_entry.to_numpy(float))
        entry_hedge_cost = entry_turnover * .0002 + 2 * float(costs["brokerage_per_order"])
        rebalance_pnl, rebalance_turnover, rebalance_orders = [], [], []
        for tr in hedged.itertuples(index=False):
            start_i, end_i = date_ix[pd.Timestamp(tr.timestamp)], date_ix[pd.Timestamp(tr.exit_timestamp)]
            position = 0.0; pnl = turnover = 0.0; orders = 0
            prior_spot = float(tr.spot_entry)
            for day_i in range(start_i, end_i + 1):
                day = pd.Timestamp(calendar[day_i])
                key = (tr.underlying, pd.Timestamp(tr.expiry), float(tr.strike), tr.option_type, day)
                rec = price_map.get(key); feat = feature_map.get(key)
                if rec is None or feat is None: continue
                spot = float(rec[1]); desired = -float(feat.delta) * float(tr.lot)
                if day_i > start_i: pnl += position * (spot - prior_spot)
                turnover += abs(desired - position) * spot
                if desired != position: orders += 1
                position = desired; prior_spot = spot
            turnover += abs(position * prior_spot); orders += int(position != 0)
            rebalance_pnl.append(pnl); rebalance_turnover.append(turnover); rebalance_orders.append(orders)
        rebalance_pnl = np.asarray(rebalance_pnl); rebalance_turnover = np.asarray(rebalance_turnover); rebalance_orders = np.asarray(rebalance_orders)
        for pct in (0.0, .5, 1.0):
            slip = pct / 100
            option_gross, option_net = fee_pnl(hedged, slip)
            for label, hpnl, hcost in (
                ("entry_only", delta_hedge, entry_turnover * .0002 + 2 * float(costs["brokerage_per_order"])),
                ("daily_rebalanced", rebalance_pnl, rebalance_turnover * .0002 + rebalance_orders * float(costs["brokerage_per_order"]))):
                gross = option_gross + hpnl
                net = option_net + hpnl - hcost
                daily = pd.Series(net, index=pd.to_datetime(hedged.timestamp)).groupby(level=0).sum()
                std = daily.std(ddof=1)
                hedge_report[label][f"slippage_{pct:g}pct"] = {"trades": len(hedged), "gross_pnl": float(gross.sum()),
                    "net_pnl": float(net.sum()), "hedge_cost": float(hcost.sum()),
                    "hedge_underlying_cost_rate": .0002, "option_slippage_applied_to_hedge": False,
                    "win_rate_pct": float((net > 0).mean() * 100),
                    "sharpe": float(daily.mean() / std * math.sqrt(252)) if std and np.isfinite(std) else 0.0}
    output["delta_hedged_top_decile"] = hedge_report
    output["execution"] = {"signal_at": "close t", "entry_at": "close t+1", "exit_at": f"close t+1+{horizon}",
        "zero_to_one_dte_excluded": True, "random_seed_count": 100, "fees": "brokerage, STT, exchange, GST, SEBI and stamp duty"}
    return output


def time_split_by_timestamp(frame: pd.DataFrame, embargo: int = 5) -> dict[str, list[int]]:
    times = pd.Index(frame.timestamp.drop_duplicates().sort_values())
    n = len(times)
    holdout_start = int(n * 0.90)
    train_end, val_end = int(holdout_start * 0.70), int(holdout_start * 0.85)
    train_times = set(times[:max(0, train_end - embargo)])
    val_times = set(times[train_end:min(holdout_start, val_end - embargo)])
    test_times = set(times[val_end:max(val_end, holdout_start - embargo)])
    holdout_times = set(times[holdout_start:])
    return {"train": frame.index[frame.timestamp.isin(train_times)].tolist(), "val": frame.index[frame.timestamp.isin(val_times)].tolist(), "test": frame.index[frame.timestamp.isin(test_times)].tolist(), "holdout": frame.index[frame.timestamp.isin(holdout_times)].tolist(), "train_timestamps": list(map(str, sorted(train_times))), "val_timestamps": list(map(str, sorted(val_times))), "test_timestamps": list(map(str, sorted(test_times))), "holdout_timestamps": list(map(str, sorted(holdout_times))), "embargo_timestamps": int(embargo)}


class OptionsTrainingInterrupted(Exception):
    pass


def train_options_model(
    raw: pd.DataFrame, timeframe: str, stop: threading.Event, publish: Any,
    resume_rounds: int = 0, resume_anyway: bool = False,
    prepared_frame: pd.DataFrame | None = None, target_column: str = "target_iv_change",
    model_seed: int = 42, liquidity_filter: bool = False, write_model: bool = True,
    include_structure_model: bool = True, run_execution_controls: bool = False,
    iv_source: str = "mid",
) -> dict[str, Any]:
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    config = load_config()
    horizon = int(config["forward_candles"])
    random.seed(model_seed)
    np.random.seed(model_seed)
    publish(stage="VALIDATING", detail=f"Validating pooled option rows for {timeframe}.")
    frame = prepared_frame.copy() if prepared_frame is not None else build_options_features(raw, timeframe, iv_source=iv_source)
    filter_counts = dict(frame.attrs.get("filter_counts", {}))
    if not resume_rounds:
        assert_no_lookahead(raw, timeframe, horizon, iv_source=iv_source)
    before_nan_filter = len(frame)
    frame = frame.dropna(subset=list(dict.fromkeys(OPTION_FEATURES + RIDGE_FEATURES + LABEL_COLUMNS))).reset_index(drop=True)
    filter_counts["feature_or_target_nan_rows_dropped"] = before_nan_filter - len(frame)
    if stop.is_set():
        raise OptionsTrainingInterrupted
    if frame.empty:
        raise RuntimeError("No option rows remain after validation, liquidity filters, features and labels.")
    if target_column not in frame:
        raise ValueError(f"Target column {target_column!r} not present in prepared feature frame.")
    frame["target_iv_change"] = frame[target_column].astype(float)
    if liquidity_filter:
        volume_cut = frame.groupby("timestamp").volume.transform(lambda values: values.quantile(.5))
        oi_cut = frame.groupby("timestamp").open_interest.transform(lambda values: max(float(config["minimum_open_interest"]), float(values.quantile(.5))))
        frame["liquidity_bucket"] = np.where((frame.volume >= volume_cut) & (frame.open_interest >= oi_cut), "high", "low")
        low_liquidity = int((frame.liquidity_bucket != "high").sum())
        frame = frame.loc[frame.liquidity_bucket.eq("high")].copy().reset_index(drop=True)
        filter_counts["higher_liquidity_rows_dropped"] = low_liquidity
    publish(stage="BUILDING_CONTRACT_FEATURES", detail=f"Built causal features for {len(frame):,} contract rows.", rows=len(frame))
    times = pd.Index(frame.timestamp.drop_duplicates().sort_values())
    holdout_start = int(len(times) * .90)
    prehold = times[:holdout_start]
    holdout_times = set(times[holdout_start:])
    if len(prehold) < 20:
        raise RuntimeError("Not enough timestamps for five expanding walk-forward folds and a final holdout.")
    params = {"n_estimators": 500, "max_depth": 3, "learning_rate": .03,
              "min_child_weight": 10, "subsample": .8, "colsample_bytree": .8,
              "reg_lambda": 10.0, "objective": "reg:squarederror", "eval_metric": "rmse",
              "random_state": model_seed, "seed": model_seed, "n_jobs": 1, "early_stopping_rounds": 30}
    fold_specs = []
    n = len(prehold)
    for fold in sorted(range(5)):
        test_start = int(n * (.50 + .10 * fold))
        test_end = max(1, n - horizon) if fold == 4 else int(n * (.60 + .10 * fold))
        test_start = min(test_start, n - 1)
        test_end = max(test_start + 1, min(test_end, n))
        val_end = max(0, test_start - horizon)
        val_start = max(0, val_end - max(horizon * 2, int(n * .05)))
        train_end = max(0, val_start - horizon)
        if train_end < 1 or val_start >= val_end:
            continue
        fold_specs.append((prehold[:train_end], prehold[val_start:val_end], prehold[test_start:test_end]))
    if len(fold_specs) != 5:
        raise RuntimeError("Could not form five expanding folds with validation and embargo windows.")
    feature_columns = list(OPTION_FEATURES)
    importance_totals = pd.Series(0.0, index=feature_columns)
    importance_counts = pd.Series(0, index=feature_columns)
    oos_parts, fold_reports, best_iterations = [], [], []
    structural_parts = []
    y = frame.target_iv_change.astype(float)
    for fold_no, (tr_times, va_times, te_times) in enumerate(fold_specs, 1):
        if stop.is_set():
            raise OptionsTrainingInterrupted
        tr = frame.index[frame.timestamp.isin(tr_times)].to_numpy()
        va = frame.index[frame.timestamp.isin(va_times)].to_numpy()
        te = frame.index[frame.timestamp.isin(te_times)].to_numpy()
        fold_features = list(OPTION_FEATURES)
        dropped_fold = []
        while True:
            xf = frame[fold_features].astype(float)
            model_fold = XGBRegressor(**params)
            model_fold.fit(xf.iloc[tr], y.iloc[tr], eval_set=[(xf.iloc[tr], y.iloc[tr]), (xf.iloc[va], y.iloc[va])], verbose=False)
            booster_gain = model_fold.get_booster().get_score(importance_type="gain")
            gain = {name: float(booster_gain.get(name, 0.0)) for name in fold_features}
            retained, zeros = select_nonzero_training_features(fold_features, gain)
            if not zeros or retained == fold_features:
                break
            dropped_fold.extend(zeros)
            fold_features = retained
        fold_history = model_fold.evals_result()
        for round_no, (train_rmse, valid_rmse) in enumerate(zip(fold_history["validation_0"]["rmse"], fold_history["validation_1"]["rmse"]), 1):
            logger.info("options %s fold %d round %d train RMSE %.6f valid RMSE %.6f", timeframe, fold_no, round_no, train_rmse, valid_rmse)
        prediction = model_fold.predict(frame.loc[te, fold_features].astype(float))
        fold_rows = frame.iloc[te].copy()
        fold_rows["_frame_index"] = te
        fold_rows["_fold"] = fold_no
        fold_rows["prediction"] = prediction
        fold_rows["train_mean_prediction"] = float(y.iloc[tr].mean())
        fold_rows["zero_prediction"] = 0.0
        ridge = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
        ridge.fit(frame.loc[tr, RIDGE_FEATURES].astype(float), y.iloc[tr])
        fold_rows["ridge_prediction"] = ridge.predict(frame.loc[te, RIDGE_FEATURES].astype(float))
        oos_parts.append(fold_rows)
        if include_structure_model:
            structural_columns = ["moneyness", "dte_trading_days", "option_type_flag"]
            structural_model = XGBRegressor(**params)
            structural_model.fit(frame.loc[tr, structural_columns].astype(float), y.iloc[tr],
                eval_set=[(frame.loc[tr, structural_columns].astype(float), y.iloc[tr]),
                          (frame.loc[va, structural_columns].astype(float), y.iloc[va])], verbose=False)
            structural_parts.append(pd.DataFrame({"timestamp": frame.loc[te, "timestamp"].to_numpy(),
                "option_type": frame.loc[te, "option_type"].to_numpy(), "target_iv_change": y.iloc[te].to_numpy(),
                "prediction": structural_model.predict(frame.loc[te, structural_columns].astype(float))}))
        rmse_fold = float(mean_squared_error(fold_rows.target_iv_change, prediction) ** .5)
        fold_ic = _timestamp_ic_metrics(fold_rows, prediction, horizon)["all"]["mean_ic"]
        fold_reports.append({"fold": fold_no, "train_timestamps": len(tr_times), "validation_timestamps": len(va_times),
            "oos_timestamps": len(te_times), "train_range": [str(min(tr_times)), str(max(tr_times))],
            "validation_range": [str(min(va_times)), str(max(va_times))], "oos_range": [str(min(te_times)), str(max(te_times))],
            "rmse": rmse_fold, "mean_ic": fold_ic,
            "best_iteration": int(getattr(model_fold, "best_iteration", params["n_estimators"] - 1)) + 1,
            "feature_columns": fold_features, "zero_importance_features_dropped": sorted(set(dropped_fold))})
        best_iterations.append(fold_reports[-1]["best_iteration"])
        for name in feature_columns:
            importance_totals[name] += gain.get(name, 0.0)
            importance_counts[name] += 1
    oos = pd.concat(oos_parts, ignore_index=True)
    structural_oos = pd.concat(structural_parts, ignore_index=True) if structural_parts else pd.DataFrame()
    importance_history = {name: float(importance_totals[name] / max(1, importance_counts[name]))
                          for name in feature_columns}
    importance_history = dict(sorted(importance_history.items(), key=lambda item: item[1], reverse=True))
    final_oos = (oos, fold_reports, best_iterations)
    if final_oos is None:
        raise RuntimeError("Walk-forward fitting did not produce OOS predictions.")
    oos, fold_reports, best_iterations = final_oos
    if stop.is_set():
        raise OptionsTrainingInterrupted
    oos = oos.sort_values(["timestamp", "underlying", "expiry", "strike", "option_type"]).reset_index(drop=True)
    oos_times = int(oos.timestamp.nunique())
    y_oos = oos.target_iv_change.to_numpy(float)
    predictions = {"xgboost": oos.prediction.to_numpy(float),
                   "train_mean": oos.train_mean_prediction.to_numpy(float),
                   "zero_change": oos.zero_prediction.to_numpy(float),
                   "ridge": oos.ridge_prediction.to_numpy(float)}
    rmse_values = {name: float(mean_squared_error(y_oos, pred) ** .5) for name, pred in predictions.items()}
    ic_metrics = _timestamp_ic_metrics(oos.rename(columns={"prediction": "prediction"}), predictions["xgboost"], horizon)
    overall_ic = float(ic_metrics["all"]["mean_ic"])
    output_dir = ROOT / "models"
    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / f"xgb_opt_{timeframe}.pkl"
    incumbent_rmse = incumbent_ic = None
    incumbent_comparison: dict[str, Any] = {"available": False}
    if model_path.exists():
        incumbent = joblib.load(model_path)
        incumbent_model = incumbent["model"]
        incumbent_features = incumbent.get("feature_columns", feature_columns)
        if set(incumbent_features).issubset(frame.columns):
            incumbent_pred = incumbent_model.predict(frame.loc[oos._frame_index, incumbent_features].astype(float).to_numpy())
            incumbent_rmse = float(mean_squared_error(y_oos, incumbent_pred) ** .5)
            incumbent_ic = float(_timestamp_ic_metrics(oos, incumbent_pred, horizon)["all"]["mean_ic"])
            incumbent_comparison = {"available": True, "rows": len(oos), "timestamps": oos_times,
                "features": list(incumbent_features), "feature_count": len(incumbent_features),
                "metric": "RMSE and timestamp-mean cross-sectional Spearman IC, recomputed on these candidate OOS rows and target",
                "candidate_target": target_column,
                "incumbent_training_target": incumbent.get("metrics", {}).get("target", "unknown"),
                "incumbent_rmse_on_candidate_rows": incumbent_rmse,
                "incumbent_mean_ic_on_candidate_rows": incumbent_ic,
                "gate_comparison_passed": bool(rmse_values["xgboost"] <= incumbent_rmse and overall_ic >= incumbent_ic)}
    # A final model is fit only on the pre-holdout history. The final 10% is reported separately and never gates/tunes.
    x = frame[feature_columns].astype(float)
    y = frame.target_iv_change.astype(float)
    pre_idx = frame.index[frame.timestamp.isin(prehold[:-horizon] if horizon else prehold)].to_numpy()
    hold_idx = frame.index[frame.timestamp.isin(holdout_times)].to_numpy()
    final_rounds = max(1, int(np.median(best_iterations)))
    final_params = {**params, "n_estimators": final_rounds}
    # Early stopping is selected from each walk-forward validation window. The
    # final pre-holdout refit uses that selected round count and has no eval set.
    final_params.pop("early_stopping_rounds", None)
    model = XGBRegressor(**final_params)
    model.fit(x.iloc[pre_idx], y.iloc[pre_idx], verbose=False)
    final_gain = model.get_booster().get_score(importance_type="gain")
    feature_columns, final_zero_dropped = select_nonzero_training_features(feature_columns,
        {name: float(final_gain.get(name, 0.0)) for name in feature_columns})
    if final_zero_dropped:
        final_params["n_estimators"] = max(1, int(np.median(best_iterations)))
        model = XGBRegressor(**final_params)
        model.fit(frame.loc[pre_idx, feature_columns].astype(float), y.iloc[pre_idx], verbose=False)
    else:
        final_zero_dropped = []
    x = frame[feature_columns].astype(float)
    hold_pred = model.predict(x.iloc[hold_idx]) if len(hold_idx) else np.array([])
    hold_rows = frame.iloc[hold_idx].copy()
    hold_predictions: dict[str, np.ndarray] = {"xgboost": hold_pred}
    if len(hold_idx):
        hold_mean = float(y.iloc[pre_idx].mean())
        hold_predictions["train_mean"] = np.full(len(hold_idx), hold_mean)
        hold_predictions["zero_change"] = np.zeros(len(hold_idx))
        hold_ridge = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
        hold_ridge.fit(frame.loc[pre_idx, RIDGE_FEATURES].astype(float), y.iloc[pre_idx])
        hold_predictions["ridge"] = hold_ridge.predict(frame.loc[hold_idx, RIDGE_FEATURES].astype(float))
        hold_ic = _timestamp_ic_metrics(hold_rows, hold_pred, horizon)
        holdout_rmse = {name: float(mean_squared_error(y.iloc[hold_idx], pred) ** .5)
                        for name, pred in hold_predictions.items()}
    else:
        hold_ic = _timestamp_ic_metrics(hold_rows, hold_pred, horizon)
        holdout_rmse = {"xgboost": None, "train_mean": None, "zero_change": None, "ridge": None}
    holdout = {"rows": len(hold_idx), "timestamps": len(holdout_times),
               "rmse": holdout_rmse["xgboost"], "baselines": {name: {"rmse": value}
                   for name, value in holdout_rmse.items() if name != "xgboost"},
               "ic_statistics": hold_ic,
               "used_for_gate_or_tuning": False}
    reasons = options_gate_reasons(rmse_values["xgboost"], overall_ic, rmse_values["train_mean"],
        0.0, incumbent_rmse, incumbent_ic, oos_times, ridge_rmse=rmse_values["ridge"])
    oos["actual_iv_change"] = oos.target_iv_change
    group_metrics = {"option_type": {}}
    for kind, group in oos.groupby("option_type"):
        pred = group.prediction.to_numpy(float)
        stats = _timestamp_ic_metrics(group, pred, horizon)
        group_metrics["option_type"][str(kind)] = {"rows": len(group), "rmse": float(mean_squared_error(group.actual_iv_change, pred) ** .5), "spearman_ic": stats["all"]["mean_ic"], **stats["all"]}
    backtest = _execution_control_backtests(oos, frame, raw, config["costs"], config["lot_sizes"], horizon) if run_execution_controls else _cost_aware_oos_backtest(oos, raw, config["costs"], config["lot_sizes"], horizon)
    if run_execution_controls:
        relative_value = _cost_aware_oos_backtest(oos, raw, config["costs"], config["lot_sizes"], horizon)
        backtest["relative_value_vega_neutral_pair"] = relative_value.get("top_bottom_matched_pair", {})
    spread_gate = backtest.get("per_timestamp_top_minus_bottom_return_on_premium", {}).get("slippage_1pct", {})
    spread_t = spread_gate.get("non_overlapping_mean_t_stat")
    if spread_gate.get("mean") is None or spread_t is None or spread_gate.get("mean", 0) <= 0 or spread_t <= 2:
        reasons.append("1% slippage per-timestamp top-minus-bottom net return on premium must be positive with t-stat > 2")
    accepted = not reasons
    if not structural_oos.empty:
        structural_y = structural_oos.target_iv_change.to_numpy(float)
        structural_pred = structural_oos.prediction.to_numpy(float)
        structural_ic = _timestamp_ic_metrics(structural_oos, structural_pred, horizon)
        structural_rmse = float(mean_squared_error(structural_y, structural_pred) ** .5)
        structural_report = {"features": ["moneyness", "dte_trading_days", "option_type_flag"],
            "rmse": structural_rmse, "mean_ic": structural_ic["all"]["mean_ic"],
            "matches_full_model_rmse_within_1pct": abs(structural_rmse - rmse_values["xgboost"]) <= .01 * rmse_values["xgboost"],
            "interpretation": "edge is structural, not predictive" if abs(structural_rmse - rmse_values["xgboost"]) <= .01 * rmse_values["xgboost"] else "full feature model differs from structure-only model"}
    else:
        structural_report = None
    no_2020 = oos.loc[pd.to_datetime(oos.timestamp).dt.year.ne(2020)].copy()
    no_2020_ic = _timestamp_ic_metrics(no_2020, no_2020.prediction.to_numpy(float), horizon)
    gain_report = {"importance_type": "gain", "mean_gain_across_folds": importance_history,
        "fold_feature_columns": {str(item["fold"]): item["feature_columns"] for item in fold_reports},
        "final_pre_holdout_model_gain": {name: float(model.get_booster().get_score(importance_type="gain").get(name, 0.0)) for name in feature_columns}}
    placebo_report = _placebo_reports(oos, frame, horizon)
    split_sizes = {"walk_forward_folds": 5, "walk_forward_oos_timestamps": oos_times,
                   "holdout_timestamps": len(holdout_times), "holdout_rows": len(hold_idx),
                   "holdout_range": {"first": str(min(holdout_times)) if holdout_times else None,
                                     "last": str(max(holdout_times)) if holdout_times else None}}
    metrics = {"target": target_column, "iv_source": iv_source, "model_seed": model_seed, "rmse": rmse_values["xgboost"], "spearman_ic": overall_ic,
        "baseline_rmse": rmse_values["train_mean"], "prior_baseline_rmse": rmse_values["train_mean"],
        "baselines": {name: {"rmse": value} for name, value in rmse_values.items() if name != "xgboost"},
        "ic_statistics": ic_metrics, "incumbent_rmse": incumbent_rmse, "incumbent_spearman_ic": incumbent_ic,
        "incumbent_comparison": incumbent_comparison,
        "oos_timestamps": oos_times, "effective_sample_size": oos_times / max(1, horizon),
        "accepted": accepted, "reasons": reasons, "split_sizes": split_sizes,
        "rows_dropped_by_filter": filter_counts, "eod_data_label": "EOD data: slippage is an assumption",
        "eod_slippage_pct": float(config.get("eod_slippage_pct", .5)),
        "eod_slippage_rows": int(raw.get("_eod_slippage_assumption", pd.Series(False, index=raw.index)).fillna(False).astype(bool).sum()),
        "best_iteration": final_rounds, "walk_forward": fold_reports, "untouched_holdout": holdout,
        "by_option_type": group_metrics["option_type"], "backtest": backtest,
        "feature_columns": feature_columns, "feature_importance": gain_report,
        "zero_importance_features_dropped_and_rerun": {**{str(item["fold"]): item["zero_importance_features_dropped"] for item in fold_reports}, "final_model": final_zero_dropped},
        "leakage_audit": {"zero_importance_selection_scope": "within each fold, using only that fold's early-stopped training model gain; no pooled OOS importance drives feature selection"},
        "placebo_tests": placebo_report, "structure_only_model": structural_report,
        "excluding_2020": {"rows": len(no_2020), "oos_timestamps": int(no_2020.timestamp.nunique()),
            "rmse": float(mean_squared_error(no_2020.target_iv_change, no_2020.prediction) ** .5) if len(no_2020) else None,
            "mean_ic": no_2020_ic["all"]["mean_ic"], "ic_statistics": no_2020_ic},
        "backtest": backtest}
    publish(stage="PROMOTION", detail="Applying pooled walk-forward RMSE, IC, incumbent, ridge and 500-timestamp gates.", metrics=metrics, gate_reasons=reasons)
    publish(stage="BACKTEST", detail="Running cost-aware pooled out-of-sample contract backtest.", backtest=backtest)
    if accepted and write_model:
        joblib.dump({"model": model, "feature_columns": feature_columns, "timeframe": timeframe, "metrics": metrics}, model_path)
    return {**metrics, "model_path": str(model_path) if accepted else None}

