"""
Upstox API client — READ-ONLY market data access.

EXTENDED with: rate limiting, improved retry logic, instrument discovery,
and enhanced error handling while maintaining backward compatibility.

Uses the Upstox Analytics/Data token directly as a Bearer token.
Tries V3 endpoints first for historical candles, falls back to V2.
WebSocket streaming is attempted on V3 but the Analytics token typically
returns HTTP 410 for streaming; the REST polling broadcaster is the primary
real-time path for this token type.

IMPORTANT: This module only reads market data.
It does NOT and MUST NOT place, modify, or cancel orders.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Set
from zoneinfo import ZoneInfo

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import get_settings

logger = logging.getLogger(__name__)

UPSTOX_BASE_V2 = "https://api.upstox.com/v2"
UPSTOX_BASE_V3 = "https://api.upstox.com/v3"
# Keep every broker request read-only and limited to the app's market-data needs.
UPSTOX_ENDPOINT_ALLOWLIST = ("/market-quote/ltp", "/market-quote/quotes", "/market-quote/ohlc",
                             "/historical-candle/", "/option/chain", "/option/contract")
IST = ZoneInfo("Asia/Kolkata")

# Rate limiting configuration
DEFAULT_RATE_LIMIT_RPS = 5  # requests per second - conservative default
RATE_LIMIT_WINDOW = 1.0     # 1 second window

# ─── Timeframe maps ───────────────────────────────────────────────────────────
# App timeframe → Upstox interval string (V2/V3 share the same names)
TF_MAP: Dict[str, str] = {
    "1m":  "1minute",
    "3m":  "3minute",
    "5m":  "5minute",
    "10m": "10minute",
    "15m": "15minute",
    "30m": "30minute",
    "1h":  "60minute",
    "4h":  "240minute",
    "1d":  "day",
    "1w":  "week",
    "1M":  "month",
}

# V3 uses separate unit and interval path components. Keep TF_MAP for the
# compatible V2 fallback, but always try the documented V3 form first.
V3_TF_MAP: Dict[str, tuple[str, str]] = {
    "1m": ("minutes", "1"), "3m": ("minutes", "3"),
    "5m": ("minutes", "5"), "10m": ("minutes", "10"),
    "15m": ("minutes", "15"), "30m": ("minutes", "30"),
    "1h": ("hours", "1"), "4h": ("hours", "4"),
    "1d": ("days", "1"), "1w": ("weeks", "1"), "1M": ("months", "1"),
}

# Intraday timeframes (use intraday endpoint; no date range params)
INTRADAY_TFS = {"1minute", "3minute", "5minute", "10minute", "15minute", "30minute", "60minute", "240minute"}

# Maximum days of history the intraday endpoint returns (Upstox limit)
INTRADAY_MAX_DAYS = {
    "1minute": 30, "3minute": 30, "5minute": 30, "10minute": 30, "15minute": 30,
    "30minute": 90, "60minute": 90, "240minute": 90,
}


class RateLimiter:
    """Token bucket rate limiter for API requests."""

    def __init__(self, max_requests: int = DEFAULT_RATE_LIMIT_RPS, time_window: float = RATE_LIMIT_WINDOW):
        self.max_requests = max_requests
        self.time_window = time_window
        self.requests = []
        self._lock = asyncio.Lock()

    async def acquire(self):
        """Wait if necessary to stay within rate limit."""
        async with self._lock:
            now = time.time()
            # Remove requests outside the time window
            self.requests = [req_time for req_time in self.requests if now - req_time < self.time_window]

            if len(self.requests) >= self.max_requests:
                # Need to wait
                oldest_request = min(self.requests)
                wait_time = self.time_window - (now - oldest_request)
                if wait_time > 0:
                    logger.debug(f"Rate limit reached, waiting {wait_time:.2f}s")
                    await asyncio.sleep(wait_time)
                    # Clean up after waiting
                    now = time.time()
                    self.requests = [req_time for req_time in self.requests if now - req_time < self.time_window]

            self.requests.append(now)


def _retryable_upstox_error(error: Exception) -> bool:
    return isinstance(error, httpx.RequestError) or (
        isinstance(error, httpx.HTTPStatusError) and error.response.status_code >= 500
    )


class UpstoxReadOnlyClient:
    """
    Async Upstox REST client — READ-ONLY.
    Enhanced with rate limiting, improved retry logic, and instrument discovery.
    Tries V3 first for historical candles (lower latency), falls back to V2.
    """

    def __init__(self, rate_limit_rps: int = DEFAULT_RATE_LIMIT_RPS) -> None:
        self._settings = get_settings()
        self._rate_limiter = RateLimiter(max_requests=rate_limit_rps)
        self._clients: Dict[str, httpx.AsyncClient] = {}

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._settings.upstox_access_token}",
            "Accept": "application/json",
        }

    async def _get_client(self, base: str) -> httpx.AsyncClient:
        if base not in self._clients or self._clients[base].is_closed:
            self._clients[base] = httpx.AsyncClient(
                base_url=base,
                headers=self._headers(),
                timeout=httpx.Timeout(30.0),
                follow_redirects=True,
            )
        return self._clients[base]

    async def close(self) -> None:
        for c in self._clients.values():
            if not c.is_closed:
                await c.aclose()
        self._clients.clear()

    async def _wait_for_rate_limit(self):
        """Wait for rate limiter if needed."""
        await self._rate_limiter.acquire()

    @retry(
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=1),
        retry=retry_if_exception(_retryable_upstox_error),
        reraise=True,
    )
    async def _get(
        self,
        path: str,
        params: Optional[Dict] = None,
        base: str = UPSTOX_BASE_V2,
    ) -> Dict[str, Any]:
        if not path.startswith(UPSTOX_ENDPOINT_ALLOWLIST):
            raise ValueError(f"Upstox endpoint is not allowlisted: {path}")
        if not self._settings.is_upstox_configured:
            raise ValueError("Upstox access token not configured.")

        # Wait for rate limit before making request
        await self._wait_for_rate_limit()

        client = await self._get_client(base)
        try:
            resp = await client.get(path, params=params)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as e:
            logger.warning(f"HTTP error {e.response.status_code} for {path}: {e.response.text}")
            raise
        except Exception as e:
            logger.warning(f"Request failed for {path}: {e}")
            raise

    # ------------------------------------------------------------------
    # Market quotes (enhanced with better error handling)
    # ------------------------------------------------------------------

    async def get_ltp(self, instrument_key: str) -> Optional[Dict[str, Any]]:
        for base in (UPSTOX_BASE_V3, UPSTOX_BASE_V2):  # Try V3 first
            try:
                data = await self._get(
                    "/market-quote/ltp",
                    params={"instrument_key": instrument_key},
                    base=base,
                )
                result = data.get("data", {})
                if result:
                    return result
            except Exception as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                    raise
                logger.debug("LTP failed on %s for %s: %s", base, instrument_key, e)
        logger.warning("LTP fetch failed for %s", instrument_key)
        return None

    async def get_quote(self, instrument_key: str) -> Optional[Dict[str, Any]]:
        for base in (UPSTOX_BASE_V3, UPSTOX_BASE_V2):
            try:
                data = await self._get(
                    "/market-quote/quotes",
                    params={"instrument_key": instrument_key},
                    base=base,
                )
                result = data.get("data", {})
                if result:
                    return result
            except Exception as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                    raise
                logger.debug("Quote failed on %s: %s", base, e)
        return None

    async def get_quotes(self, instrument_keys: List[str]) -> Dict[str, Dict[str, Any]]:
        """Fetch a timestamped full quote snapshot for up to 500 instruments."""
        keys = list(dict.fromkeys(k for k in instrument_keys if k))
        if not keys:
            return {}
        if len(keys) > 500:
            raise ValueError("Upstox full quote requests support at most 500 instruments")
        for base in (UPSTOX_BASE_V3, UPSTOX_BASE_V2):
            try:
                payload = await self._get(
                    "/market-quote/quotes",
                    params={"instrument_key": ",".join(keys)},
                    base=base,
                )
                rows = payload.get("data", {})
                if isinstance(rows, dict):
                    return rows
            except Exception as exc:
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                    raise
                logger.debug("Full quote batch failed on %s: %s", base, exc)
        return {}

    async def get_ohlc(self, instrument_key: str) -> Optional[Dict[str, Any]]:
        for base in (UPSTOX_BASE_V3, UPSTOX_BASE_V2):
            try:
                data = await self._get(
                    "/market-quote/ohlc",
                    params={"instrument_key": instrument_key},
                    base=base,
                )
                result = data.get("data", {})
                if result:
                    return result
            except Exception as e:
                logger.debug("OHLC failed on %s: %s", base, e)
        return None

    # ------------------------------------------------------------------
    # Historical candles - Enhanced with chunking for large date ranges
    # ------------------------------------------------------------------

    async def get_historical_candles(
        self,
        instrument_key: str,
        timeframe: str,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
        max_retries: int = 0,
    ) -> List[Dict[str, Any]]:
        """
        Fetch OHLCV candles with automatic chunking for large date ranges.
        Tries V3 first, then V2 fallback.

        Args:
            instrument_key: Upstox instrument key
            timeframe: Candle timeframe (1m, 5m, 15m, etc.)
            from_date: Start date (inclusive)
            to_date: End date (inclusive)
            max_retries: Max retries per chunk

        Returns:
            List of candles sorted oldest-first with keys:
            timestamp, open, high, low, close, volume
        """
        tf = TF_MAP.get(timeframe, "day")
        today = date.today()
        to_dt = to_date or today
        from_dt = from_date or (today - timedelta(days=365))

        if from_dt > to_dt:
            from_dt, to_dt = to_dt, from_dt

        # For intraday, we need to chunk by the maximum days the API allows
        if tf in INTRADAY_TFS:
            max_days_per_request = INTRADAY_MAX_DAYS[tf]
            return await self._fetch_intraday_chunks(
                instrument_key, timeframe, tf, from_dt, to_dt, max_days_per_request, max_retries
            )
        else:
            # For daily/timeframes, fetch in one go (API supports larger ranges)
            return await self._fetch_historical_chunk(
                instrument_key, timeframe, tf, from_dt, to_dt, max_retries
            )

    async def _fetch_intraday_chunks(
        self,
        instrument_key: str,
        timeframe: str,
        tf: str,
        from_date: date,
        to_date: date,
        max_days_per_request: int,
        max_retries: int
    ) -> List[Dict[str, Any]]:
        """Fetch intraday candles in chunks due to API limits."""
        all_candles = []
        current_date = from_date

        while current_date <= to_date:
            chunk_end = min(current_date + timedelta(days=max_days_per_request - 1), to_date)

            try:
                chunk_candles = await self._fetch_historical_chunk(
                    instrument_key, timeframe, tf, current_date, chunk_end, max_retries
                )
                all_candles.extend(chunk_candles)

                # Add small delay between chunks to be respectful to API
                if chunk_end < to_date:
                    await asyncio.sleep(0.1)

            except Exception as e:
                if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                    raise
                logger.error(f"Failed to fetch chunk {current_date} to {chunk_end} for {instrument_key}: {e}")
                # Continue with what we have rather than failing completely
                break

            current_date = chunk_end + timedelta(days=1)

        # Deduplicate candles by timestamp (in case of overlap)
        seen_timestamps = set()
        deduped_candles = []
        for candle in sorted(all_candles, key=lambda x: x["timestamp"]):
            if candle["timestamp"] not in seen_timestamps:
                seen_timestamps.add(candle["timestamp"])
                deduped_candles.append(candle)

        logger.info(f"Fetched {len(deduped_candles)} {timeframe} candles for {instrument_key} "
                   f"from {from_date} to {to_date}")
        return deduped_candles

    async def _fetch_historical_chunk(
        self,
        instrument_key: str,
        timeframe: str,
        tf: str,
        from_date: date,
        to_date: date,
        max_retries: int
    ) -> List[Dict[str, Any]]:
        """Fetch a single chunk of historical candles."""
        import urllib.parse
        enc_key = urllib.parse.quote(instrument_key, safe="")

        # Use date-ranged history for every interval. The intraday endpoint
        # returns only today's candles, so it cannot serve older chunks.
        unit, interval = V3_TF_MAP.get(timeframe, ("days", "1"))
        paths = [
            (UPSTOX_BASE_V3, f"/historical-candle/{enc_key}/{unit}/{interval}/{to_date.isoformat()}/{from_date.isoformat()}"),
            (UPSTOX_BASE_V2, f"/historical-candle/{instrument_key}/{tf}/{to_date.isoformat()}/{from_date.isoformat()}"),
        ]

        last_exception = None
        for base, path in paths:
            for attempt in range(max_retries + 1):
                try:
                    data = await self._get(path, base=base)
                    raw = data.get("data", {}).get("candles", [])
                    if raw:
                        parsed = self._parse_candles(raw)
                        if parsed:
                            logger.debug(f"Fetched {len(parsed)} {timeframe} candles for {instrument_key} from {base}")
                            return parsed
                    else:
                        logger.debug(f"No candle data returned from {base} for {instrument_key}")
                        return []  # Empty but valid response
                except Exception as e:
                    if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                        raise
                    last_exception = e
                    logger.debug(f"Attempt {attempt + 1} failed for {base} {path}: {e}")
                    if attempt < max_retries:
                        await asyncio.sleep(2 ** attempt)  # Exponential backoff
                    continue

        # If we get here, all attempts failed
        logger.warning(f"Failed to fetch historical candles for {instrument_key} ({timeframe}) after {max_retries + 1} attempts")
        if last_exception:
            raise last_exception
        return []

    def _parse_candles(self, raw: List[Any]) -> List[Dict[str, Any]]:
        """Convert Upstox [ts, o, h, l, c, v, oi?] arrays to dicts."""
        parsed = []
        for c in raw:
            if len(c) < 6:
                continue
            try:
                parsed.append({
                    "timestamp": c[0],
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": int(c[5]),
                })
            except (ValueError, IndexError, TypeError):
                continue
        parsed.sort(key=lambda x: x["timestamp"])
        return parsed

    # ------------------------------------------------------------------
    # Options
    # ------------------------------------------------------------------

    async def get_option_contracts(
        self,
        instrument_key: str,
        expiry_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        params: Dict = {"instrument_key": instrument_key}
        if expiry_date:
            params["expiry_date"] = expiry_date
        try:
            return (await self._get("/option/chain", params=params, base=UPSTOX_BASE_V2)).get("data", [])
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                raise
            logger.debug("Option chain failed: %s", e)
            return []
        except Exception as e:
            logger.debug("Option chain failed: %s", e)
            return []

    async def get_option_expiry_dates(self, instrument_key: str) -> List[str]:
        try:
            data = await self._get(
                "/option/contract",
                params={"instrument_key": instrument_key},
                base=UPSTOX_BASE_V2,
            )
            expiries = {
                item if isinstance(item, str) else item.get("expiry")
                for item in data.get("data", [])
                if isinstance(item, (dict, str))
            }
            return sorted(expiry for expiry in expiries if expiry)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                raise
            logger.debug("Expiry dates failed: %s", e)
            return []
        except Exception as e:
            logger.debug("Expiry dates failed: %s", e)
            return []

    # ------------------------------------------------------------------
    # Instrument Discovery & Search
    # ------------------------------------------------------------------

    async def search_instruments(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """
        Search for instruments by name or symbol.
        Delegates to the existing instrument registry for now.
        """
        from app.market_data.instruments import registry
        try:
            results = registry.search(query, limit=limit)
            return [
                {
                    "symbol": r["symbol"],
                    "name": r["name"],
                    "exchange": r.get("exchange", "NSE"),
                    "instrument_type": r.get("type", "STOCK"),
                    "instrument_key": r.get("instrument_key"),
                }
                for r in results
            ]
        except Exception as e:
            logger.error(f"Instrument search failed: {e}")
            return []

    def get_instrument_key(self, symbol: str) -> Optional[str]:
        """Get instrument key for a symbol using existing registry."""
        from app.market_data.instruments import registry
        try:
            return registry.get_instrument_key(symbol.upper())
        except Exception as e:
            logger.debug(f"Failed to get instrument key for {symbol}: {e}")
            return None

    def is_option_eligible(self, symbol: str) -> bool:
        """Check if symbol is eligible for options trading."""
        from app.market_data.instruments import registry
        try:
            return registry.is_option_eligible(symbol.upper())
        except Exception as e:
            logger.debug(f"Failed to check option eligibility for {symbol}: {e}")
            return False

    # ------------------------------------------------------------------
    # Market hours & Utilities
    # ------------------------------------------------------------------

    def get_market_status(self) -> str:
        """Get current market status."""
        now = datetime.now(IST)
        from app.market_data.freshness import market_calendar, market_open_at
        cfg = market_calendar()
        if market_open_at(now):
            return "OPEN"
        from datetime import time
        if now.weekday() < 5 and now.date().isoformat() not in {str(d) for d in cfg.get("holidays", [])} and time.fromisoformat(cfg.get("pre_open", "09:00")) <= now.time() < time.fromisoformat(cfg.get("open", "09:15")):
            return "PRE_MARKET"
        return "CLOSED"

    def token_expiry_seconds(self) -> Optional[int]:
        """Return JWT exp countdown for display only; opaque tokens report unknown."""
        try:
            payload = self._settings.upstox_access_token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            return max(0, int(claims["exp"] - time.time()))
        except (IndexError, KeyError, TypeError, ValueError, binascii.Error, json.JSONDecodeError):
            return None

    def is_market_open(self) -> bool:
        """Check if market is currently open."""
        return self.get_market_status() in ("OPEN", "PRE_MARKET")

    # ------------------------------------------------------------------
    # Health & Diagnostics
    # ------------------------------------------------------------------

    async def health_check(self) -> Dict[str, Any]:
        """Perform a health check of the Upstox API connection."""
        if not self._settings.is_upstox_configured:
            return {
                "status": "unconfigured",
                "message": "Upstox access token not configured",
                "timestamp": datetime.now(IST).isoformat()
            }

        try:
            # Try a simple LTP call to a known instrument (NIFTY)
            from app.market_data.instruments import registry
            nifty_key = registry.get_instrument_key("NIFTY")
            if not nifty_key:
                return {
                    "status": "error",
                    "message": "Could not resolve NIFTY instrument key",
                    "timestamp": datetime.now(IST).isoformat()
                }

            start_time = time.time()
            ltp_data = await self.get_ltp(nifty_key)
            response_time = (time.time() - start_time) * 1000  # ms

            if ltp_data:
                return {
                    "status": "healthy",
                    "message": "API connection successful",
                    "response_time_ms": round(response_time, 2),
                    "timestamp": datetime.now(IST).isoformat()
                }
            else:
                return {
                    "status": "unhealthy",
                    "message": "API returned no data",
                    "timestamp": datetime.now(IST).isoformat()
                }
        except Exception as e:
            logger.error(f"Upstox health check failed: {e}")
            return {
                "status": "error",
                "message": f"Health check failed: {str(e)}",
                "timestamp": datetime.now(IST).isoformat()
            }


# Singleton - maintaining backward compatibility
UpstoxClient = UpstoxReadOnlyClient  # Backward-compatible name for existing callers.
_client: Optional[UpstoxReadOnlyClient] = None


def get_upstox_client() -> UpstoxReadOnlyClient:
    """Get or create the Upstox client singleton."""
    global _client
    if _client is None:
        _client = UpstoxReadOnlyClient()  # Use default rate limit
    return _client
