"""Giao diện chung cho các nhà cung cấp chép lời (OpenAI, faster-whisper...)."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Utterance:
    """Một lượt nói. Thời gian tính bằng giây từ đầu ghi âm."""

    speaker: str | None
    start_s: float
    end_s: float
    text: str


class Transcriber(Protocol):
    """Chép lời một file âm thanh thành các lượt nói.

    `speakers`: tên người họp → file mẫu giọng ngắn. Hệ thống nào tách được người nói
    thì gắn đúng tên; hệ thống khác bỏ qua.
    """

    name: str

    async def transcribe_file(
        self, path: Path, language: str = "vi", speakers: Mapping[str, Path] | None = None
    ) -> list[Utterance]: ...
