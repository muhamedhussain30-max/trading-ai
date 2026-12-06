"""
Groq AI integration — explanation and interpretation layer only.

RULES (enforced in system prompt and code):
  • Groq does NOT set prices, indicators, or probabilities.
  • Groq does NOT place, modify, or cancel orders.
  • Groq receives already-calculated structured data and explains it.
  • If Groq is unavailable, the core system continues working normally.
  • Only the AI explanation panel is marked as unavailable.
"""
from __future__ import annotations

import json
import logging
import re
import asyncio
from typing import Any, Dict, List, Optional
import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# System prompt — strict instructions to Groq
# ---------------------------------------------------------------------------

GROQ_SYSTEM_PROMPT = """You are a financial market analysis assistant for Indian markets.

ABSOLUTE RULES:
1. You do NOT execute trades.
2. You do NOT place orders.
3. You do NOT modify orders.
4. You do NOT cancel orders.
5. You do NOT interact with broker order APIs.
6. You do NOT invent prices, indicators, volume, open interest, news, or events.
7. You do NOT override numerical calculations provided to you.
8. You NEVER claim signals are guaranteed to be profitable.
9. You NEVER claim 100% accuracy.

YOUR ROLE:
- Interpret the structured market data snapshot provided by the application.
- Explain what the indicators and model signal mean in plain language.
- Highlight supporting evidence AND the main risks.
- When evidence is weak or conflicting, state clearly that NO TRADE is preferred.

OUTPUT FORMAT:
Return ONLY valid JSON in this exact schema:
{
  "signal": "<BUY|SELL|HOLD|NO_TRADE>",
  "summary": "<one paragraph plain language summary>",
  "reasons": ["<reason 1>", "<reason 2>", ...],
  "risks": ["<risk 1>", "<risk 2>", ...],
  "invalidation": "<plain language invalidation condition>"
}

Do not include markdown, code fences, or any text outside the JSON object.
"""

GROQ_USER_TEMPLATE = """
Analyse this market data snapshot and return your JSON response.

{snapshot_json}

Remember: interpret the data only. Do not invent values. Return only valid JSON.
"""


class GroqAnalyzer:
    """
    Sends structured market snapshots to Groq and returns parsed JSON responses.
    Falls back gracefully when Groq is unavailable.
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client = None

    def _get_client(self):
        if self._client is None:
            if not self._settings.is_groq_configured:
                return None
            try:
                from groq import Groq
                self._client = Groq(api_key=self._settings.groq_api_key)
            except ImportError:
                logger.warning("groq package not installed.")
                return None
        return self._client
    def build_snapshot(self, signal_result: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract a compact, structured snapshot from a signal result.
        Only sends the data Groq needs — not entire historical datasets.
        """
        ind = signal_result.get("indicators") or {}
        ml = signal_result.get("ml_prediction") or {}
        rl = signal_result.get("risk_levels") or {}

        snapshot = {
            "symbol": signal_result.get("symbol"),
            "instrument_type": signal_result.get("instrument_type"),
            "timeframe": signal_result.get("timeframe"),
            "signal": signal_result.get("signal"),
            "confidence": signal_result.get("confidence"),
            "opportunity_score": signal_result.get("opportunity_score"),
            "trend": signal_result.get("trend"),
            "market_regime": signal_result.get("regime"),
            "price": ind.get("ltp"),
            "rsi": ind.get("rsi"),
            "ema9": ind.get("ema9"),
            "ema21": ind.get("ema21"),
            "sma50": ind.get("sma50"),
            "macd_histogram": ind.get("macd_histogram"),
            "adx": ind.get("adx"),
            "volume_ratio": ind.get("volume_ratio"),
            "volatility": ind.get("volatility"),
            "xgboost_up_probability": ml.get("up_probability"),
            "xgboost_down_probability": ml.get("down_probability"),
            "xgboost_neutral_probability": ml.get("neutral_probability"),
            "model_available": ml.get("model_available", False),
            "entry": rl.get("entry"),
            "stop_loss": rl.get("stop_loss"),
            "target1": rl.get("target1"),
            "target2": rl.get("target2"),
            "risk_reward": rl.get("risk_reward_ratio"),
        }

        # Add option fields if present
        if signal_result.get("option_type"):
            snapshot.update({
                "option_type": signal_result.get("option_type"),
                "strike": signal_result.get("strike"),
                "expiry": signal_result.get("expiry"),
                "underlying_signal": signal_result.get("underlying_signal"),
            })

        # Remove None values to keep payload compact
        return {k: v for k, v in snapshot.items() if v is not None}

    async def analyse(
        self,
        signal_result: Dict[str, Any],
        reasons: Optional[List[str]] = None,
        risks: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Send the signal snapshot to Gemini or Groq and return a structured explanation.
        """
        self._settings = get_settings()

        snapshot = self.build_snapshot(signal_result)

        # Include pre-calculated reasons/risks so Groq doesn't duplicate logic
        if reasons:
            snapshot["calculated_reasons"] = reasons[:6]
        if risks:
            snapshot["calculated_risks"] = risks[:4]

        prompt = GROQ_USER_TEMPLATE.format(snapshot_json=json.dumps(snapshot, indent=2))

        if self._settings.gemini_api_key:
            try:
                async with httpx.AsyncClient(timeout=12) as client:
                    response = await client.post(
                        "https://generativelanguage.googleapis.com/v1beta/interactions",
                        headers={
                            "x-goog-api-key": self._settings.gemini_api_key,
                            # Required for the May 2026 Interactions API schema revision
                            # which restructured steps/outputs and added mid-flight steering.
                            "Api-Revision": "2026-05-20",
                        },
                        json={
                            "model": self._settings.gemini_model,
                            "system_instruction": GROQ_SYSTEM_PROMPT,
                            "input": prompt,
                            "generation_config": {"max_output_tokens": 800},
                        },
                    )
                    response.raise_for_status()
                steps = response.json().get("steps", [])
                raw = "\n".join(
                    part["text"] for step in steps if step.get("type") == "model_output"
                    for part in step.get("content", []) if part.get("type") == "text" and part.get("text")
                ).strip()
                parsed = self._parse_response(raw, signal_result)
                if raw and self._valid_explanation(parsed, snapshot):
                    return {**parsed, "ai_available": True, "ai_provider": "Gemini", "fallback_message": None}
            except Exception as e:
                logger.warning("Gemini analysis failed (%s)", type(e).__name__)

        client = self._get_client()
        if client is None:
            return self._fallback(signal_result, reasons, risks)

        try:
            # Some Groq models have different max_token limits — try with 800, fall back to 512
            for max_tok in (800, 512, 256):
                try:
                    response = await asyncio.wait_for(asyncio.to_thread(
                        client.chat.completions.create,
                        model=self._settings.groq_model,
                        messages=[{"role": "system", "content": GROQ_SYSTEM_PROMPT},
                                  {"role": "user", "content": prompt}],
                        temperature=0.1, max_tokens=max_tok,
                    ), timeout=12)
                    break
                except Exception as token_err:
                    if "max_tokens" in str(token_err) and max_tok > 256:
                        logger.debug("max_tokens=%d failed, retrying with less", max_tok)
                        continue
                    raise
            raw = response.choices[0].message.content.strip()
            parsed = self._parse_response(raw, signal_result)
            if not self._valid_explanation(parsed, snapshot):
                return self._fallback(signal_result, reasons, risks)
            return {**parsed, "ai_available": True, "ai_provider": "Groq", "fallback_message": None}

        except Exception as e:
            logger.warning("Groq analysis failed: %s", e)
            return self._fallback(signal_result, reasons, risks)

    @staticmethod
    def _valid_explanation(value: Dict[str, Any], snapshot: Dict[str, Any]) -> bool:
        if (value.get("signal") not in ("BUY", "SELL", "HOLD", "NO_TRADE")
                or not isinstance(value.get("summary"), str)
                or not isinstance(value.get("invalidation"), str)
                or not all(isinstance(value.get(k), list) and all(isinstance(x, str) for x in value[k])
                           for k in ("reasons", "risks"))):
            return False
        allowed = {round(float(n), 6) for n in snapshot.values()
                   if isinstance(n, (int, float)) and not isinstance(n, bool)}
        text = " ".join([value["summary"], value["invalidation"], *value["reasons"], *value["risks"]])
        for raw_number in re.findall(r"(?<![A-Za-z])[-+]?\d+(?:,\d{3})*(?:\.\d+)?%?", text):
            number = float(raw_number.replace(",", "").rstrip("%"))
            if round(number, 6) not in allowed:
                return False
        return value.get("signal") == snapshot.get("signal")

    def _parse_response(self, raw: str, signal_result: Dict) -> Dict[str, Any]:
        """
        Parse Groq's JSON response.
        Falls back gracefully on malformed JSON.
        """
        # Strip any accidental markdown fences
        raw = re.sub(r"```json?\s*", "", raw)
        raw = re.sub(r"```", "", raw).strip()

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            # Try to extract JSON from the response
            match = re.search(r'\{.*\}', raw, re.DOTALL)
            if match:
                try:
                    parsed = json.loads(match.group())
                except Exception:
                    return self._fallback(signal_result, [], [])
            else:
                return self._fallback(signal_result, [], [])

        # Validate required fields
        required = ("signal", "summary", "reasons", "risks", "invalidation")
        for field in required:
            if field not in parsed:
                parsed[field] = self._default_field(field, signal_result)

        # Ensure signal is valid
        if parsed.get("signal") not in ("BUY", "SELL", "HOLD", "NO_TRADE"):
            parsed["signal"] = signal_result.get("signal", "NO_TRADE")

        return parsed

    def _default_field(self, field: str, signal_result: Dict) -> Any:
        defaults = {
            "signal": signal_result.get("signal", "NO_TRADE"),
            "summary": "AI summary is temporarily unavailable.",
            "reasons": signal_result.get("reasons", []),
            "risks": signal_result.get("risks", []),
            "invalidation": signal_result.get("invalidation", "Not determined."),
        }
        return defaults.get(field, "")

    def _fallback(
        self,
        signal_result: Dict,
        reasons: Optional[List[str]],
        risks: Optional[List[str]],
    ) -> Dict[str, Any]:
        """
        Core system fallback when Groq is unavailable.
        All quantitative data is still available; only AI explanation is missing.
        """
        return {
            "signal": signal_result.get("signal", "NO_TRADE"),
            "summary": "AI explanation temporarily unavailable. Core quantitative analysis is still available.",
            "reasons": reasons or signal_result.get("reasons", []),
            "risks": risks or signal_result.get("risks", []),
            "invalidation": signal_result.get("invalidation", "Not determined."),
            "ai_available": False,
            "fallback_message": (
                "AI explanation temporarily unavailable. "
                "Core quantitative analysis (indicators, XGBoost, regime, risk levels) is still active."
            ),
        }


# Singleton
groq_analyzer = GroqAnalyzer()
