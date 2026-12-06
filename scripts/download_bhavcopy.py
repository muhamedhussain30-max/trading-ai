"""Download, normalize, and cache NSE/BSE daily F&O bhavcopy data."""
from __future__ import annotations

import argparse
import io
import json
import logging
import re
import sys
import time
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.options.pooled_training import OPTION_RAW_COLUMNS, RAW_ROOT, _normalize_chunk, load_config  # noqa: E402
from app.data_collection.collector import get_collector  # noqa: E402

CONFIG_PATH = ROOT / "backend" / "config.yaml"
LOG = logging.getLogger("download_bhavcopy")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,hi;q=0.7",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
    "Referer": "https://www.nseindia.com/",
}


def _date_value(value: str | date) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def _url_values(config: dict[str, Any], exchange: str, day: date) -> list[str]:
    values = config.get("download_urls", {}).get(exchange, [])
    if exchange == "NSE" and len(values) >= 4:
        # NSE's UDiFF final archive replaced the legacy F&O CSV in July 2024.
        values = values[:2] if day >= date(2024, 7, 8) else values[2:]
    month = day.strftime("%b").upper()
    tokens = {"yyyy": day.strftime("%Y"), "yyyymmdd": day.strftime("%Y%m%d"),
              "ddmmyyyy": day.strftime("%d%m%Y"), "ddmmyy": day.strftime("%d%m%y"),
              "dd": day.strftime("%d"), "month": month, "mon": month,
              "year": day.strftime("%Y")}
    return [template.format(**tokens) for template in values]


def _fetch_zip(client: httpx.Client, exchange: str, day: date,
               config: dict[str, Any]) -> bytes | None:
    retries = int(config.get("request_retries", 3))
    delay = float(config.get("request_delay_seconds", 1.5))
    last_error: Exception | None = None
    for url in _url_values(config, exchange, day):
        for attempt in range(1, retries + 1):
            try:
                response = client.get(url, timeout=45)
                if response.status_code == 404:
                    LOG.info("No %s bhavcopy for %s (404): %s", exchange, day, url)
                    break
                response.raise_for_status()
                if zipfile.is_zipfile(io.BytesIO(response.content)):
                    return response.content
                if exchange == "BSE" and response.content.lstrip()[:1] not in (b"<", b"{"):
                    # BSE's published UDiFF F&O final file is a plain CSV.
                    return response.content
                raise ValueError(f"Response is not a bhavcopy archive: {url}")
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < retries:
                    LOG.warning("Download retry %d/%d for %s %s: %s", attempt, retries, exchange, day, exc)
                    time.sleep(delay * attempt)
                else:
                    LOG.warning("Download failed for %s %s: %s", exchange, day, exc)
        time.sleep(delay)
    if last_error:
        LOG.warning("No archive found for %s %s after format fallbacks: %s", exchange, day, last_error)
    return None


def _find_column(frame: pd.DataFrame, names: tuple[str, ...]) -> pd.Series | None:
    lowered = {re.sub(r"[^a-z0-9]", "", str(col).lower()): col for col in frame.columns}
    for name in names:
        col = lowered.get(re.sub(r"[^a-z0-9]", "", name.lower()))
        if col is not None:
            return frame[col]
    return None


def _read_csv_from_zip(payload: bytes) -> pd.DataFrame:
    if zipfile.is_zipfile(io.BytesIO(payload)):
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            csv_files = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if not csv_files:
                raise ValueError("ZIP archive contains no CSV file")
            data = archive.read(csv_files[0])
    else:
        data = payload
    return pd.read_csv(io.BytesIO(data), encoding_errors="replace", low_memory=False)


def _spot_lookup(underlying: str) -> dict[str, float]:
    candles = get_collector().get_stored_dataframe(underlying, "1d")
    if candles.empty or "close" not in candles:
        return {}
    stamps = pd.to_datetime(candles.get("timestamp", candles.index), errors="coerce", dayfirst=True)
    return {stamp.strftime("%Y-%m-%d"): float(close)
            for stamp, close in zip(stamps, candles.close) if pd.notna(stamp) and pd.notna(close)}


def standardize_bhavcopy(frame: pd.DataFrame, underlying: str,
                         default_vix: float = 15.0,
                         spot_lookup: dict[str, float] | None = None) -> tuple[pd.DataFrame, Counter[str]]:
    """Map legacy NSE and UDiFF NSE/BSE fields into pooled raw contract columns."""
    counts: Counter[str] = Counter(input_rows=len(frame))
    columns = {
        "timestamp": ("BizDt", "TradDt", "TIMESTAMP", "DATE", "TradeDate"),
        "underlying": ("TckrSymb", "SYMBOL", "Underlying", "Symbol"),
        "expiry": ("XpryDt", "EXPIRY_DT", "ExpiryDate", "Expiry"),
        "strike": ("StrkPric", "STRIKE_PR", "StrikePrice", "Strike"),
        "option_type": ("OptnTp", "OPTION_TYP", "OptionType", "CallPut"),
        "open": ("OpnPric", "OPEN", "OpenPrice"),
        "high": ("HghPric", "HIGH", "HighPrice"),
        "low": ("LwPric", "LOW", "LowPrice"),
        "close": ("ClsPric", "CLOSE", "ClosePrice", "LastPric"),
        "volume": ("TtlTradgVol", "CONTRACTS", "TotalTradedQty", "Volume"),
        "open_interest": ("OpnIntrst", "OPEN_INT", "OpenInterest", "OI"),
        "spot": ("UndrlygPric", "UNDERLYING", "UnderlyingValue", "SpotPrice", "UndlyngPric"),
        "underlying_price": ("UndrlygPric", "UndlyngPric", "UnderlyingValue", "SpotPrice"),
        "settlement_price": ("SttlmPric", "SETTLE_PR", "SettlementPrice", "SettlePrice"),
        "bid": ("BidPric", "BID", "BidPrice", "BestBid"),
        "ask": ("AskPric", "ASK", "AskPrice", "BestAsk"),
        "india_vix": ("IndiaVIX", "india_vix", "VIX"),
    }
    mapped = {key: _find_column(frame, aliases) for key, aliases in columns.items()}
    required = ["timestamp", "expiry", "strike", "option_type", "open", "high", "low", "close", "volume", "open_interest"]
    missing = [name for name in required if mapped[name] is None]
    if missing:
        raise ValueError(f"Unrecognized bhavcopy columns; missing {', '.join(missing)}")
    out = pd.DataFrame(index=frame.index)
    for name, series in mapped.items():
        out[name] = series if series is not None else np.nan
    if mapped["underlying"] is None:
        out["underlying"] = underlying
    out["underlying"] = out.underlying.fillna(underlying).astype(str).str.upper()
    # ISO dates are year-first; dayfirst=True silently turns 2024-01-02 into 2024-02-01.
    out["timestamp"] = pd.to_datetime(out.timestamp, errors="coerce", format="mixed").dt.strftime("%Y-%m-%d")
    out["expiry"] = pd.to_datetime(out.expiry, errors="coerce", format="mixed").dt.strftime("%Y-%m-%d")
    out["option_type"] = out.option_type.astype(str).str.upper().replace({"CALL": "CE", "PUT": "PE"})
    for name in ("strike", "open", "high", "low", "close", "volume", "open_interest", "spot", "underlying_price", "settlement_price", "bid", "ask", "india_vix"):
        out[name] = pd.to_numeric(out[name], errors="coerce")
    option_mask = out.option_type.isin(["CE", "PE"])
    counts["non_option_rows_dropped"] += int((~option_mask).sum())
    symbol_mask = out.underlying.eq(underlying.upper())
    counts["other_underlying_rows_dropped"] += int((option_mask & ~symbol_mask).sum())
    out = out[option_mask & symbol_mask].copy()
    spot = spot_lookup if spot_lookup is not None else _spot_lookup(underlying)
    missing_spot = out.spot.isna() | (out.spot <= 0)
    out.loc[missing_spot, "spot"] = out.loc[missing_spot, "timestamp"].map(spot)
    missing_spot = out.spot.isna() | (out.spot <= 0)
    counts["missing_spot_rows_dropped"] += int(missing_spot.sum())
    out = out[~missing_spot].copy()
    invalid_dates = out.timestamp.isna() | out.expiry.isna()
    counts["invalid_timestamp_or_expiry_rows_dropped"] += int(invalid_dates.sum())
    out = out[~invalid_dates].copy()
    out["india_vix"] = out.india_vix.fillna(float(default_vix))
    out["_eod_slippage_assumption"] = out.bid.isna() | out.ask.isna()
    return out, counts


def rebuild_from_archives(archive_root: Path | str | None = None, *,
                          underlyings: list[str] | None = None,
                          timeframe: str = "1d",
                          report_path: Path | str | None = None) -> dict[str, Any]:
    """Reparse local bhavcopy ZIPs and replace daily normalized chunks without network access."""
    config = load_config()
    root = Path(archive_root) if archive_root is not None else (
        CONFIG_PATH.parent / config.get("archive_root", "../data/options/archive")).resolve()
    symbols = [str(s).upper() for s in (underlyings or config.get("pooled_underlyings", []))
               if str(s).upper() != "SENSEX"]
    if not symbols:
        raise ValueError("No non-SENSEX pooled underlyings are configured for archive rebuild.")
    archive_paths = sorted(path for path in root.rglob("*.zip") if path.is_file())
    if not archive_paths:
        raise RuntimeError(f"No existing archive ZIPs found under {root}")
    chunks: dict[tuple[str, str], list[pd.DataFrame]] = defaultdict(list)
    per_underlying: dict[str, Counter[str]] = {symbol: Counter() for symbol in symbols}
    per_day: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    processed_archives: list[str] = []
    source_field_availability: Counter[str] = Counter()
    spot_fallback = {symbol: _spot_lookup(symbol) for symbol in symbols}

    for archive_path in archive_paths:
        try:
            source = _read_csv_from_zip(archive_path.read_bytes())
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Skipping unreadable local archive %s: %s", archive_path, exc)
            continue
        symbol_series = _find_column(source, ("TckrSymb", "SYMBOL", "Underlying", "Symbol"))
        option_series = _find_column(source, ("OptnTp", "OPTION_TYP", "OptionType", "CallPut"))
        settle_series = _find_column(source, ("SttlmPric", "SETTLE_PR", "SettlementPrice", "SettlePrice"))
        underlying_series = _find_column(source, ("UndrlygPric", "UndlyngPric", "UnderlyingValue", "SpotPrice"))
        if symbol_series is None or option_series is None:
            continue
        symbols_in_file = set(symbol_series.fillna("").astype(str).str.strip().str.upper())
        wanted = [symbol for symbol in symbols if symbol in symbols_in_file]
        if not wanted:
            continue
        processed_archives.append(str(archive_path))
        source_field_availability["archives_with_settlement_column"] += int(settle_series is not None)
        source_field_availability["archives_with_underlying_price_column"] += int(underlying_series is not None)
        option_types = option_series.fillna("").astype(str).str.strip().str.upper()
        for symbol in wanted:
            mask = symbol_series.fillna("").astype(str).str.strip().str.upper().eq(symbol) & option_types.isin(["CE", "PE"])
            selected_source = source.loc[mask]
            settle = pd.to_numeric(settle_series.loc[mask], errors="coerce") if settle_series is not None else pd.Series(np.nan, index=selected_source.index)
            source_counts = per_underlying[symbol]
            source_counts["source_option_rows"] += len(selected_source)
            source_counts["source_rows_missing_settle"] += int(settle.isna().sum())
            source_counts["source_rows_nonpositive_settle"] += int((settle.notna() & settle.le(0)).sum())
            if underlying_series is not None:
                source_spot = pd.to_numeric(underlying_series.loc[mask], errors="coerce")
                source_counts["source_rows_with_underlying_price"] += int((source_spot.notna() & source_spot.gt(0)).sum())
            else:
                source_counts["archives_missing_underlying_price_column"] += 1
            standard, _ = standardize_bhavcopy(selected_source, symbol,
                float(config.get("default_india_vix", 15.0)), spot_lookup=spot_fallback[symbol])
            if standard.empty:
                continue
            normalized, _, _ = _normalize_chunk(standard, symbol, include_stats=True)
            for day, rows in normalized.groupby(normalized.timestamp.dt.strftime("%Y-%m-%d"), sort=True):
                key = (symbol, str(day))
                chunks[key].append(rows)
                missing = rows.settlement_price.isna()
                per_day[key]["rows"] += len(rows)
                per_day[key]["rows_missing_settle"] += int(missing.sum())
                per_day[key]["rows_nonpositive_settle"] += int((rows.settlement_price.notna() & rows.settlement_price.le(0)).sum())
                per_day[key]["rows_with_underlying_price"] += int((rows.underlying_price.notna() & rows.underlying_price.gt(0)).sum())

    if not processed_archives:
        raise RuntimeError(f"No local archive rows matched configured underlyings {symbols}")
    written = 0
    for symbol in symbols:
        destination = RAW_ROOT / symbol / timeframe
        destination.mkdir(parents=True, exist_ok=True)
        for old_chunk in destination.glob("*.parquet"):
            old_chunk.unlink()
    for (symbol, day), pieces in sorted(chunks.items()):
        frame = pd.concat(pieces, ignore_index=True)
        frame = frame.drop_duplicates(["timestamp", "underlying", "expiry", "strike", "option_type"], keep="last")
        destination = RAW_ROOT / symbol / timeframe / f"{day}.parquet"
        temporary = destination.with_name(destination.stem + ".tmp.parquet")
        frame.to_parquet(temporary, index=False)
        temporary.replace(destination)
        written += 1
    report = {"source": "existing ZIPs only; no requests made", "archive_root": str(root),
        "processed_archives": processed_archives, "underlyings": symbols, "timeframe": timeframe,
        "source_field_availability": dict(source_field_availability),
        "per_underlying": {symbol: {**dict(counts), "daily_chunks_written": sum(1 for sym, _ in chunks if sym == symbol),
            "normalized_rows": int(sum(stats["rows"] for (sym, _), stats in per_day.items() if sym == symbol)),
            "rows_missing_settle": int(sum(stats["rows_missing_settle"] for (sym, _), stats in per_day.items() if sym == symbol))}
            for symbol, counts in per_underlying.items()},
        "per_day": {f"{symbol}/{day}": dict(counts) for (symbol, day), counts in sorted(per_day.items())},
        "daily_chunks_written_total": written}
    output_path = Path(report_path) if report_path is not None else root.parent / "archive_rebuild_report.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report


def _holidays(config: dict[str, Any], client: httpx.Client,
              exchange: str, start: date, end: date) -> set[date]:
    result = set()
    for value in config.get("holidays", []):
        try:
            result.add(_date_value(str(value)))
        except ValueError:
            LOG.warning("Ignoring invalid configured holiday %r", value)
    # NSE's public calendar provides historical FO trading holidays; NSE and BSE
    # share the main India market holiday calendar. Configured dates remain a fallback.
    url = "https://www.nseindia.com/api/holiday-master?type=trading"
    try:
        response = client.get(url, timeout=25)
        response.raise_for_status()
        payload = response.json()
        year_field = payload.get("FO", payload) if isinstance(payload, dict) else payload
        candidates: list[Any] = []
        if isinstance(year_field, dict):
            for value in year_field.values():
                candidates.extend(value if isinstance(value, list) else [value])
        elif isinstance(year_field, list):
            candidates = year_field
        for item in candidates:
            if not isinstance(item, dict):
                continue
            value = next((item.get(key) for key in ("tradingDate", "date", "holidayDate") if item.get(key)), None)
            if value:
                parsed = pd.to_datetime(value, errors="coerce", dayfirst=True)
                if pd.notna(parsed) and start <= parsed.date() <= end:
                    result.add(parsed.date())
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Could not load NSE holiday calendar for %s range: %s", exchange, exc)
    return result


def download_range(exchange: str, underlying: str, start: date, end: date,
                   timeframe: str = "1d") -> dict[str, Any]:
    config = load_config()
    archive_root = (CONFIG_PATH.parent / config.get("archive_root", "../data/options/archive")).resolve()
    holiday_dates: set[date] = set()
    years: dict[str, Counter[str]] = defaultdict(Counter)
    year_expiries: dict[str, set[str]] = defaultdict(set)
    dropped: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    all_expiries: set[str] = set()
    raw_root = RAW_ROOT / underlying.upper() / timeframe
    raw_root.mkdir(parents=True, exist_ok=True)
    headers = {**HEADERS, "Referer": "https://www.nseindia.com/" if exchange == "NSE" else "https://www.bseindia.com/"}
    with httpx.Client(headers=headers, follow_redirects=True) as client:
        # Warm the cookie jar before requesting exchange archives.
        homepage = "https://www.nseindia.com/" if exchange == "NSE" else "https://www.bseindia.com/"
        try:
            client.get(homepage, timeout=30)
        except httpx.HTTPError as exc:
            LOG.warning("Exchange homepage cookie warm-up failed: %s", exc)
        holiday_dates = _holidays(config, client, exchange, start, end)
        day = start
        while day <= end:
            if day.weekday() >= 5 or day in holiday_dates:
                LOG.info("Skipping holiday/weekend %s", day)
                day += timedelta(days=1)
                continue
            zip_path = archive_root / exchange / f"{day.isoformat()}.zip"
            chunk_path = raw_root / f"{day.isoformat()}.parquet"
            chunk_exists = chunk_path.exists()
            if chunk_exists and not zip_path.exists():
                LOG.info("Skipping existing parsed chunk without a raw archive %s", chunk_path)
                day += timedelta(days=1)
                continue
            # Re-read the existing raw ZIP for complete rerun totals, without
            # making a request or rewriting an already cached parquet chunk.
            downloaded = not zip_path.exists()
            payload = _fetch_zip(client, exchange, day, config) if downloaded else zip_path.read_bytes()
            if payload is None:
                day += timedelta(days=1)
                continue
            if not zip_path.exists():
                zip_path.parent.mkdir(parents=True, exist_ok=True)
                if not zipfile.is_zipfile(io.BytesIO(payload)):
                    wrapped = io.BytesIO()
                    with zipfile.ZipFile(wrapped, "w", zipfile.ZIP_DEFLATED) as archive:
                        archive.writestr(f"BhavCopy_BSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv", payload)
                    payload = wrapped.getvalue()
                zip_path.write_bytes(payload)
            try:
                raw = _read_csv_from_zip(payload)
                standard, parse_counts = standardize_bhavcopy(raw, underlying, config.get("default_india_vix", 15.0))
                normalized, bad, norm_counts = _normalize_chunk(standard, underlying, include_stats=True)
            except Exception as exc:  # noqa: BLE001
                LOG.error("Could not parse %s %s archive: %s", exchange, day, exc)
                day += timedelta(days=1)
                continue
            totals["source_rows"] += len(raw)
            years[str(day.year)]["source_rows"] += len(raw)
            for key, count in parse_counts.items():
                if key != "input_rows":
                    dropped[key] += count
                    years[str(day.year)][key] += count
            if not chunk_exists:
                normalized.to_parquet(chunk_path, index=False)
            totals["parsed_rows"] += len(normalized)
            totals["CE"] += int((normalized.option_type == "CE").sum())
            totals["PE"] += int((normalized.option_type == "PE").sum())
            totals["eod_slippage_assumption_rows"] += int(norm_counts["slippage_assumption_rows"])
            all_expiries.update(normalized.expiry.astype(str).unique())
            totals["invalid_rows_dropped"] += bad
            dropped["invalid_rows_dropped"] += bad
            years[str(day.year)]["invalid_rows_dropped"] += bad
            for key in ("expiry_filter_dropped", "unselected_expiry_rows_dropped", "strike_window_dropped", "slippage_assumption_rows"):
                years[str(day.year)][key] += norm_counts[key]
                if key == "slippage_assumption_rows":
                    continue
                dropped[key] += norm_counts[key]
            years[str(day.year)]["trading_days"] += 1
            years[str(day.year)]["parsed_rows"] += len(normalized)
            years[str(day.year)]["rows"] += len(normalized)
            years[str(day.year)]["raw_rows"] += len(raw)
            years[str(day.year)]["CE"] += int((normalized.option_type == "CE").sum())
            years[str(day.year)]["PE"] += int((normalized.option_type == "PE").sum())
            year_expiries[str(day.year)].update(normalized.expiry.astype(str).unique())
            LOG.info("%s %s: %d rows cached (%d invalid dropped)", exchange, day, len(normalized), bad)
            if downloaded:
                time.sleep(float(config.get("request_delay_seconds", 1.5)))
            day += timedelta(days=1)
    year_summary = {k: {**dict(v), "expiry_count": len(year_expiries[k])} for k, v in years.items()}
    totals["expiry_count"] = len(all_expiries)
    return {"exchange": exchange, "underlying": underlying.upper(), "start": start.isoformat(),
            "end": end.isoformat(), "columns": [*OPTION_RAW_COLUMNS, "_eod_slippage_assumption"],
            "totals": dict(totals), "years": year_summary,
            "rows_dropped_by_filter": dict(dropped)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, help="Inclusive date YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="Inclusive date YYYY-MM-DD")
    parser.add_argument("--exchange", choices=["NSE", "BSE"], default="NSE")
    parser.add_argument("--underlying", help="Defaults to configured NIFTY for NSE, SENSEX for BSE")
    args = parser.parse_args()
    start, end = _date_value(args.start), _date_value(args.end)
    if end < start:
        parser.error("--end must be on or after --start")
    underlying = args.underlying or ("NIFTY" if args.exchange == "NSE" else "SENSEX")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(yaml.safe_dump(download_range(args.exchange, underlying, start, end), sort_keys=True))


if __name__ == "__main__":
    main()

