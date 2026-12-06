"""
Static instrument registry for Indian market instruments.
Extended at runtime by Upstox instrument file when available.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Static known instruments (used as fallback and for search)
# ---------------------------------------------------------------------------

STATIC_INDICES = {
    "NIFTY": {"name": "Nifty 50", "instrument_key": "NSE_INDEX|Nifty 50", "exchange": "NSE"},
    "BANKNIFTY": {"name": "Nifty Bank", "instrument_key": "NSE_INDEX|Nifty Bank", "exchange": "NSE"},
    "FINNIFTY": {"name": "Nifty Financial Services", "instrument_key": "NSE_INDEX|Nifty Fin Service", "exchange": "NSE"},
    "MIDCPNIFTY": {"name": "Nifty Midcap Select", "instrument_key": "NSE_INDEX|Nifty Midcap Select", "exchange": "NSE"},
    "SENSEX": {"name": "BSE Sensex", "instrument_key": "BSE_INDEX|SENSEX", "exchange": "BSE"},
}

STATIC_STOCKS = {
    "RELIANCE": {"name": "Reliance Industries Ltd", "instrument_key": "NSE_EQ|INE002A01018", "exchange": "NSE"},
    "TCS": {"name": "Tata Consultancy Services Ltd", "instrument_key": "NSE_EQ|INE467B01029", "exchange": "NSE"},
    "HDFCBANK": {"name": "HDFC Bank Ltd", "instrument_key": "NSE_EQ|INE040A01034", "exchange": "NSE"},
    "ICICIBANK": {"name": "ICICI Bank Ltd", "instrument_key": "NSE_EQ|INE090A01021", "exchange": "NSE"},
    "INFY": {"name": "Infosys Ltd", "instrument_key": "NSE_EQ|INE009A01021", "exchange": "NSE"},
    "SBIN": {"name": "State Bank of India", "instrument_key": "NSE_EQ|INE062A01020", "exchange": "NSE"},
    "ITC": {"name": "ITC Ltd", "instrument_key": "NSE_EQ|INE154A01025", "exchange": "NSE"},
    "ADANIENT": {"name": "Adani Enterprises Ltd", "instrument_key": "NSE_EQ|INE423A01024", "exchange": "NSE"},
    "HINDUNILVR": {"name": "Hindustan Unilever Ltd", "instrument_key": "NSE_EQ|INE030A01027", "exchange": "NSE"},
    "BHARTIARTL": {"name": "Bharti Airtel Ltd", "instrument_key": "NSE_EQ|INE397D01024", "exchange": "NSE"},
    "KOTAKBANK": {"name": "Kotak Mahindra Bank Ltd", "instrument_key": "NSE_EQ|INE237A01028", "exchange": "NSE"},
    "AXISBANK": {"name": "Axis Bank Ltd", "instrument_key": "NSE_EQ|INE238A01034", "exchange": "NSE"},
    "WIPRO": {"name": "Wipro Ltd", "instrument_key": "NSE_EQ|INE075A01022", "exchange": "NSE"},
    "BAJFINANCE": {"name": "Bajaj Finance Ltd", "instrument_key": "NSE_EQ|INE296A01024", "exchange": "NSE"},
    "MARUTI": {"name": "Maruti Suzuki India Ltd", "instrument_key": "NSE_EQ|INE585B01010", "exchange": "NSE"},
    "SUNPHARMA": {"name": "Sun Pharmaceutical Industries Ltd", "instrument_key": "NSE_EQ|INE044A01036", "exchange": "NSE"},
    "LTIM": {"name": "LTIMindtree Ltd", "instrument_key": "NSE_EQ|INE214T01019", "exchange": "NSE"},
    "TITAN": {"name": "Titan Company Ltd", "instrument_key": "NSE_EQ|INE280A01028", "exchange": "NSE"},
    "NESTLEIND": {"name": "Nestle India Ltd", "instrument_key": "NSE_EQ|INE239A01016", "exchange": "NSE"},
    "POWERGRID": {"name": "Power Grid Corporation of India Ltd", "instrument_key": "NSE_EQ|INE752E01010", "exchange": "NSE"},
    "ONGC": {"name": "Oil & Natural Gas Corporation Ltd", "instrument_key": "NSE_EQ|INE213A01029", "exchange": "NSE"},
    "NTPC": {"name": "NTPC Ltd", "instrument_key": "NSE_EQ|INE733E01010", "exchange": "NSE"},
    "HCLTECH": {"name": "HCL Technologies Ltd", "instrument_key": "NSE_EQ|INE860A01027", "exchange": "NSE"},
    "TECHM": {"name": "Tech Mahindra Ltd", "instrument_key": "NSE_EQ|INE669C01036", "exchange": "NSE"},
    "TATAMOTORS": {"name": "Tata Motors Ltd", "instrument_key": "NSE_EQ|INE155A01022", "exchange": "NSE"},
    "TATASTEEL": {"name": "Tata Steel Ltd", "instrument_key": "NSE_EQ|INE081A01020", "exchange": "NSE"},
    "JSWSTEEL": {"name": "JSW Steel Ltd", "instrument_key": "NSE_EQ|INE019A01038", "exchange": "NSE"},
    "ASIANPAINT": {"name": "Asian Paints Ltd", "instrument_key": "NSE_EQ|INE021A01026", "exchange": "NSE"},
    "ULTRACEMCO": {"name": "UltraTech Cement Ltd", "instrument_key": "NSE_EQ|INE481G01011", "exchange": "NSE"},
    "GRASIM": {"name": "Grasim Industries Ltd", "instrument_key": "NSE_EQ|INE047A01021", "exchange": "NSE"},
    "DRREDDY": {"name": "Dr. Reddy's Laboratories Ltd", "instrument_key": "NSE_EQ|INE089A01023", "exchange": "NSE"},
    "CIPLA": {"name": "Cipla Ltd", "instrument_key": "NSE_EQ|INE059A01026", "exchange": "NSE"},
    "DIVISLAB": {"name": "Divi's Laboratories Ltd", "instrument_key": "NSE_EQ|INE361B01024", "exchange": "NSE"},
    "BPCL": {"name": "Bharat Petroleum Corporation Ltd", "instrument_key": "NSE_EQ|INE029A01011", "exchange": "NSE"},
    "COALINDIA": {"name": "Coal India Ltd", "instrument_key": "NSE_EQ|INE522F01014", "exchange": "NSE"},
}

# Option-eligible underlyings
OPTION_ELIGIBLE = list(STATIC_INDICES.keys()) + [
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN",
    "ITC", "BAJFINANCE", "AXISBANK", "KOTAKBANK", "WIPRO", "MARUTI",
    "SUNPHARMA", "TATAMOTORS", "TATASTEEL",
]

# ---------------------------------------------------------------------------
# Default scan universe
# ---------------------------------------------------------------------------

SCAN_UNIVERSE = list(STATIC_INDICES.keys()) + [
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY",
    "SBIN", "ITC", "ADANIENT", "BHARTIARTL", "KOTAKBANK",
    "AXISBANK", "BAJFINANCE", "TATAMOTORS", "MARUTI", "SUNPHARMA",
]


class InstrumentRegistry:
    """Central registry of all known instruments."""

    def __init__(self) -> None:
        self._registry: Dict[str, dict] = {}
        self._name_index: Dict[str, str] = {}  # lower_name -> symbol
        self._build_from_static()

    def _build_from_static(self) -> None:
        for sym, meta in STATIC_INDICES.items():
            self._registry[sym] = {**meta, "type": "INDEX", "symbol": sym}
            self._name_index[meta["name"].lower()] = sym

        for sym, meta in STATIC_STOCKS.items():
            self._registry[sym] = {**meta, "type": "STOCK", "symbol": sym}
            self._name_index[meta["name"].lower()] = sym

    def search(self, query: str, limit: int = 10) -> List[dict]:
        q = query.lower().strip()
        results = []

        for sym, meta in self._registry.items():
            if q in sym.lower() or q in meta.get("name", "").lower():
                results.append(meta)

        results.sort(key=lambda x: (
            0 if x["symbol"].lower().startswith(q) else
            1 if x["name"].lower().startswith(q) else 2
        ))
        return results[:limit]

    def get(self, symbol: str) -> Optional[dict]:
        return self._registry.get(symbol.upper())

    def get_instrument_key(self, symbol: str) -> Optional[str]:
        meta = self.get(symbol)
        return meta.get("instrument_key") if meta else None

    def get_type(self, symbol: str) -> Optional[str]:
        meta = self.get(symbol)
        return meta.get("type") if meta else None

    def is_index(self, symbol: str) -> bool:
        return self.get_type(symbol) == "INDEX"

    def is_option_eligible(self, symbol: str) -> bool:
        return symbol.upper() in OPTION_ELIGIBLE

    def all_symbols(self) -> List[str]:
        return list(self._registry.keys())


# Singleton
registry = InstrumentRegistry()
