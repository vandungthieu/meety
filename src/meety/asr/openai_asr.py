"""Chép lời bằng API OpenAI.

- `gpt-4o-transcribe-diarize`: tách người nói. Đưa mẫu giọng (2–10 giây, tối đa 4 người)
  thì lượt nói được gắn đúng tên; không có mẫu thì gắn nhãn A, B, C...
- `gpt-4o-transcribe`, `gpt-transcribe`: chỉ trả văn bản, không có thời gian và người nói.

API nhận file tối đa 25 MB: lưu ghi âm dạng mp3 / m4a mono để một cuộc họp 20 phút
vẫn dưới giới hạn.
"""

import base64
import mimetypes
from collections.abc import Mapping
from pathlib import Path

from openai import AsyncOpenAI

from meety.asr.base import Utterance

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_KNOWN_SPEAKERS = 4


def data_url(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "audio/wav"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


class OpenAITranscriber:
    def __init__(
        self, model: str = "gpt-4o-transcribe-diarize", api_key: str | None = None
    ) -> None:
        self.name = f"openai-{model}"
        self._model = model
        self._diarize = "diarize" in model
        self._client = AsyncOpenAI(api_key=api_key, max_retries=6, timeout=600)

    async def transcribe_file(
        self, path: Path, language: str = "vi", speakers: Mapping[str, Path] | None = None
    ) -> list[Utterance]:
        size = path.stat().st_size
        if size > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"{path} nặng {size / 1024 / 1024:.1f} MB, quá 25 MB của API: "
                "đổi sang mp3 / m4a mono hoặc cắt nhỏ."
            )
        if not self._diarize:
            with path.open("rb") as audio:
                result = await self._client.audio.transcriptions.create(
                    model=self._model, file=audio, language=language
                )
            return [Utterance(speaker=None, start_s=0.0, end_s=0.0, text=result.text)]

        extra = {}
        if speakers:
            if len(speakers) > MAX_KNOWN_SPEAKERS:
                raise ValueError(
                    f"API chỉ nhận mẫu giọng của tối đa {MAX_KNOWN_SPEAKERS} người, "
                    f"đang có {len(speakers)}."
                )
            extra = {
                "known_speaker_names": list(speakers),
                "known_speaker_references": [data_url(p) for p in speakers.values()],
            }
        with path.open("rb") as audio:
            result = await self._client.audio.transcriptions.create(
                model=self._model,
                file=audio,
                language=language,
                response_format="diarized_json",
                chunking_strategy="auto",
                **extra,
            )
        return [
            Utterance(speaker=s.speaker, start_s=s.start, end_s=s.end, text=s.text.strip())
            for s in result.segments
            if s.text.strip()
        ]
