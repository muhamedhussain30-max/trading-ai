"""
XGBoost model wrapper for direction prediction.

v1.1: Per-timeframe, per-asset-class model keys.
      A 5-minute model is never silently used for 15-minute predictions.
      A stock model is never silently used for an options model.
      model_available=False is always returned clearly rather than fabricating results.

Training is done via:
  python -m app.training.train --asset stocks --timeframe 5m
  python -m app.training.train --asset indices --timeframe 1d
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import joblib
import numpy as np

from app.config import get_settings
from app.indicators.features import FEATURE_COLUMNS

logger = logging.getLogger(__name__)

LABEL_MAP = {0: "DOWN", 1: "NEUTRAL", 2: "UP"}

# Supported timeframe keys (must match training pipeline)
SUPPORTED_TIMEFRAMES = ["1m","3m","5m","10m","15m","30m","1h","4h","1d"]

# Asset class groupings
ASSET_STOCKS  = "stocks"
ASSET_INDICES = "indices"
ASSET_OPTIONS = "options"


def _no_prediction(model_name: str, reason: str = "model_unavailable") -> Dict[str, Any]:
    """Return a consistent 'no prediction' dict — never fabricates probabilities."""
    return {
        "up_probability":       None,
        "down_probability":     None,
        "neutral_probability":  None,
        "predicted_direction":  "UNKNOWN",
        "model_available":      False,
        "model_name":           model_name,
        "no_prediction_reason": reason,
    }


class XGBoostPredictor:
    """
    Loads one trained XGBoost model file and runs inference.
    Carries its own timeframe and asset_class for runtime validation.
    """

    def __init__(
        self,
        model_path: str,
        timeframe: Optional[str] = None,
        asset_class: Optional[str] = None,
        prediction_horizon: int = 5,
    ) -> None:
        self.model_path         = model_path
        self.timeframe          = timeframe
        self.asset_class        = asset_class
        self.prediction_horizon = prediction_horizon
        self._model             = None
        self._model_available   = False
        self._model_name        = Path(model_path).stem
        self._load()

    def _load(self) -> None:
        try:
            if Path(self.model_path).exists():
                self._model = joblib.load(self.model_path)
                self._model_available = True
                logger.info("Model loaded: %s (tf=%s, ac=%s)", self.model_path, self.timeframe, self.asset_class)
            else:
                logger.debug("Model not found: %s", self.model_path)
        except Exception as e:
            logger.error("Failed to load model %s: %s", self.model_path, e)

    def reload(self) -> None:
        """Reload model from disk (e.g. after new training run)."""
        self._model = None
        self._model_available = False
        self._load()

    @property
    def is_available(self) -> bool:
        return self._model_available

    def predict(self, features: Dict[str, float]) -> Dict[str, Any]:
        if not self._model_available or self._model is None:
            return _no_prediction(self._model_name, "model_file_not_found")

        try:
            x = np.array([[features.get(col, 0.0) for col in FEATURE_COLUMNS]])
            proba = self._model.predict_proba(x)[0]

            n = len(proba)
            if n == 3:
                down_p, neutral_p, up_p = float(proba[0]), float(proba[1]), float(proba[2])
            elif n == 2:
                down_p, up_p = float(proba[0]), float(proba[1])
                neutral_p = 0.0
            else:
                raise ValueError(f"Unexpected class count: {n}")

            predicted = LABEL_MAP.get(int(np.argmax(proba)), "NEUTRAL")
            return {
                "up_probability":       up_p,
                "down_probability":     down_p,
                "neutral_probability":  neutral_p,
                "predicted_direction":  predicted,
                "model_available":      True,
                "model_name":           self._model_name,
                "model_timeframe":      self.timeframe,
                "model_asset_class":    self.asset_class,
                "prediction_horizon":   self.prediction_horizon,
                "no_prediction_reason": None,
            }
        except Exception as e:
            logger.error("Prediction failed for %s: %s", self._model_name, e)
            return _no_prediction(self._model_name, f"inference_error: {e}")


# ---------------------------------------------------------------------------
# Per-Timeframe Model Registry
# ---------------------------------------------------------------------------

class ModelRegistry:
    """
    Manages XGBoost models keyed by (asset_class, timeframe) or specific instrument+timeframe.

    Model filename convention:
        xgb_{asset_class}_{timeframe}.pkl        e.g. xgb_stocks_1d.pkl
        xgb_{asset_class}_{timeframe}.pkl        e.g. xgb_indices_5m.pkl
        xgb_{symbol}_{timeframe}.pkl             e.g. xgb_NIFTY_5m.pkl  (instrument-specific)

    Legacy filenames (pre-v1.1) without timeframe suffix are supported for backwards compat:
        xgb_nifty.pkl → treated as xgb_NIFTY_1d.pkl
        xgb_stocks.pkl → treated as xgb_stocks_1d.pkl
    """

    # Lookup priority: specific_instrument_tf > asset_class_tf > asset_class_1d > legacy
    _LEGACY_FALLBACK_TF = "1d"

    def __init__(self) -> None:
        self._settings = get_settings()
        # key → XGBoostPredictor
        # key format: "{asset_class_or_symbol}_{timeframe}" e.g. "stocks_5m", "NIFTY_1d"
        self._models: Dict[str, XGBoostPredictor] = {}
        self._loaded = False

    def _models_dir(self) -> Path:
        base = Path(self._settings.models_dir)
        if not base.is_absolute():
            base = Path(__file__).parent.parent.parent.parent / "models"
        return base

    def _parse_model_filename(self, stem: str) -> Dict[str, Any]:
        """
        Parse a model filename stem into {group, timeframe, is_legacy}.
        Examples:
          xgb_stocks_5m      → {group: stocks,  tf: 5m,  legacy: False}
          xgb_NIFTY_1d       → {group: NIFTY,   tf: 1d,  legacy: False}
          xgb_indices_15m    → {group: indices, tf: 15m, legacy: False}
          xgb_nifty          → {group: nifty,   tf: 1d,  legacy: True}
          xgb_stocks         → {group: stocks,  tf: 1d,  legacy: True}
        """
        name = stem.lower()
        if not name.startswith("xgb_"):
            return {}
        rest = stem[4:]  # strip "xgb_"

        # Try to match suffix timeframe: _1m _3m _5m _10m _15m _30m _1h _4h _1d _1w
        tf_pattern = r"^(.+?)_(1m|3m|5m|10m|15m|30m|1h|4h|1d|1w)$"
        m = re.match(tf_pattern, rest, re.IGNORECASE)
        if m:
            return {"group": m.group(1), "timeframe": m.group(2).lower(), "legacy": False}

        # Legacy: no timeframe suffix
        return {"group": rest, "timeframe": self._LEGACY_FALLBACK_TF, "legacy": True}

    def load_all(self) -> None:
        """Scan models directory and load every .pkl file."""
        models_dir = self._models_dir()
        if not models_dir.exists():
            logger.warning("Models directory not found: %s", models_dir)
            self._loaded = True
            return

        count = 0
        for f in models_dir.glob("*.pkl"):
            parsed = self._parse_model_filename(f.stem)
            if not parsed:
                continue

            group     = parsed["group"]
            timeframe = parsed["timeframe"]
            legacy    = parsed["legacy"]

            # Detect asset_class from group name
            if group.lower() in (ASSET_STOCKS, ASSET_INDICES, ASSET_OPTIONS):
                asset_class = group.lower()
            else:
                # Instrument-specific model — infer class from registry
                from app.market_data.instruments import registry as instr_reg
                meta = instr_reg.get(group.upper())
                if meta and meta.get("type") == "INDEX":
                    asset_class = ASSET_INDICES
                else:
                    asset_class = ASSET_STOCKS

            # Load metadata if available
            meta_file = f.with_suffix("").with_suffix("").parent / (f.stem + "_metrics.json")
            horizon = 5
            if meta_file.exists():
                try:
                    with open(meta_file) as mf:
                        meta_data = json.load(mf)
                    horizon = meta_data.get("forward_periods", 5)
                except Exception:
                    pass

            registry_key = f"{group}_{timeframe}"
            self._models[registry_key] = XGBoostPredictor(
                str(f), timeframe=timeframe, asset_class=asset_class,
                prediction_horizon=horizon
            )
            if legacy:
                logger.info("Loaded legacy model: %s → key=%s", f.name, registry_key)
            else:
                logger.info("Loaded model: %s → key=%s", f.name, registry_key)
            count += 1

        self._loaded = True
        logger.info("Model registry: loaded %d model(s) from %s", count, models_dir)

    def reload(self, model_key: Optional[str] = None) -> None:
        """
        Hot-reload models after training. If model_key given, reload just that one.
        Otherwise reload all.
        """
        if model_key and model_key in self._models:
            self._models[model_key].reload()
        else:
            self._loaded = False
            self._models.clear()
            self.load_all()

    def register(
        self,
        file_path: str,
        group: str,
        timeframe: str,
        asset_class: str,
        prediction_horizon: int = 5,
    ) -> str:
        """Register a newly trained model without reloading the full directory."""
        registry_key = f"{group}_{timeframe}"
        self._models[registry_key] = XGBoostPredictor(
            file_path, timeframe=timeframe, asset_class=asset_class,
            prediction_horizon=prediction_horizon
        )
        logger.info("Registered new model: key=%s path=%s", registry_key, file_path)
        return registry_key

    def get_predictor(
        self,
        symbol: str,
        timeframe: str,
        asset_class: Optional[str] = None,
    ) -> XGBoostPredictor:
        """
        Return the most appropriate predictor for (symbol, timeframe).
        A model trained for 5m must never be silently used for 15m.
        Priority:
          1. Exact symbol + timeframe key  e.g. "NIFTY_5m"
          2. Asset-class + timeframe key   e.g. "indices_5m"
          3. Generic asset-class 1d key    (only if timeframe=="1d")
          4. Legacy fallback key           (original naming without timeframe)
          5. No-op dummy predictor         (model_available=False)
        """
        if not self._loaded:
            self.load_all()

        sym = symbol.upper()
        tf  = timeframe.lower()

        # Determine asset class if not provided
        if asset_class is None:
            from app.market_data.instruments import registry as instr_reg
            meta = instr_reg.get(sym)
            if meta and meta.get("type") == "INDEX":
                asset_class = ASSET_INDICES
            else:
                asset_class = ASSET_STOCKS

        candidates = [
            f"{sym}_{tf}",                                    # instrument-specific
            f"{asset_class}_{tf}",                            # asset-class specific
            f"{sym.lower()}_{tf}",                            # legacy lowercase
            f"{sym}_{self._LEGACY_FALLBACK_TF}" if tf == self._LEGACY_FALLBACK_TF else None,
            f"{asset_class}_{self._LEGACY_FALLBACK_TF}" if tf == self._LEGACY_FALLBACK_TF else None,
            # Legacy pre-v1.1 names (no timeframe)
            sym.lower(),
            "nifty"      if "NIFTY" in sym     else None,
            "banknifty"  if "BANKNIFTY" in sym else None,
            asset_class,
            "stocks",
            "generic",
        ]

        for c in candidates:
            if c and c in self._models:
                p = self._models[c]
                # Validate timeframe match (warn if falling back to wrong timeframe)
                if p.timeframe and p.timeframe != tf:
                    logger.warning(
                        "Timeframe mismatch for %s/%s: using model trained for %s. "
                        "Train a %s model for accurate predictions.",
                        sym, tf, p.timeframe, tf
                    )
                return p

        logger.debug("No model found for %s/%s — returning unavailable predictor", sym, tf)
        dummy = str(self._models_dir() / f"dummy_{sym}_{tf}.pkl")
        return XGBoostPredictor(dummy, timeframe=tf, asset_class=asset_class)

    def predict(
        self,
        symbol: str,
        features: Dict[str, float],
        timeframe: str = "1d",
        asset_class: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.get_predictor(symbol, timeframe, asset_class).predict(features)

    def list_models(self) -> List[Dict[str, Any]]:
        """Return summary of all loaded models."""
        if not self._loaded:
            self.load_all()
        result = []
        for key, predictor in self._models.items():
            result.append({
                "key": key,
                "timeframe": predictor.timeframe,
                "asset_class": predictor.asset_class,
                "is_available": predictor.is_available,
                "model_name": predictor._model_name,
                "prediction_horizon": predictor.prediction_horizon,
            })
        return result

    def is_available_for(self, symbol: str, timeframe: str, asset_class: Optional[str] = None) -> bool:
        return self.get_predictor(symbol, timeframe, asset_class).is_available


# Module singleton — preserved for backwards compat
model_registry = ModelRegistry()
