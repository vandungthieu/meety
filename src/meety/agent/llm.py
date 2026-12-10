"""Giao diện gọi mô hình ngôn ngữ, để test dùng mô hình giả thay cho API thật."""

from typing import Protocol

from openai import OpenAI


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str: ...


class OpenAIChat:
    def __init__(self, model: str, api_key: str | None = None) -> None:
        self.name = model
        # chạy song song nhiều luồng dễ gặp giới hạn tốc độ: thử lại nhiều hơn mặc định
        self._client = OpenAI(api_key=api_key, max_retries=6, timeout=120)

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str:
        kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
        response = self._client.chat.completions.create(
            model=self.name,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            **kwargs,
        )
        return response.choices[0].message.content or ""
