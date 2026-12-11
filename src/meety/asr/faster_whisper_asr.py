"""Chép lời chạy trên máy bằng faster-whisper (miễn phí, không gửi âm thanh ra ngoài).

Cần cài thêm: `uv sync --extra whisper`. Lần chạy đầu tải model về máy
(large-v3 khoảng 3 GB).
"""

import asyncio
from collections.abc import Mapping
from pathlib import Path

from meety.asr.base import Utterance


class FasterWhisperTranscriber:
    def __init__(
        self, model: str = "large-v3", device: str = "auto", compute_type: str = "default"
    ) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "Thiếu thư viện faster-whisper: chạy `uv sync --extra whisper`."
            ) from exc
        self.name = f"faster-whisper-{model}"
        self._model = WhisperModel(model, device=device, compute_type=compute_type)

    def _run(self, path: Path, language: str) -> list[Utterance]:
        segments, _info = self._model.transcribe(str(path), language=language, vad_filter=True)
        return [
            Utterance(speaker=None, start_s=s.start, end_s=s.end, text=s.text.strip())
            for s in segments
        ]

    async def transcribe_file(
        self, path: Path, language: str = "vi", speakers: Mapping[str, Path] | None = None
    ) -> list[Utterance]:
        # faster-whisper không tách người nói: bỏ qua mẫu giọng
        return await asyncio.to_thread(self._run, path, language)
