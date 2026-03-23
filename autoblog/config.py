"""
Centralised configuration loaded from environment variables.

Uses pydantic-settings so every value is validated on startup;
the application will refuse to start if required vars are missing
or have wrong types.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from loguru import logger
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Auto-populated from .env / environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── LLM (OpenAI-compatible: DeepSeek / OpenRouter) ───
    LLM_PROVIDER: str = Field("deepseek", description="'deepseek' or 'openrouter'")
    LLM_API_KEY: str = Field("", description="API key for the chosen LLM provider")
    LLM_BASE_URL: str = Field(
        "https://api.deepseek.com",
        description="Base URL for the OpenAI-compatible API",
    )
    LLM_MODEL: str = Field("deepseek-chat", description="Model identifier")
    LLM_DELAY_SECONDS: float = Field(1.0, description="Pause between LLM calls to respect rate limits")

    # ── Tavily Web Search ────────────────────────────
    TAVILY_API_KEY: str = Field("", description="API key for Tavily search")

    # ── Reddit ───────────────────────────────────────
    REDDIT_CLIENT_ID: str = ""
    REDDIT_CLIENT_SECRET: str = ""
    REDDIT_USER_AGENT: str = "autoblog/1.0"
    REDDIT_SUBREDDITS: str = "all,technology,worldnews,science,artificial"

    # ── Google / Blogger ─────────────────────────────
    BLOGGER_BLOG_ID: str = ""
    GOOGLE_SERVICE_ACCOUNT_JSON: str = "credentials/service_account.json"

    # ── Telegram ─────────────────────────────────────
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""

    # ── Database (PostgreSQL in Docker) ──────────────
    DATABASE_URL: str = "postgresql+asyncpg://n8n:strongpassword@localhost:5432/n8n"

    # ── Pipeline tuning ──────────────────────────────
    TOPICS_PER_RUN: int = 7
    MIN_WORD_COUNT: int = 1500
    MAX_WORD_COUNT: int = 2500
    PIPELINE_RUN_TIME: str = "23:00"          # 24-hr IST
    PUBLISH_START_TIME: str = "08:30"         # IST, next day
    PUBLISH_INTERVAL_MINUTES: int = 120       # gap between scheduled posts
    PUBLISH_MODE: str = "SCHEDULE"            # 'SCHEDULE' or 'NOW'

    # ── Feature toggles ─────────────────────────────
    ENABLE_DEV_TO: bool = True

    # ── Logging ──────────────────────────────────────
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = "logs"

    # ── Helpers ──────────────────────────────────────
    @property
    def subreddit_list(self) -> list[str]:
        """Return subreddits as a clean list."""
        return [s.strip() for s in self.REDDIT_SUBREDDITS.split(",") if s.strip()]

    @property
    def google_creds_path(self) -> Path:
        return Path(self.GOOGLE_SERVICE_ACCOUNT_JSON)


# ── Singleton ────────────────────────────────────────
settings = Settings()


# ── Logging bootstrap ────────────────────────────────
def setup_logging() -> None:
    """Configure loguru sinks (console + rotating file)."""
    log_dir = Path(settings.LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)

    # Remove default stderr handler so we can customise
    logger.remove()

    # Console sink — coloured, human-readable
    logger.add(
        sys.stderr,
        level=settings.LOG_LEVEL.upper(),
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> — "
            "<level>{message}</level>"
        ),
        colorize=True,
    )

    # File sink — JSON, daily rotation, 30-day retention
    logger.add(
        str(log_dir / "autoblog_{time:YYYY-MM-DD}.log"),
        level=settings.LOG_LEVEL.upper(),
        format="{time:YYYY-MM-DDTHH:mm:ss.SSS} | {level} | {name}:{function}:{line} | {message}",
        rotation="00:00",
        retention="30 days",
        compression="zip",
        serialize=True,
    )

    logger.info("Logging initialised (level={})", settings.LOG_LEVEL)
