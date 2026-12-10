"""Chép lời bằng API OpenAI (gpt-4o-transcribe, whisper-1...).

Cần cài thêm: `uv sync --extra openai`. API nhận file tối đa 25 MB: lưu ghi âm dạng
mp3 / m4a mono để một cuộc họp 20 phút vẫn dưới giới hạn.
"""

from pathlib import Path

from meety.asr.base import Utterance

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class OpenAITranscriber:
    def __init__(self, model: str = "gpt-4o-transcribe", api_key: str | None = None) -> None:
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise RuntimeError("Thiếu thư viện openai: chạy `uv sync --extra openai`.") from exc
        self.name = f"openai-{model}"
        self._model = model
        self._client = AsyncOpenAI(api_key=api_key)

    async def transcribe_file(self, path: Path, language: str = "vi") -> list[Utterance]:
        size = path.stat().st_size
        if size > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"{path} nặng {size / 1024 / 1024:.1f} MB, quá 25 MB của API: "
                "đổi sang mp3 / m4a mono hoặc cắt nhỏ."
            )
        with path.open("rb") as audio:
            result = await self._client.audio.transcriptions.create(
                model=self._model, file=audio, language=language
            )
        # gpt-4o-transcribe chỉ trả văn bản, không có thời gian và người nói.
        return [Utterance(speaker=None, start_s=0.0, end_s=0.0, text=result.text)]
