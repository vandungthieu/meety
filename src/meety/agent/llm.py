"""Giao diện gọi mô hình ngôn ngữ, để test dùng mô hình giả thay cho API thật."""

import threading
from dataclasses import dataclass
from typing import Protocol

from openai import OpenAI


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str: ...


@dataclass
class Usage:
    """Token đã dùng: `cached` là phần đầu vào OpenAI lấy từ cache (tính giá rẻ hơn)."""

    calls: int = 0
    input: int = 0
    cached: int = 0
    output: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "input": self.input,
            "cached": self.cached,
            "output": self.output,
        }


class OpenAIChat:
    def __init__(self, model: str, api_key: str | None = None) -> None:
        self.name = model
        # chạy song song nhiều luồng dễ gặp giới hạn tốc độ: thử lại nhiều hơn mặc định
        self._client = OpenAI(api_key=api_key, max_retries=6, timeout=120)
        self.usage = Usage()
        self._lock = threading.Lock()

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str:
        kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
        response = self._client.chat.completions.create(
            model=self.name,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            **kwargs,
        )
        self._count(response.usage)
        return response.choices[0].message.content or ""

    def _count(self, usage) -> None:
        if usage is None:
            return
        details = getattr(usage, "prompt_tokens_details", None)
        with self._lock:
            self.usage.calls += 1
            self.usage.input += usage.prompt_tokens or 0
            self.usage.cached += (getattr(details, "cached_tokens", 0) or 0) if details else 0
            self.usage.output += usage.completion_tokens or 0
