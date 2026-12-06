"""
High-level prediction service that combines feature extraction and model inference.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import pandas as pd

from app.indicators.features import get_latest_features
from app.models.xgboost_model import model_registry

logger = logging.getLogger(__name__)


def predict_direction(
    symbol: str,
    df: pd.DataFrame,
    timeframe: str = "1d",
    asset_class: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Given a symbol and its OHLCV DataFrame, extract features and predict direction.

    Returns prediction dict with probabilities, or model_available=False if model missing.
    The caller must handle the model_available=False case — never substitute fake probabilities.
    """
    features = get_latest_features(df)
    if features is None:
        return {
            "up_probability": None,
            "down_probability": None,
            "neutral_probability": None,
            "predicted_direction": "UNKNOWN",
            "model_available": False,
            "model_name": "N/A",
            "reason": "Insufficient data for feature extraction.",
        }

    return model_registry.predict(symbol, features, timeframe=timeframe, asset_class=asset_class)
