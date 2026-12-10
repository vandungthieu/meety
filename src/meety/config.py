"""Cấu hình đọc từ biến môi trường (tiền tố MEETY_) hoặc file .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MEETY_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://meety:meety@localhost:5432/meety"

    asr_provider: Literal["openai", "faster-whisper"] = "openai"
    openai_api_key: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None

    recordings_dir: Path = Path("recordings")
    recording_retention_days: int = 7


@lru_cache
def get_settings() -> Settings:
    return Settings()
