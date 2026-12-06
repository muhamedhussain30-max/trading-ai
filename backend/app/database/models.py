"""
SQLAlchemy ORM models.
Designed for SQLite now, PostgreSQL-compatible later.
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# Signal History
# ---------------------------------------------------------------------------

class SignalRecord(Base):
    __tablename__ = "signal_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)

    symbol: Mapped[str] = mapped_column(String(50), index=True)
    instrument_type: Mapped[str] = mapped_column(String(20))  # STOCK | INDEX | OPTION
    expiry: Mapped[str | None] = mapped_column(String(20), nullable=True)
    strike: Mapped[float | None] = mapped_column(Float, nullable=True)
    option_type: Mapped[str | None] = mapped_column(String(4), nullable=True)  # CE | PE

    timeframe: Mapped[str] = mapped_column(String(10))
    price: Mapped[float] = mapped_column(Float)
    signal: Mapped[str] = mapped_column(String(10))  # BUY | SELL | HOLD | NO_TRADE
    confidence: Mapped[float] = mapped_column(Float)
    opportunity_score: Mapped[float] = mapped_column(Float)

    entry: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    target1: Mapped[float | None] = mapped_column(Float, nullable=True)
    target2: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_reward: Mapped[float | None] = mapped_column(Float, nullable=True)

    xgboost_up_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    xgboost_down_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    xgboost_neutral_prob: Mapped[float | None] = mapped_column(Float, nullable=True)

    market_regime: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    inputs_json: Mapped[str] = mapped_column(Text, default="{}")
    model_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    data_as_of: Mapped[str | None] = mapped_column(String(40), nullable=True)
    validation_status: Mapped[str] = mapped_column(String(50), default="UNVALIDATED - research only")
    sample_size: Mapped[int] = mapped_column(Integer, default=0)

    # Outcome tracking
    status: Mapped[str] = mapped_column(String(20), default="OPEN")  # OPEN | TARGET_HIT | SL_HIT | EXPIRED

    __table_args__ = (
        Index("ix_signal_symbol_ts", "symbol", "timestamp"),
    )


# ---------------------------------------------------------------------------
# Paper Analysis Tracking
# ---------------------------------------------------------------------------

class PaperTrade(Base):
    __tablename__ = "paper_trades"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    signal_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    symbol: Mapped[str] = mapped_column(String(50), index=True)
    instrument_type: Mapped[str] = mapped_column(String(20))
    expiry: Mapped[str | None] = mapped_column(String(20), nullable=True)
    strike: Mapped[float | None] = mapped_column(Float, nullable=True)
    option_type: Mapped[str | None] = mapped_column(String(4), nullable=True)

    direction: Mapped[str] = mapped_column(String(10))  # BUY | SELL
    entry_price: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    target1: Mapped[float] = mapped_column(Float)
    target2: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_reward: Mapped[float] = mapped_column(Float)

    current_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    pnl_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    status: Mapped[str] = mapped_column(String(20), default="OPEN")  # OPEN | TARGET1_HIT | TARGET2_HIT | SL_HIT | CLOSED
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class PaperSession(Base):
    __tablename__ = "paper_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    status: Mapped[str] = mapped_column(String(20), index=True)
    mode: Mapped[str] = mapped_column(String(20))
    starting_capital: Mapped[str] = mapped_column(String(40))
    cash: Mapped[str] = mapped_column(String(40))
    active_contract_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    halt_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class PaperSessionTrade(Base):
    __tablename__ = "paper_session_trades"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    payload_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaperSessionEvent(Base):
    __tablename__ = "paper_session_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaperEquityPoint(Base):
    __tablename__ = "paper_equity_curve"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    equity: Mapped[str] = mapped_column(String(40))
    cash: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------------------
# Backtest Results
# ---------------------------------------------------------------------------

class BacktestResult(Base):
    __tablename__ = "backtest_results"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    symbol: Mapped[str] = mapped_column(String(50))
    instrument_type: Mapped[str] = mapped_column(String(20))
    timeframe: Mapped[str] = mapped_column(String(10))
    start_date: Mapped[str] = mapped_column(String(20))
    end_date: Mapped[str] = mapped_column(String(20))

    initial_capital: Mapped[float] = mapped_column(Float)
    risk_per_trade: Mapped[float] = mapped_column(Float)
    min_confidence: Mapped[float] = mapped_column(Float)
    min_score: Mapped[float] = mapped_column(Float)
    min_rr: Mapped[float] = mapped_column(Float)

    # Metrics
    total_setups: Mapped[int] = mapped_column(Integer)
    buy_setups: Mapped[int] = mapped_column(Integer)
    sell_setups: Mapped[int] = mapped_column(Integer)
    no_trade_setups: Mapped[int] = mapped_column(Integer)
    winning_setups: Mapped[int] = mapped_column(Integer)
    losing_setups: Mapped[int] = mapped_column(Integer)
    win_rate: Mapped[float] = mapped_column(Float)
    avg_return: Mapped[float] = mapped_column(Float)
    profit_factor: Mapped[float] = mapped_column(Float)
    max_drawdown: Mapped[float] = mapped_column(Float)
    sharpe_ratio: Mapped[float] = mapped_column(Float)
    avg_risk_reward: Mapped[float] = mapped_column(Float)
    final_capital: Mapped[float] = mapped_column(Float)
    total_return_pct: Mapped[float] = mapped_column(Float)

    summary_json: Mapped[str | None] = mapped_column(Text, nullable=True)


# ---------------------------------------------------------------------------
# Model Metadata
# ---------------------------------------------------------------------------

class ModelMetadata(Base):
    __tablename__ = "model_metadata"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    model_name: Mapped[str] = mapped_column(String(100), unique=True)
    instrument_group: Mapped[str] = mapped_column(String(50))
    version: Mapped[str] = mapped_column(String(20))
    file_path: Mapped[str] = mapped_column(String(255))

    accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)
    precision: Mapped[float | None] = mapped_column(Float, nullable=True)
    recall: Mapped[float | None] = mapped_column(Float, nullable=True)
    f1_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    roc_auc: Mapped[float | None] = mapped_column(Float, nullable=True)

    train_start: Mapped[str | None] = mapped_column(String(20), nullable=True)
    train_end: Mapped[str | None] = mapped_column(String(20), nullable=True)
    feature_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------------------
# Dataset Registry  (one row per instrument+timeframe combination)
# ---------------------------------------------------------------------------

class DatasetRecord(Base):
    """
    Tracks the collection state and health of every (symbol, timeframe) dataset.
    Updated automatically by the DataCollector after each fetch.
    Never deleted — even when a model retrains or is deprecated.
    """
    __tablename__ = "dataset_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    symbol: Mapped[str]      = mapped_column(String(50),  index=True)
    asset_class: Mapped[str] = mapped_column(String(20))   # stocks | indices | options
    timeframe: Mapped[str]   = mapped_column(String(10))

    # Coverage
    earliest_candle: Mapped[str | None]  = mapped_column(String(30), nullable=True)
    latest_candle: Mapped[str | None]    = mapped_column(String(30), nullable=True)
    total_candles: Mapped[int]           = mapped_column(Integer, default=0)
    last_fetch_utc: Mapped[str | None]   = mapped_column(String(30), nullable=True)
    last_successful_fetch_utc: Mapped[str | None] = mapped_column(String(30), nullable=True)

    # Status
    collection_status: Mapped[str] = mapped_column(String(30), default="NOT_STARTED")
    # NOT_STARTED | COLLECTING | DATA_READY | INSUFFICIENT_DATA | DATA_UNAVAILABLE | ERROR
    missing_ranges_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_source: Mapped[str] = mapped_column(String(50), default="upstox_v3")
    training_eligible: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        Index("ix_dataset_symbol_tf", "symbol", "timeframe"),
    )


# ---------------------------------------------------------------------------
# Per-Timeframe Model Registry  (extends / replaces old ModelMetadata)
# ---------------------------------------------------------------------------

class TrainedModel(Base):
    """
    Registry entry for every trained XGBoost model.
    - One row per training run (versions are never overwritten, only superseded).
    - `is_active` is True for at most one model per (asset_class, timeframe, coverage).
    - Linked to the dataset version used via `dataset_record_id`.
    """
    __tablename__ = "trained_models"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Identity
    model_key: Mapped[str]      = mapped_column(String(100), index=True)
    # e.g. "stocks_1d", "indices_5m", "options_15m", "NIFTY_5m"
    asset_class: Mapped[str]    = mapped_column(String(20))
    timeframe: Mapped[str]      = mapped_column(String(10))
    prediction_horizon: Mapped[int] = mapped_column(Integer, default=5)
    # forward_periods used for target labelling
    coverage: Mapped[str | None]   = mapped_column(String(50), nullable=True)
    # "all_stocks" | "all_indices" | "NIFTY" | etc.
    version: Mapped[str]           = mapped_column(String(20))
    file_path: Mapped[str]         = mapped_column(String(512))
    feature_schema: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list

    # Source dataset
    dataset_record_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    train_start: Mapped[str | None] = mapped_column(String(30), nullable=True)
    train_end: Mapped[str | None]   = mapped_column(String(30), nullable=True)
    train_rows: Mapped[int | None]  = mapped_column(Integer, nullable=True)
    val_rows: Mapped[int | None]    = mapped_column(Integer, nullable=True)
    test_rows: Mapped[int | None]   = mapped_column(Integer, nullable=True)

    # Evaluation
    accuracy: Mapped[float | None]    = mapped_column(Float, nullable=True)
    f1_score: Mapped[float | None]    = mapped_column(Float, nullable=True)
    precision: Mapped[float | None]   = mapped_column(Float, nullable=True)
    recall: Mapped[float | None]      = mapped_column(Float, nullable=True)
    roc_auc: Mapped[float | None]     = mapped_column(Float, nullable=True)
    walk_forward_win_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    evaluation_report_path: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # Promotion state
    validation_status: Mapped[str] = mapped_column(String(20), default="CANDIDATE")
    # CANDIDATE | APPROVED | REJECTED | SUPERSEDED
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None]  = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_trained_model_key", "model_key"),
    )


# ---------------------------------------------------------------------------
# Training Jobs
# ---------------------------------------------------------------------------

class TrainingJob(Base):
    """
    Tracks each model training run — success, failure, metrics.
    Never deleted. Allows audit trail of all training attempts.
    """
    __tablename__ = "training_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    model_key: Mapped[str]   = mapped_column(String(100), index=True)
    asset_class: Mapped[str] = mapped_column(String(20))
    timeframe: Mapped[str]   = mapped_column(String(10))
    triggered_by: Mapped[str] = mapped_column(String(50), default="manual")
    # "manual" | "scheduler" | "api" | "data_threshold"

    status: Mapped[str] = mapped_column(String(20), default="RUNNING")
    # RUNNING | COMPLETED | FAILED | INSUFFICIENT_DATA

    train_rows: Mapped[int | None]    = mapped_column(Integer, nullable=True)
    accuracy: Mapped[float | None]    = mapped_column(Float, nullable=True)
    f1_score: Mapped[float | None]    = mapped_column(Float, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_model_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    promoted: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------------------------------------------------------------------------
# Signal Outcome Feedback
# ---------------------------------------------------------------------------

class SignalOutcomeRecord(Base):
    """
    Records every signal's predicted vs. actual outcome.
    Written at prediction time with outcome filled in after the horizon elapses.
    Never retroactively modifies prediction labels.
    Never used for automated trade execution.
    """
    __tablename__ = "signal_outcomes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    outcome_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    signal_record_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    symbol: Mapped[str]          = mapped_column(String(50), index=True)
    timeframe: Mapped[str]       = mapped_column(String(10))
    instrument_type: Mapped[str] = mapped_column(String(20))

    # Prediction (captured at signal time — never changed)
    prediction_ts: Mapped[str]   = mapped_column(String(30))  # ISO UTC
    signal: Mapped[str]          = mapped_column(String(10))  # BUY|SELL|HOLD|NO_TRADE
    predicted_direction: Mapped[str | None] = mapped_column(String(10), nullable=True)
    confidence: Mapped[float | None]         = mapped_column(Float, nullable=True)
    entry_price: Mapped[float | None]        = mapped_column(Float, nullable=True)
    prediction_horizon_candles: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_key: Mapped[str | None]            = mapped_column(String(100), nullable=True)
    model_version: Mapped[str | None]        = mapped_column(String(20), nullable=True)

    # Outcome (filled after horizon elapses — null until then)
    outcome_price: Mapped[float | None]       = mapped_column(Float, nullable=True)
    outcome_direction: Mapped[str | None]     = mapped_column(String(10), nullable=True)
    # UP | DOWN | NEUTRAL (based on actual price move)
    prediction_correct: Mapped[bool | None]   = mapped_column(Boolean, nullable=True)
    actual_return_pct: Mapped[float | None]   = mapped_column(Float, nullable=True)
    outcome_missing: Mapped[bool]             = mapped_column(Boolean, default=False)
    outcome_missing_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
