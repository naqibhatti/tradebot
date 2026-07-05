"""Application configuration.

Loads settings from environment / .env file. Secrets (KuCoin keys) are kept
here and never persisted to the database. Runtime-tunable trading parameters
(risk, frequency, weights) live in the database instead, see
``backend.storage.models.SettingsProfile``.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root (folder that contains this backend package's parent).
ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT_DIR / ".env"
DB_PATH = ROOT_DIR / "tradebot.db"
FRONTEND_DIR = ROOT_DIR / "frontend"

# Where trained ML models / artifacts are stored.
DATA_DIR = ROOT_DIR / "data_store"

# KuCoin spot/futures taker fee (0.10%). Shared by the broker (execution) and
# the P&L display so live and realized P&L use the same fee assumption.
TAKER_FEE = 0.001
# Maker (limit / post-only) fee (0.10% on KuCoin spot; often lower/rebated on
# other venues). Used when maker orders are enabled to reduce fee drag.
MAKER_FEE = 0.001


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_prefix="",
        extra="ignore",
        case_sensitive=False,
    )

    # --- KuCoin credentials (live only) ---
    kucoin_api_key: str = Field(default="", alias="KUCOIN_API_KEY")
    kucoin_api_secret: str = Field(default="", alias="KUCOIN_API_SECRET")
    kucoin_api_passphrase: str = Field(default="", alias="KUCOIN_API_PASSPHRASE")

    # --- Trading universe / data ---
    # Stored as a raw comma-separated string (avoids pydantic-settings trying to
    # JSON-decode a list from the env value). Use the ``symbols`` property below.
    symbols_raw: str = Field(default="BTC/USDT,ETH/USDT,SOL/USDT", alias="TRADEBOT_SYMBOLS")
    timeframe: str = Field(default="4h", alias="TRADEBOT_TIMEFRAME")
    loop_interval: int = Field(default=60, alias="TRADEBOT_LOOP_INTERVAL")

    # --- Paper / demo mode ---
    paper_balance: float = Field(default=10_000.0, alias="TRADEBOT_PAPER_BALANCE")
    psx_paper_balance: float = Field(default=1_000_000.0, alias="TRADEBOT_PSX_PAPER_BALANCE")

    # --- Sentiment providers (optional paid keys) ---
    cryptopanic_api_key: str = Field(default="", alias="CRYPTOPANIC_API_KEY")
    lunarcrush_api_key: str = Field(default="", alias="LUNARCRUSH_API_KEY")
    user_agent: str = Field(default="KuCoinTradeBot/1.0", alias="TRADEBOT_USER_AGENT")

    # --- OpenAI (PSX ChatGPT validation) ---
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")

    # --- Alerts (optional) ---
    webhook_url: str = Field(default="", alias="TRADEBOT_WEBHOOK_URL")
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", alias="TELEGRAM_CHAT_ID")
    log_file: str = Field(default="", alias="TRADEBOT_LOG_FILE")

    # --- Server ---
    host: str = Field(default="127.0.0.1", alias="TRADEBOT_HOST")
    port: int = Field(default=8000, alias="TRADEBOT_PORT")

    @property
    def symbols(self) -> List[str]:
        return [s.strip().upper() for s in self.symbols_raw.split(",") if s.strip()]

    @property
    def has_live_credentials(self) -> bool:
        from backend.credentials.kucoin import has_kucoin_credentials

        return has_kucoin_credentials()

    @property
    def database_url(self) -> str:
        return f"sqlite:///{DB_PATH}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def invalidate_settings_cache() -> None:
    get_settings.cache_clear()
