"""
Options API routes — READ-ONLY analysis.
No order endpoints exist here.
"""
import logging
import asyncio
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query

from app.config import get_settings
from app.market_data.instruments import registry
from app.market_data.upstox import get_upstox_client
from app.options.analyzer import options_analyzer
from app.data_collection.collector import get_collector

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/options", tags=["options"])

_scan_cache: dict[str, tuple[float, dict]] = {}


def _scan_history_path() -> Path:
    path = Path(__file__).resolve().parents[3] / "data" / "options_scan" / "history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@router.get("/scan")
async def scan_options(
    underlyings: str = Query("NIFTY,BANKNIFTY,SENSEX", description="Comma-separated configured option underlyings"),
    top_n: int = Query(10, ge=1, le=30),
    max_spread_pct: float = Query(5.0, gt=0, le=25),
):
    """Scan the nearest valid expiry for configured underlyings using live chains.

    The ranking is a documented rule-based proxy, not a calibrated ML probability
    or a return estimate. Calls are bounded and cached to respect API limits.
    """
    import time
    from app.market_data.instruments import OPTION_ELIGIBLE

    symbols = list(dict.fromkeys(s.strip().upper() for s in underlyings.split(",") if s.strip()))
    invalid = [sym for sym in symbols if sym not in OPTION_ELIGIBLE]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Unsupported option underlying: {', '.join(invalid)}")
    market_status = get_upstox_client().get_market_status()
    if market_status != "OPEN":
        return {"status": "market_closed", "market_status": market_status,
                "scanned_underlyings": 0, "candidate_count": 0, "candidates": [],
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "message": "Live options scanning is inactive outside regular market hours."}
    key = f"{','.join(symbols)}:{top_n}:{max_spread_pct}"
    now = time.monotonic()
    cached = _scan_cache.get(key)
    if cached and now - cached[0] < 30:
        return cached[1]

    semaphore = asyncio.Semaphore(2)

    async def scan_one(sym: str):
        async with semaphore:
            ikey = registry.get_instrument_key(sym)
            expiries = await _fetch_real_expiries(ikey) if ikey else []
            today = date.today().isoformat()
            expiry = next((e for e in expiries if e >= today), None)
            if not expiry:
                return {"underlying": sym, "status": "no_live_expiry", "candidates": []}
            result = await options_analyzer.find_best_options(sym, expiry, top_n)
            candidates = []
            for side in ("best_calls", "best_puts"):
                candidates.extend(item for item in result.get(side, [])
                                  if item.get("spread_pct") is not None
                                  and item["spread_pct"] <= max_spread_pct)
            return {"underlying": sym, "expiry": expiry, "status": "scanned",
                    "chain_fetched_at": result.get("chain_fetched_at"), "candidates": candidates}

    rows = await asyncio.gather(*(scan_one(s) for s in symbols), return_exceptions=True)
    candidates = []
    failures = []
    for sym, row in zip(symbols, rows):
        if isinstance(row, Exception):
            failures.append({"underlying": sym, "error": str(row)})
            continue
        if row["status"] == "scanned":
            for item in row["candidates"]:
                candidates.append({**item, "underlying": sym,
                                   "score_basis": "rule_based_proxy", "model_available": False,
                                   "expected_net_edge": None,
                                   "chain_fetched_at": row.get("chain_fetched_at")})
    candidates.sort(key=lambda item: item.get("opportunity_score", 0), reverse=True)
    result = {
        "status": "scanned" if candidates else "no_trade",
        "scanned_underlyings": len(symbols), "candidate_count": len(candidates),
        "market_status": market_status,
        "candidates": candidates[:top_n], "failures": failures,
        "score_basis": "rule_based_proxy", "model_available": False, "expected_net_edge": None,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "message": "Scores are rule-based ranking proxies, not model probabilities or expected returns.",
    }
    _scan_cache[key] = (now, result)
    try:
        with _scan_history_path().open("a", encoding="utf-8") as history:
            history.write(json.dumps(result, separators=(",", ":"), default=str) + "\n")
    except OSError:
        logger.exception("Could not persist options scanner snapshot")
    return result


@router.get("/scan/history")
async def scan_history(limit: int = Query(20, ge=1, le=200)):
    path = _scan_history_path()
    if not path.exists():
        return {"scans": []}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        return {"scans": [json.loads(line) for line in reversed(lines)]}
    except (OSError, ValueError):
        raise HTTPException(status_code=500, detail="Options scan history is unreadable.")


async def _fetch_real_expiries(instrument_key: str) -> List[str]:
    """
    Fetch real expiry dates from Upstox /option/contract endpoint.
    Returns dates in YYYY-MM-DD sorted ascending.
    """
    try:
        return await get_upstox_client().get_option_expiry_dates(instrument_key)
    except Exception as e:
        logger.warning("Expiry fetch failed: %s", e)
        return []


@router.get("/{symbol}/expiries")
async def get_expiries(symbol: str):
    """
    Return real option expiry dates from Upstox for an underlying.
    Returns only expiries confirmed by Upstox.
    """
    sym = symbol.upper()
    ikey = registry.get_instrument_key(sym)

    live_expiries: List[str] = []
    if ikey:
        live_expiries = await _fetch_real_expiries(ikey)

    if live_expiries:
        return {
            "underlying": sym,
            "expiries": live_expiries,
            "source": "live",
        }

    return {
        "underlying": sym,
        "expiries": [],
        "source": "unavailable",
        "message": "No expiry data was confirmed by Upstox. Check connection and try again.",
    }


@router.get("/{symbol}/chain")
async def get_option_chain(
    symbol: str,
    expiry: str = Query(..., description="Expiry date YYYY-MM-DD"),
):
    """Return the full option chain for an underlying and expiry."""
    result = await options_analyzer.get_option_chain(symbol.upper(), expiry)
    return result


@router.get("/{symbol}/best")
async def best_options(
    symbol: str,
    expiry: str = Query(...),
    top_n: int = Query(3, ge=1, le=10),
):
    """Find and rank the strongest CE and PE setups for an underlying."""
    return await options_analyzer.find_best_options(symbol.upper(), expiry, top_n)


@router.get("/analyze")
async def analyze_option(
    underlying: str = Query(...),
    expiry: str = Query(...),
    strike: float = Query(...),
    option_type: str = Query(..., pattern="^(CE|PE)$"),
):
    """
    Full analysis of a specific option contract.
    Returns signal, confidence, opportunity score, risk levels, and AI-ready context.
    """
    collection = await get_collector().ensure_option_data(
        underlying.upper(), expiry, strike, option_type.upper(), "1d"
    )
    result = await options_analyzer.analyse_option(
        underlying.upper(), expiry, strike, option_type.upper()
    )
    result["collection"] = collection
    return result
