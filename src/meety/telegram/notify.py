"""Gửi tin Telegram: biên bản sau họp, tin dài được chia nhỏ.

Luồng xử lý gọi hàm do `minutes_notifier()` trả về khi xong một cuộc họp:

    await process_recording(..., on_done=minutes_notifier())
"""

import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Protocol

from meety.config import Settings, get_settings

if TYPE_CHECKING:
    from telegram import Bot

    from meety.pipeline import ProcessedMeeting

log = logging.getLogger(__name__)

# Telegram nhận tối đa 4096 ký tự mỗi tin
MAX_MESSAGE = 4096


class Sender(Protocol):
    async def send_message(self, chat_id: int, text: str) -> object: ...


def split_message(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    """Chia văn bản thành các tin không quá `limit` ký tự, cắt ở chỗ xuống dòng nếu được."""
    parts: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current.strip():
        parts.append(current)
    return [p for p in parts if p.strip()]


async def send_text(bot: Sender, chat_id: int, text: str) -> None:
    for part in split_message(text):
        await bot.send_message(chat_id=chat_id, text=part)


def minutes_message(meeting: "ProcessedMeeting") -> str:
    return f"{meeting.text()}\n\nMã cuộc họp: {meeting.meeting_id}"


async def send_minutes(
    bot: Sender, chat_ids: Iterable[int], meeting: "ProcessedMeeting"
) -> list[int]:
    """Gửi biên bản tới từng chat; trả các chat đã gửi được.

    Một chat lỗi (bot bị chặn, bị đá khỏi nhóm) không làm hỏng các chat còn lại.
    """
    text = minutes_message(meeting)
    sent = []
    for chat_id in chat_ids:
        try:
            await send_text(bot, chat_id, text)
            sent.append(chat_id)
        except Exception as err:
            log.warning("Không gửi được biên bản tới chat %s: %s", chat_id, type(err).__name__)
    return sent


def bot_token(settings: Settings) -> str | None:
    """Token bot; biến để trống (như trong .env.example) cũng là chưa có."""
    token = settings.telegram_bot_token
    return (token.get_secret_value().strip() or None) if token is not None else None


def minutes_notifier(
    settings: Settings | None = None, make_bot: "Callable[[str], Bot] | None" = None
) -> "Callable[[ProcessedMeeting], Awaitable[None]] | None":
    """Hàm gửi biên bản qua Telegram cho luồng xử lý; None nếu chưa cấu hình bot.

    Gửi lỗi chỉ ghi log: cuộc họp đã được lưu, lỗi mạng không làm hỏng việc xử lý.
    """
    settings = settings or get_settings()
    token = bot_token(settings)
    if token is None or not settings.telegram_chat_ids:
        return None
    chat_ids = list(settings.telegram_chat_ids)

    async def notify(meeting: "ProcessedMeeting") -> None:
        from telegram import Bot

        try:
            async with (make_bot or Bot)(token) as bot:
                sent = await send_minutes(bot, chat_ids, meeting)
            log.info("Đã gửi biên bản %s tới %d chat", meeting.meeting_id, len(sent))
        except Exception as err:  # không ghi chi tiết lỗi: thông báo của httpx có thể chứa token
            log.warning("Không gửi được biên bản %s: %s", meeting.meeting_id, type(err).__name__)

    return notify
