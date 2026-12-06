"""
Application configuration loaded from environment variables.
All secrets are backend-only — never exposed to the frontend.
"""
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

# Always resolve .env relative to this file so it works regardless of cwd
_ENV_FILE = Path(__file__).parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Upstox — read-only market data
    # api_key / api_secret are only needed for OAuth flow; the Analytics token
    # works as a standalone Bearer token so we only require access_token.
    upstox_api_key: str = ""
    upstox_api_secret: str = ""
    upstox_access_token: str = ""
    upstox_redirect_uri: str = "http://localhost:8000/api/auth/callback"

    # Groq AI
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"

    # Database
    database_url: str = "sqlite+aiosqlite:///./trading.db"

    # Application
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # Signal engine defaults
    min_signal_confidence: float = 70.0
    min_opportunity_score: float = 75.0
    min_risk_reward: float = 1.5
    min_calibrated_probability: float = 0.70
    min_expected_net_return: float = 0.0
    max_opportunities_display: int = 5
    api_rate_limit_per_minute: int = 120

    # Market
    market_timezone: str = "Asia/Kolkata"

    # AI analysis interval (seconds)
    groq_analysis_interval: int = 60

    # Model paths
    models_dir: str = "../models"

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",")]

    @property
    def is_upstox_configured(self) -> bool:
        """True if we have at least an access token (Analytics token is sufficient)."""
        return bool(self.upstox_access_token)

    @property
    def is_groq_configured(self) -> bool:
        return bool(self.groq_api_key)

    @property
    def is_gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
