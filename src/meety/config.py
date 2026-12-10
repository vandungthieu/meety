"""Cấu hình đọc từ biến môi trường (tiền tố MEETY_) hoặc file .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MEETY_", env_file=".env", extra="ignore")

    # user quản trị: tạo bảng, nạp dữ liệu
    # 127.0.0.1 thay cho localhost: trên Windows "localhost" thử IPv6 trước, mỗi lần nối chậm 2 giây
    database_url: str = "postgresql://meety:meety@127.0.0.1:5433/meety"
    # user chỉ đọc schema company: agent chạy câu SQL do model sinh ra bằng user này
    reader_database_url: str = "postgresql://meety_reader:meety_reader@127.0.0.1:5433/meety"

    asr_provider: Literal["openai", "faster-whisper"] = "openai"
    openai_api_key: SecretStr | None = None
    llm_model: str = "gpt-5.4-mini"
    telegram_bot_token: SecretStr | None = None

    recordings_dir: Path = Path("recordings")
    recording_retention_days: int = 7


@lru_cache
def get_settings() -> Settings:
    return Settings()
