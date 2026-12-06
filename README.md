# AI Trading Analyzer — Indian Markets v1.1.0

> **ANALYSIS ONLY — NO AUTOMATED TRADING**
>
> This application generates market analysis signals only. It does **not** place, modify, or cancel trades.
> The final decision is always made manually by the user.

An AI-powered market analysis platform for Indian stocks, indices, and options.
Combines real-time market data, live candlestick charts, technical indicator panels, XGBoost machine learning, and Groq AI to surface the strongest market setups.

---

## What's New in v1.1.0

| Feature | Description |
|---|---|
| **Live Candlestick Chart** | TradingView Lightweight Charts v4 — proper OHLCV candles replacing the old Recharts line proxy |
| **SSE Real-Time Streaming** | `/api/stream/{symbol}` pushes live ticks and candle updates via Server-Sent Events |
| **MarketDataBroadcaster** | REST-polling broadcaster aggregates Upstox LTP ticks into per-timeframe OHLCV candles |
| **CandleAggregator** | Tick-level candle logic — correctly handles interval boundaries, volume accumulation, no duplicates |
| **DataFreshnessBar** | Always-visible LIVE / CONNECTING / STALE / DISCONNECTED status bar |
| **IndicatorPanels** | Dedicated RSI, MACD, ADX, Volume, ATR sub-charts below the main candlestick chart |
| **IndicatorSummaryPanel** | Table showing every indicator the signal engine uses — same calculated values, no divergence |
| **Signal Markers** | BUY/SELL arrows plotted directly on historical candles with timestamp and confidence |
| **Entry / SL / Target lines** | Horizontal reference lines on chart for entry, stop-loss, T1, T2 |
| **Overlay Toggles** | EMA9, EMA21, SMA50, SMA200, Bollinger Bands — configurable per chart |
| **Options Live Chart** | Underlying chart + option chart — each uses its own independent indicator series |
| **V3 Historical Candles** | Upstox V3 endpoint tried first, V2 fallback; separate intraday endpoint |
| **`/api/market/status`** | Per-symbol data-freshness status (LIVE / STALE / NO_DATA / age_seconds) |
| **`/api/candles/intraday`** | Dedicated intraday candle endpoint for live chart initialisation |
| **`/api/stream/{symbol}`** | SSE endpoint — unknown/invalid symbols return 404 (security) |
| **31 new unit tests** | Candle aggregation, interval boundary, volume accumulation, indicator no-lookahead, signal/chart value consistency |
| **TypeScript types** | Added `original_signal`, `plus_di`, `minus_di`, `volume_ma`, `SignalHistoryItem` |

---

## Features

| Feature | Description |
|---|---|
| Live candlestick chart | Proper OHLCV rendering with live candle updates and signal markers |
| Indicator panels | RSI, MACD, ADX, Volume, ATR panels synced with the signal engine |
| Market scanner | Scans universe, ranks top opportunities by score |
| Stock / index analysis | Full technical + ML analysis for any NSE instrument |
| Option chain | Live option chain from Upstox with real expiry dates |
| Option analysis | Signal for a specific expiry + strike + type, separate from underlying |
| Best options | Auto-ranks strongest CE and PE setups |
| XGBoost ML | Direction probability (UP/DOWN/NEUTRAL) |
| Market regime | Classifies conditions (Bullish / Sideways / Bearish / Volatile) |
| Multi-timeframe | 5m / 15m / 1h / 1d alignment confirmation |
| Groq AI | LLM explanation of signals — graceful fallback if unavailable |
| Risk levels | ATR + structure-based entry, stop-loss, target calculation |
| Backtesting | Walk-forward backtester with realistic fills and metrics |
| Paper analysis | Hypothetical trade tracking, clearly labelled |
| Signal history | Persistent log of all generated signals |
| No-Trade logic | Deliberately produces NO TRADE when evidence is weak |

---

## Architecture

### Signal pipeline

```
UPSTOX (read-only REST)
        |
        v
DATA VALIDATION
        |
        v
TECHNICAL INDICATORS  <-- Python / Pandas / NumPy only
        |
        v
FEATURE ENGINEERING
        |
    +---+---+
    v       v
 REGIME   XGBOOST
    +---+---+
        |
        v
MULTI-TIMEFRAME CHECK
        |
        v
SIGNAL ENGINE
        |
        v
RISK CALCULATION
        |
        v
OPPORTUNITY RANKING
        |
        v
GROQ EXPLANATION
        |
        v
DASHBOARD  -->  HUMAN DECISION
```

### Real-time data flow (v1.1.0)

```
Upstox REST LTP  (polled every ~1 s during market hours)
        |
        v
MarketDataBroadcaster
        |
        v
CandleAggregator  (one per symbol + timeframe subscription)
        |
        v
SSE  /api/stream/{symbol}?timeframe=5m
        |
        v
Frontend  useSSE hook (EventSource)
        |
        v
useLivePrice hook  (ltp, liveCandle, closedCandles, isStale)
        |
     +--+--+
     v     v
LiveCandlestickChart    DataFreshnessBar
(LWC v4 OHLCV)          (LIVE / STALE)
```

**Upstox Analytics token note:**
The Analytics token supports all REST market-data endpoints (LTP, OHLCV, option chain). It does not support WebSocket streaming (returns HTTP 410). The `MarketDataBroadcaster` uses REST polling (~1 s interval) and aggregates into candles, giving near-real-time updates without needing a streaming subscription.

---

## Project Structure

```
trading-ai/
|
+-- backend/
|   +-- app/
|   |   +-- main.py                  # FastAPI entry — registers all routers + broadcaster
|   |   +-- config.py                # Pydantic settings (env-vars only)
|   |   +-- schemas.py               # Pydantic request/response schemas
|   |   |
|   |   +-- market_data/
|   |   |   +-- upstox.py            # REST client (V3 first, V2 fallback)
|   |   |   +-- websocket.py         # WS consumer (graceful HTTP 410 handling)
|   |   |   +-- broadcaster.py       # REST-poll broadcaster + CandleAggregator  [v1.1]
|   |   |   +-- instruments.py       # Instrument registry (NSE stocks + indices)
|   |   |   +-- parser.py            # Data validation, DataQuality flags
|   |   |
|   |   +-- indicators/
|   |   |   +-- technical.py         # calc_ema, calc_rsi, calc_macd, calc_adx, calc_atr, BB...
|   |   |   +-- features.py          # XGBoost feature engineering (23 features, no lookahead)
|   |   |
|   |   +-- models/
|   |   |   +-- xgboost_model.py     # Model registry + predictor
|   |   |   +-- training.py          # Offline training (time-series split)
|   |   |   +-- prediction.py        # Live prediction wrapper
|   |   |
|   |   +-- regime/
|   |   |   +-- detector.py          # Market regime classification (7 regimes)
|   |   |
|   |   +-- signals/
|   |   |   +-- signal_engine.py     # BUY / SELL / HOLD / NO_TRADE pipeline
|   |   |
|   |   +-- ranking/
|   |   |   +-- opportunity_ranker.py # Scanner + multi-TF analyser
|   |   |
|   |   +-- options/
|   |   |   +-- analyzer.py          # Option chain (V2 chain format) + CE/PE scoring
|   |   |
|   |   +-- risk/
|   |   |   +-- risk_manager.py      # Entry / SL / target calculation
|   |   |
|   |   +-- ai/
|   |   |   +-- groq_analyzer.py     # Groq integration (fallback-safe)
|   |   |
|   |   +-- backtesting/
|   |   |   +-- engine.py            # Walk-forward backtester (no lookahead)
|   |   |
|   |   +-- paper/
|   |   |   +-- tracker.py           # Hypothetical trade tracker
|   |   |
|   |   +-- database/
|   |   |   +-- database.py          # SQLAlchemy async engine (SQLite / PostgreSQL)
|   |   |   +-- models.py            # ORM models
|   |   |
|   |   +-- routers/
|   |       +-- market.py            # Market data + signal endpoints
|   |       +-- options.py           # Options endpoints
|   |       +-- paper.py             # Paper analysis endpoints
|   |       +-- backtest.py          # Backtest endpoints
|   |       +-- stream.py            # SSE streaming + /api/market/status  [v1.1]
|   |
|   +-- requirements.txt
|   +-- .env.example
|   +-- .env                         # Your credentials (gitignored)
|
+-- frontend/
|   +-- src/
|       +-- charts/
|       |   +-- LiveCandlestickChart.tsx   # TradingView LWC v4 — live OHLCV  [v1.1]
|       |   +-- CandlestickChart.tsx       # Recharts fallback (legacy)
|       |
|       +-- components/
|       |   +-- DataFreshnessBar.tsx       # LIVE / STALE status bar  [v1.1]
|       |   +-- IndicatorPanels.tsx        # RSI / MACD / ADX / Volume / ATR  [v1.1]
|       |   +-- IndicatorSummaryPanel.tsx  # Indicator value table  [v1.1]
|       |   +-- AIAnalysisPanel.tsx
|       |   +-- DataUnavailable.tsx
|       |   +-- DisclaimerBanner.tsx
|       |   +-- MarketOverview.tsx
|       |   +-- OpportunityCard.tsx
|       |   +-- RiskLevelsCard.tsx
|       |   +-- ScoreBar.tsx
|       |   +-- SearchBar.tsx
|       |   +-- SignalBadge.tsx
|       |
|       +-- hooks/
|       |   +-- useSSE.ts             # EventSource hook with reconnect  [v1.1]
|       |   +-- useLivePrice.ts       # LTP + live candle + stale detection  [v1.1]
|       |   +-- useApi.ts             # Generic REST fetch hook
|       |
|       +-- pages/
|       |   +-- Analysis.tsx          # Full live analysis page  [updated v1.1]
|       |   +-- Options.tsx           # Options with live chart  [updated v1.1]
|       |   +-- Dashboard.tsx
|       |   +-- Backtest.tsx
|       |   +-- Paper.tsx
|       |   +-- Settings.tsx
|       |   +-- SignalHistory.tsx
|       |
|       +-- services/api.ts           # Axios client + 503 interceptor
|       +-- types/index.ts            # TypeScript types
|       +-- utils/format.ts           # Formatting helpers
|
+-- models/                           # Trained .pkl files (gitignored)
+-- scripts/
|   +-- train_model.py                # Offline XGBoost trainer
+-- tests/
|   +-- backend/
|       +-- test_indicators.py        # Indicator calculation tests
|       +-- test_signal_engine.py     # Signal engine + regime tests
|       +-- test_no_trading.py        # Security: no order endpoints
|       +-- test_realtime.py          # Candle aggregation, freshness, consistency [v1.1]
|   +-- run_all_tests.py              # Full endpoint + live integration suite
+-- start.bat                         # One-click launcher (Windows)
+-- README.md
```

---

## Quick Start

The fastest way to start is to double-click **`start.bat`**. It:

1. Checks / creates the Python virtual environment
2. Installs backend packages if missing
3. Installs frontend packages (`npm install`) if `node_modules` is absent
4. Opens the backend terminal on port 8000
5. Opens the frontend terminal on port 5173
6. Opens `http://localhost:5173` in your browser

### Manual start

**Backend:**
```powershell
cd C:\Trade\trading-ai\backend
C:\Trade\trading-ai\venv\Scripts\activate
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

**Frontend:**
```powershell
cd C:\Trade\trading-ai\frontend
npm install        # first time only
npm run dev
```

---

## Configuration

### Environment variables

Copy `backend/.env.example` to `backend/.env` and fill in your values:

```env
# Upstox Analytics / Data token (from developer.upstox.com)
# The Analytics token works for all REST market data without OAuth.
# WebSocket streaming requires a full OAuth access token (HTTP 410 with Analytics token).
UPSTOX_ACCESS_TOKEN=your_analytics_token_here

# Groq AI (from console.groq.com) — optional, core analysis works without it
GROQ_API_KEY=your_groq_key_here
GROQ_MODEL=openai/gpt-oss-120b

# Database (SQLite by default; swap for PostgreSQL URL in production)
DATABASE_URL=sqlite+aiosqlite:///./trading.db

# Signal thresholds
MIN_SIGNAL_CONFIDENCE=70
MIN_OPPORTUNITY_SCORE=75
MIN_RISK_REWARD=1.5
```

> `.env` is in `.gitignore`. Never commit it.

### Upstox token types

| Token type | REST data | WebSocket streaming |
|---|---|---|
| Analytics / Data token | Yes — LTP, OHLCV, option chain | No (HTTP 410) |
| OAuth access token | Yes | Yes |

The app works fully with the Analytics token. SSE streaming uses REST polling (~1 s interval), so there is no functional difference from the user's perspective during market hours.

### Groq model

The model `llama3-70b-8192` has been decommissioned. Set `GROQ_MODEL` in `.env` to one of the models available on your account. To list available models:

```python
from groq import Groq
client = Groq(api_key="your_key")
for m in client.models.list().data:
    print(m.id)
```

---

## API Endpoints

All endpoints are **read-only** analysis. No order endpoints exist anywhere in the codebase.

### Existing endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | Health, version, upstox/groq status, data_source |
| GET | `/api/market/overview` | Live index overview (NIFTY, BANKNIFTY, FINNIFTY) |
| GET | `/api/search?q=` | Instrument autocomplete search |
| GET | `/api/candles/{symbol}` | Historical OHLCV candles (daily / intraday) |
| GET | `/api/indicators/{symbol}` | All technical indicators (live data) |
| GET | `/api/regime/{symbol}` | Market regime classification |
| GET | `/api/signal/{symbol}` | Full signal with optional AI explanation |
| GET | `/api/opportunities` | Top-ranked opportunity scanner |
| GET | `/api/mtf/{symbol}` | Multi-timeframe analysis |
| GET | `/api/signals/history` | Persisted signal history |
| GET | `/api/options/{symbol}/expiries` | Real expiry dates from Upstox |
| GET | `/api/options/{symbol}/chain` | Live option chain (V2 format) |
| GET | `/api/options/{symbol}/best` | Best CE and PE setups |
| GET | `/api/options/analyze` | Single option contract analysis |
| POST | `/api/paper` | Create hypothetical paper trade |
| GET | `/api/paper` | List paper trades |
| POST | `/api/backtest` | Run walk-forward backtest |
| GET | `/api/backtest/{id}` | Retrieve saved backtest result |

### New v1.1.0 endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/api/stream/{symbol}?timeframe=` | SSE stream: live ticks + candle events (EventSource) |
| GET | `/api/market/status?symbol=` | Data-freshness status: LIVE / STALE / NO_DATA + age_seconds |
| GET | `/api/candles/intraday/{symbol}?timeframe=` | Recent intraday candles for chart initialisation |

### SSE event types

The `/api/stream/{symbol}` endpoint emits named SSE events:

```
event: tick         # LTP-only update (no candle change)
event: update       # Current candle H/L/C updated
event: new_candle   # Previous candle finalised, new one opened
event: status       # Market state change
```

Each event payload:
```json
{
  "event": "update",
  "symbol": "NIFTY",
  "timeframe": "5m",
  "ltp": 22450.30,
  "change_pct": -0.42,
  "candle": { "timestamp": "...", "open": 22460, "high": 22475, "low": 22440, "close": 22450, "volume": 12500, "is_closed": false },
  "closed_candle": null,
  "ist_ts": "10:35:12",
  "is_stale": false,
  "market_status": "OPEN"
}
```

---

## Real-Time Chart Usage

### Connection states

| State | Meaning |
|---|---|
| `LIVE` | Receiving ticks, data is fresh (< 30 s old) |
| `CONNECTING` | EventSource opened, waiting for first event |
| `STALE` | Last tick > 30 s ago while market was open |
| `DISCONNECTED` | EventSource closed or connection failed |
| `CLOSED` | Market is closed (expected, not an error) |
| `NO_DATA` | Upstox not configured |

### Stale data behaviour

When data becomes stale:
1. `DataFreshnessBar` shows amber `STALE DATA — prices may be outdated — signals paused`
2. The `LiveCandlestickChart` shows a stale overlay banner
3. The Refresh button is disabled
4. Signal recalculation on candle close is suppressed
5. EventSource reconnects automatically with exponential backoff (2 s → 30 s max)

### Indicator overlay values

The indicator overlays and summary panel display values from the **same** `calculate_all_indicators()` call that feeds the signal engine. There is no separate chart-side indicator calculation — the values shown on the chart are exactly what the model used.

---

## Model Training

```powershell
cd C:\Trade\trading-ai
venv\Scripts\activate

# NIFTY daily model
python scripts/train_model.py --symbol NIFTY --days 1000 --model-name xgb_nifty

# Stock model
python scripts/train_model.py --symbol RELIANCE --days 1000 --model-name xgb_stocks
```

Without trained models the system runs on technicals only — XGBoost panel shows "model unavailable".

---

## Running Tests

```powershell
cd C:\Trade\trading-ai
venv\Scripts\activate

# All unit tests (61 tests)
pytest tests/backend/ -v

# Full endpoint + live integration suite (182 checks)
python tests/run_all_tests.py

# Individual test groups
pytest tests/backend/test_no_trading.py -v      # Security: no order endpoints
pytest tests/backend/test_realtime.py -v        # Candle aggregation + indicator consistency
pytest tests/backend/test_indicators.py -v      # Indicator calculation correctness
```

**Test coverage (v1.1.0):**

| Suite | Tests | What it verifies |
|---|---|---|
| `test_indicators.py` | 10 | EMA, SMA, RSI, MACD, BB, ATR, ADX correctness |
| `test_signal_engine.py` | 12 | Signal pipeline, regime, data quality |
| `test_no_trading.py` | 8 | No order endpoints anywhere in the codebase |
| `test_realtime.py` | 31 | Candle aggregation, tick→candle, no-lookahead, stale data, Groq fallback |
| `run_all_tests.py` | 182 | Live API endpoints, Upstox prices, Groq AI, option chain, security |
| **Total** | **243** | |

---

## Troubleshooting

**Backend won't start**
```powershell
venv\Scripts\activate
pip install -r backend/requirements.txt
python -m uvicorn app.main:app --reload
```

**Upstox data returns 503**
- Verify `UPSTOX_ACCESS_TOKEN` in `backend/.env`
- Analytics tokens expire — regenerate in the Upstox developer portal
- All live endpoints require the token; there is no demo fallback

**WebSocket returns HTTP 410**
- Expected with the Analytics token — this is normal
- The `MarketDataBroadcaster` REST polling handles live data instead
- The log message `"Analytics token does not support streaming feed"` is informational

**SSE stream shows CONNECTING and never becomes LIVE**
- Market may be closed — the broadcaster pauses polling when closed
- Check `GET /api/market/status` to see current state
- Verify `UPSTOX_ACCESS_TOKEN` is set

**Chart shows stale data warning**
- Market may have closed during your session — expected
- Check your network connection to the backend
- The EventSource will reconnect automatically

**Groq AI unavailable**
- Set `GROQ_API_KEY` in `.env`
- Core analysis (indicators, XGBoost, regime) continues without Groq
- Set `GROQ_MODEL` to a chat-capable model on your account

**Frontend not connecting to backend**
- Backend must be on port 8000 (Vite proxies `/api/*` to it)
- Check `CORS_ORIGINS=http://localhost:5173` in `.env`

**`lightweight-charts` not found**
- Run `npm install` in `frontend/` — it is in `package.json`
- Or let `start.bat` handle it automatically

---

## Security

- All API keys are backend-only — never exposed in frontend JavaScript
- Input validation via Pydantic schemas on every endpoint
- No broker order endpoints exist anywhere in the codebase
- `/api/stream/{symbol}` validates the symbol against the instrument registry — unknown symbols return 404
- `.env` is in `.gitignore`
- No trading PIN / MPIN stored or requested

---

## Disclaimer

This software is an **analysis tool only**. It does not and cannot:
- Place buy or sell orders
- Execute trades automatically
- Connect to broker order APIs
- Store or request trading credentials

No signal, score, or confidence metric is a guarantee of profit. Past analytical results do not predict future performance. Always perform your own due diligence before making any investment decision.

---

*Built with FastAPI · React · TradingView Lightweight Charts · XGBoost · Groq AI · Upstox Market Data*
