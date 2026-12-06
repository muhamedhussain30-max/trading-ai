"""
FastAPI application entry point.

ANALYSIS ONLY — NO AUTOMATED TRADING
This application generates market analysis signals only.
It does NOT place, modify, or cancel trades.
"""
import asyncio
import logging
import time
from collections import defaultdict, deque

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.database.database import init_db
from app.market_data.broadcaster import get_broadcaster
from app.models.xgboost_model import model_registry
from app.routers import backtest, market, options, options_training, paper, recorder, settings as settings_routes, stream, training

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)
_recorder_supervisor: asyncio.Task | None = None
_request_times: dict[str, deque[float]] = defaultdict(deque)


async def _supervise_option_recorder() -> None:
    """Restart a requested recorder if its detached worker exits unexpectedly."""
    from app.options.chain_recorder import resume_recorder_if_requested
    while True:
        await asyncio.sleep(30)
        try:
            resume_recorder_if_requested()
        except Exception:
            logger.exception("Could not resume the requested option-chain recorder.")

settings = get_settings()

app = FastAPI(
    title="AI Trading Analyzer — Indian Markets",
    description=(
        "ANALYSIS ONLY — NO AUTOMATED TRADING\n\n"
        "This application generates market analysis signals for Indian stocks, "
        "indices, and options. It does NOT place, modify, or cancel trades.\n\n"
        "The final trading decision is always made manually by the user."
    ),
    version="1.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS — must allow EventSource (SSE) from the frontend origin
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["*"],
)


@app.middleware("http")
async def limit_and_log_requests(request: Request, call_next):
    """Apply a small per-client API limit and log paths without query secrets."""
    now = time.monotonic()
    client = request.client.host if request.client else "unknown"
    recent = _request_times[client]
    while recent and now - recent[0] >= 60:
        recent.popleft()
    if len(recent) >= settings.api_rate_limit_per_minute:
        return JSONResponse({"detail": "Rate limit exceeded."}, status_code=429)
    recent.append(now)
    logger.info("%s %s", request.method, request.url.path)
    return await call_next(request)

# Routers
app.include_router(market.router)
app.include_router(options.router)
app.include_router(paper.router)
app.include_router(settings_routes.router)
app.include_router(backtest.router)
app.include_router(stream.router)
app.include_router(training.router)
app.include_router(options_training.router)
app.include_router(recorder.router)


@app.on_event("startup")
async def startup():
    global _recorder_supervisor
    logger.info("=" * 60)
    logger.info("AI Trading Analyzer v1.1.0 starting up")
    logger.info("ANALYSIS ONLY — NO AUTOMATED TRADING")
    logger.info("=" * 60)

    await init_db()
    logger.info("Database initialised.")

    from app.paper.session import restore_session
    await restore_session()

    # A detached recorder survives an API-only restart. If the host restarted,
    # restore the user's persisted run intent from its control file.
    from app.options.chain_recorder import resume_recorder_if_requested
    resumed_recorder = resume_recorder_if_requested()
    if resumed_recorder:
        logger.info("Option-chain recorder resumed after API startup.")
    _recorder_supervisor = asyncio.create_task(_supervise_option_recorder())

    model_registry.load_all()
    logger.info("ML model registry loaded.")

    if settings.is_upstox_configured:
        # Start the REST-based broadcaster (primary real-time path)
        broadcaster = get_broadcaster()
        await broadcaster.start()
        logger.info("Market data broadcaster started.")

    else:
        logger.warning(
            "Upstox access token NOT configured. "
            "Live endpoints will return 503 until UPSTOX_ACCESS_TOKEN is set."
        )

    if not (settings.is_groq_configured or settings.is_gemini_configured):
        logger.warning("No AI key configured — AI explanations will be unavailable.")

    logger.info("Startup complete. API at http://localhost:%d", settings.app_port)


@app.on_event("shutdown")
async def shutdown():
    global _recorder_supervisor
    if _recorder_supervisor:
        _recorder_supervisor.cancel()
        try:
            await _recorder_supervisor
        except asyncio.CancelledError:
            pass
        _recorder_supervisor = None
    broadcaster = get_broadcaster()
    await broadcaster.stop()

    logger.info("Shutdown complete.")


@app.get("/")
async def root():
    return {
        "application": "AI Trading Analyzer — Indian Markets",
        "version": "1.1.0",
        "status": "running",
        "disclaimer": (
            "ANALYSIS ONLY — NO AUTOMATED TRADING. "
            "This application generates market analysis signals only. "
            "It does not place, modify, or cancel trades. "
            "The final decision is always made manually by the user."
        ),
        "docs": "/docs",
    }
