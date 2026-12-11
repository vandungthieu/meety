"""Cấu hình đọc từ biến môi trường (tiền tố MEETY_) hoặc file .env."""

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MEETY_", env_file=".env", extra="ignore")

    # user quản trị: tạo bảng, nạp dữ liệu
    # 127.0.0.1 thay cho localhost: trên Windows "localhost" thử IPv6 trước, mỗi lần nối chậm 2 giây
    database_url: str = "postgresql://meety:meety@127.0.0.1:5433/meety"
    # user chỉ đọc schema company: agent chạy câu SQL do model sinh ra bằng user này
    reader_database_url: str = "postgresql://meety_reader:meety_reader@127.0.0.1:5433/meety"

    asr_provider: Literal["openai", "faster-whisper"] = "openai"
    openai_api_key: SecretStr | None = None
    llm_model: str = "gpt-6-luna"
    # cố định "hôm nay" cho demo trên dữ liệu giả (dữ liệu công ty giả dừng ở 15/12/2026)
    today: date | None = None
    telegram_bot_token: SecretStr | None = None
    # chat được phép dùng bot, cách nhau bằng dấu phẩy (nhóm có id âm); để trống thì từ chối hết
    telegram_chat_ids: Annotated[list[int], NoDecode] = []

    asr_model: str = "gpt-4o-transcribe-diarize"
    # mẫu giọng từng người (<tên>.wav, 2–10 giây) để bộ chép lời gắn đúng tên người nói
    voices_dir: Path = Path("data/voices")
    recordings_dir: Path = Path("recordings")
    # profile Chrome của bot Meet (đăng nhập tài khoản Google riêng của bot); không vào git
    meet_profile_dir: Path = Path("data/meet_profile")
    recording_retention_days: int = 7

    @field_validator("telegram_chat_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return [int(part) for part in value.replace(";", ",").split(",") if part.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
