"""
Pydantic schemas for API request/response validation.
All data that crosses API boundaries is validated here.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ---------------------------------------------------------------------------
# Common
# ---------------------------------------------------------------------------

class HealthResponse(BaseModel):
    status: str
    timestamp: datetime
    upstox_configured: bool
    groq_configured: bool
    market_status: str
    version: str = "1.0.0"


class ErrorResponse(BaseModel):
    error: str
    detail: Optional[str] = None


# ---------------------------------------------------------------------------
# Market / Instruments
# ---------------------------------------------------------------------------

class InstrumentInfo(BaseModel):
    symbol: str
    name: str
    exchange: str
    instrument_type: str  # STOCK | INDEX | OPTION | FUTURE
    instrument_key: Optional[str] = None
    lot_size: Optional[int] = None
    tick_size: Optional[float] = None


class SearchResult(BaseModel):
    symbol: str
    name: str
    exchange: str
    instrument_type: str
    instrument_key: Optional[str] = None


class SearchResponse(BaseModel):
    query: str
    results: List[SearchResult]


class OHLCVCandle(BaseModel):
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


class MarketOverviewItem(BaseModel):
    symbol: str
    name: str
    ltp: Optional[float] = None
    change: Optional[float] = None
    change_pct: Optional[float] = None
    trend: Optional[str] = None
    regime: Optional[str] = None


class MarketOverviewResponse(BaseModel):
    indices: List[MarketOverviewItem]
    market_status: str
    timestamp: datetime


# ---------------------------------------------------------------------------
# Technical Indicators
# ---------------------------------------------------------------------------

class TechnicalIndicators(BaseModel):
    rsi: Optional[float] = None
    ema9: Optional[float] = None
    ema21: Optional[float] = None
    sma20: Optional[float] = None
    sma50: Optional[float] = None
    sma200: Optional[float] = None
    macd: Optional[float] = None
    macd_signal: Optional[float] = None
    macd_histogram: Optional[float] = None
    bb_upper: Optional[float] = None
    bb_middle: Optional[float] = None
    bb_lower: Optional[float] = None
    bb_position: Optional[float] = None  # 0-1 position within bands
    atr: Optional[float] = None
    adx: Optional[float] = None
    vwap: Optional[float] = None
    volume_ma: Optional[float] = None
    volume_ratio: Optional[float] = None
    momentum: Optional[float] = None
    volatility: Optional[float] = None


class TimeframeAnalysis(BaseModel):
    timeframe: str
    trend: str
    indicators: TechnicalIndicators
    candle_count: int


class MultiTimeframeAnalysis(BaseModel):
    symbol: str
    timeframes: List[TimeframeAnalysis]
    overall_confirmation: str  # STRONG | MODERATE | WEAK | CONFLICTING


# ---------------------------------------------------------------------------
# Market Regime
# ---------------------------------------------------------------------------

class RegimeResponse(BaseModel):
    symbol: str
    regime: str  # STRONG_BULLISH | BULLISH | SIDEWAYS | BEARISH | STRONG_BEARISH | HIGH_VOLATILITY | LOW_VOLATILITY
    adx: Optional[float] = None
    trend_strength: str  # STRONG | MODERATE | WEAK
    volatility_level: str  # HIGH | NORMAL | LOW
    description: str


# ---------------------------------------------------------------------------
# XGBoost Predictions
# ---------------------------------------------------------------------------

class XGBoostPrediction(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    up_probability: float
    down_probability: float
    neutral_probability: float
    predicted_direction: str  # UP | DOWN | NEUTRAL
    model_available: bool
    model_name: Optional[str] = None


# ---------------------------------------------------------------------------
# Risk / Levels
# ---------------------------------------------------------------------------

class RiskLevels(BaseModel):
    entry: float
    stop_loss: float
    target1: float
    target2: Optional[float] = None
    risk_amount: float
    reward_amount: float
    risk_reward_ratio: float
    atr_used: Optional[float] = None
    is_option: bool = False


# ---------------------------------------------------------------------------
# Signal
# ---------------------------------------------------------------------------

class SignalResponse(BaseModel):
    symbol: str
    instrument_type: str
    signal: str  # BUY | SELL | HOLD | NO_TRADE
    confidence: float = Field(ge=0, le=100)
    opportunity_score: float = Field(ge=0, le=100)
    regime: str
    xgboost: Optional[XGBoostPrediction] = None
    indicators: Optional[TechnicalIndicators] = None
    risk_levels: Optional[RiskLevels] = None
    reasons: List[str] = []
    risks: List[str] = []
    invalidation: Optional[str] = None
    data_quality: str = "OK"  # OK | STALE | MISSING | INSUFFICIENT
    no_trade_reason: Optional[str] = None
    timestamp: Optional[datetime] = None

    # Option-specific
    expiry: Optional[str] = None
    strike: Optional[float] = None
    option_type: Optional[str] = None
    underlying_signal: Optional[str] = None


# ---------------------------------------------------------------------------
# Opportunity (ranked)
# ---------------------------------------------------------------------------

class OpportunityItem(BaseModel):
    rank: int
    symbol: str
    display_name: str
    instrument_type: str
    signal: str
    opportunity_score: float
    confidence: float
    trend: str
    regime: str
    risk_reward: Optional[float] = None
    entry: Optional[float] = None
    stop_loss: Optional[float] = None
    target1: Optional[float] = None
    ltp: Optional[float] = None
    reasons: List[str] = []
    risks: List[str] = []

    # Option fields
    expiry: Optional[str] = None
    strike: Optional[float] = None
    option_type: Optional[str] = None


class OpportunitiesResponse(BaseModel):
    opportunities: List[OpportunityItem]
    total_scanned: int
    qualified: int
    filtered_out: int
    no_quality_setup: bool
    message: Optional[str] = None
    timestamp: datetime


# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------

class OptionContractInfo(BaseModel):
    instrument_key: str
    symbol: str
    underlying: str
    expiry: str
    strike: float
    option_type: str  # CE | PE
    ltp: Optional[float] = None
    bid: Optional[float] = None
    ask: Optional[float] = None
    volume: Optional[int] = None
    oi: Optional[int] = None
    oi_change: Optional[int] = None
    iv: Optional[float] = None
    delta: Optional[float] = None
    gamma: Optional[float] = None
    theta: Optional[float] = None
    vega: Optional[float] = None
    intrinsic_value: Optional[float] = None
    time_value: Optional[float] = None


class OptionChainRow(BaseModel):
    strike: float
    call: Optional[OptionContractInfo] = None
    put: Optional[OptionContractInfo] = None


class OptionChainResponse(BaseModel):
    underlying: str
    underlying_ltp: Optional[float] = None
    expiry: str
    chain: List[OptionChainRow]
    timestamp: datetime


class BestOptionSetup(BaseModel):
    rank: int
    instrument_key: str
    strike: float
    option_type: str
    expiry: str
    ltp: Optional[float] = None
    opportunity_score: float
    confidence: float
    risk_reward: Optional[float] = None
    signal: str
    reasons: List[str] = []


class BestOptionsResponse(BaseModel):
    underlying: str
    expiry: str
    best_calls: List[BestOptionSetup]
    best_puts: List[BestOptionSetup]
    timestamp: datetime


# ---------------------------------------------------------------------------
# AI / Groq
# ---------------------------------------------------------------------------

class GroqAnalysisResponse(BaseModel):
    signal: str
    summary: str
    reasons: List[str]
    risks: List[str]
    invalidation: str
    ai_available: bool = True
    fallback_message: Optional[str] = None


# ---------------------------------------------------------------------------
# Signal History
# ---------------------------------------------------------------------------

class SignalHistoryItem(BaseModel):
    id: str
    timestamp: datetime
    symbol: str
    instrument_type: str
    expiry: Optional[str] = None
    strike: Optional[float] = None
    option_type: Optional[str] = None
    timeframe: str
    price: float
    signal: str
    confidence: float
    opportunity_score: float
    entry: Optional[float] = None
    stop_loss: Optional[float] = None
    target1: Optional[float] = None
    target2: Optional[float] = None
    risk_reward: Optional[float] = None
    market_regime: Optional[str] = None
    reason: Optional[str] = None
    status: str


class SignalHistoryResponse(BaseModel):
    signals: List[SignalHistoryItem]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------------------
# Paper Analysis
# ---------------------------------------------------------------------------

class PaperTradeCreate(BaseModel):
    signal_id: Optional[str] = None
    symbol: str
    instrument_type: str
    expiry: Optional[str] = None
    strike: Optional[float] = None
    option_type: Optional[str] = None
    direction: str
    entry_price: float
    stop_loss: float
    target1: float
    target2: Optional[float] = None
    risk_reward: float
    notes: Optional[str] = None


class PaperSuggestRequest(BaseModel):
    capital: Decimal = Field(gt=0)
    underlying: str = Field(default="NIFTY", max_length=20)
    research_mode: bool = False

    @field_validator("capital")
    @classmethod
    def capital_precision(cls, value: Decimal) -> Decimal:
        if value.as_tuple().exponent < -2 or value.adjusted() > 11:
            raise ValueError("Capital supports up to 12 whole digits and 2 decimal places.")
        return value


class PaperStartRequest(BaseModel):
    capital: Decimal = Field(gt=0)
    mode: Literal["validated", "research"] = "validated"

    @field_validator("capital")
    @classmethod
    def capital_precision(cls, value: Decimal) -> Decimal:
        if value.as_tuple().exponent < -2 or value.adjusted() > 11:
            raise ValueError("Capital supports up to 12 whole digits and 2 decimal places.")
        return value


class ChargeEstimateRequest(BaseModel):
    segment: Literal["NSE_OPTIONS", "BSE_OPTIONS", "NSE_EQUITY_INTRADAY", "NSE_EQUITY_DELIVERY", "NSE_FUTURES", "BSE_EQUITY_INTRADAY", "BSE_EQUITY_DELIVERY", "BSE_FUTURES"]
    instrument: str = Field(default="NIFTY", max_length=30)
    buy_price: Decimal = Field(ge=0)
    sell_price: Decimal = Field(ge=0)
    quantity: int = Field(gt=0, le=10000000)
    executed_orders: int = Field(default=2, gt=0, le=100)
    trade_date: Optional[date] = None
    exercised_intrinsic: Optional[Decimal] = Field(default=None, ge=0)

    @field_validator("buy_price", "sell_price", "exercised_intrinsic")
    @classmethod
    def price_precision(cls, value: Optional[Decimal]) -> Optional[Decimal]:
        if value is not None and value.as_tuple().exponent < -4:
            raise ValueError("Prices support up to 4 decimal places.")
        return value


class PaperTradeResponse(BaseModel):
    id: str
    created_at: datetime
    symbol: str
    instrument_type: str
    expiry: Optional[str] = None
    strike: Optional[float] = None
    option_type: Optional[str] = None
    direction: str
    entry_price: float
    stop_loss: float
    target1: float
    target2: Optional[float] = None
    risk_reward: float
    current_price: Optional[float] = None
    pnl: Optional[float] = None
    pnl_pct: Optional[float] = None
    status: str
    closed_at: Optional[datetime] = None
    close_price: Optional[float] = None
    notes: Optional[str] = None


# ---------------------------------------------------------------------------
# Backtesting
# ---------------------------------------------------------------------------

class BacktestRequest(BaseModel):
    symbol: str
    instrument_type: str = "STOCK"
    timeframe: str = "1d"
    start_date: str
    end_date: str
    initial_capital: float = 100000.0
    risk_per_trade: float = 1.0  # % of capital
    min_confidence: float = 70.0
    min_score: float = 75.0
    min_rr: float = 1.5

    @field_validator("risk_per_trade")
    @classmethod
    def validate_risk(cls, v: float) -> float:
        if v <= 0 or v > 10:
            raise ValueError("risk_per_trade must be between 0 and 10")
        return v


class BacktestMetrics(BaseModel):
    total_setups: int
    buy_setups: int
    sell_setups: int
    no_trade_setups: int
    winning_setups: int
    losing_setups: int
    win_rate: float
    avg_return: float
    profit_factor: float
    max_drawdown: float
    sharpe_ratio: float
    avg_risk_reward: float
    initial_capital: float
    final_capital: float
    total_return_pct: float
    consecutive_wins: int
    consecutive_losses: int


class BacktestResponse(BaseModel):
    id: str
    symbol: str
    timeframe: str
    start_date: str
    end_date: str
    metrics: BacktestMetrics
    equity_curve: List[Dict[str, Any]] = []
    trade_log: List[Dict[str, Any]] = []
    disclaimer: str = (
        "Historical backtest results do not guarantee future performance. "
        "Opportunity scores and model confidence are analytical metrics only."
    )
