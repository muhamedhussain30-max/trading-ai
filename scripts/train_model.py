"""
Offline model training script.
Run this to train XGBoost models on historical data.

Usage (from project root):
    venv\\Scripts\\activate
    python scripts/train_model.py --symbol NIFTY --days 1000 --model-name xgb_nifty

This script requires a valid Upstox access token. No demo/synthetic fallbacks.
"""
import argparse
import asyncio
import json
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger(__name__)


async def fetch_or_generate(symbol: str, days: int):
    """Fetch historical data from Upstox."""
    from app.config import get_settings
    from app.market_data.instruments import registry
    from app.market_data.parser import candles_to_dataframe

    settings = get_settings()

    if settings.is_upstox_configured:
        from app.market_data.upstox import get_upstox_client
        client = get_upstox_client()
        ikey = registry.get_instrument_key(symbol)
        if ikey:
            logger.info("Fetching %d days of historical data for %s…", days, symbol)
            candles = await client.get_historical_candles(
                ikey, "1d", from_date=date.today() - timedelta(days=days)
            )
            if candles:
                df = candles_to_dataframe(candles)
                logger.info("Fetched %d candles.", len(df))
                return df
    
    raise RuntimeError(
        f"Cannot fetch historical data for {symbol}: Upstox is not configured or no candles returned. "
        "Real market data is required for training."
    )


async def main():
    parser = argparse.ArgumentParser(description="Train XGBoost model for a symbol.")
    parser.add_argument("--symbol", default="STOCKS", help="Symbol or group name")
    parser.add_argument("--days", type=int, default=1000, help="Historical days to use")
    parser.add_argument("--model-name", default=None, help="Output model name")
    parser.add_argument("--output-dir", default="../models", help="Output directory")
    args = parser.parse_args()

    model_name = args.model_name or f"xgb_{args.symbol.lower()}"
    output_dir = Path(__file__).parent.parent / "models"
    output_dir.mkdir(exist_ok=True)

    df = await fetch_or_generate(args.symbol, args.days)

    if len(df) < 200:
        logger.error("Insufficient data (%d rows). Need at least 200.", len(df))
        sys.exit(1)

    logger.info("Training model '%s' on %d rows…", model_name, len(df))

    from app.models.training import train_model
    metrics = train_model(df, model_name=model_name, output_dir=str(output_dir))

    logger.info("=" * 50)
    logger.info("Training complete!")
    logger.info("Accuracy:     %.3f", metrics["accuracy"])
    logger.info("F1 Score:     %.3f", metrics["f1"])
    logger.info("Precision:    %.3f", metrics["precision"])
    logger.info("Recall:       %.3f", metrics["recall"])
    if metrics.get("roc_auc"):
        logger.info("ROC-AUC:      %.3f", metrics["roc_auc"])
    logger.info("Model saved to: %s/%s.pkl", output_dir, model_name)
    logger.info("=" * 50)


if __name__ == "__main__":
    asyncio.run(main())
