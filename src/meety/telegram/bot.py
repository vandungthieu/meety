"""Bot Telegram của Meety, chạy long polling (không cần địa chỉ công khai).

    uv run meety-telegram

Lệnh trong chat:
- /hoi <câu hỏi>     hỏi về các cuộc họp trước, trả lời kèm trích dẫn đúng giây
- /so <câu hỏi>      hỏi số liệu kinh doanh (Text-to-SQL, chỉ đọc), kèm bảng ngắn
- /hop               các cuộc họp gần đây và mã của chúng
- /bienban <mã>      biên bản một cuộc họp

Bot chứa dữ liệu công ty và mỗi câu hỏi tốn tiền gọi mô hình, nên chỉ trả lời các chat trong
MEETY_TELEGRAM_CHAT_IDS; chat khác nhận lời từ chối kèm mã chat của mình (để thêm vào danh sách).
"""

import asyncio
import contextlib
import html
import logging
import sys
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from telegram import BotCommand, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CommandHandler,
    ContextTypes,
    TypeHandler,
)
from telegram.request import BaseRequest

from meety.agent.llm import LLM
from meety.agent.sql import QueryResult
from meety.config import Settings, get_settings
from meety.memory.agent import MemoryAnswer, cite
from meety.memory.store import MemoryStore
from meety.minutes.writer import Minutes, render_text
from meety.telegram.notify import MAX_MESSAGE, bot_token, send_text

log = logging.getLogger(__name__)

COMMANDS = [
    ("hoi", "Hỏi về các cuộc họp trước (hỏi nối tiếp được)"),
    ("moi", "Bắt đầu cuộc trò chuyện mới"),
    ("so", "Hỏi số liệu kinh doanh"),
    ("hop", "Các cuộc họp gần đây"),
    ("bienban", "Biên bản một cuộc họp: /bienban <mã>"),
]
HELP = """Meety: trợ lý họp của Cà Phê Mây.

/hoi <câu hỏi>: hỏi về các cuộc họp trước
  ví dụ: /hoi Tuần trước chốt nhập bao nhiêu cà phê hạt cho Cầu Giấy?
  rồi hỏi tiếp: /hoi Giá một kg bao nhiêu?
/moi: quên các câu hỏi trước, bắt đầu cuộc trò chuyện mới
/so <câu hỏi>: hỏi số liệu kinh doanh
  ví dụ: /so Doanh thu tuần trước của từng cửa hàng?
/hop: các cuộc họp gần đây
/bienban <mã>: biên bản một cuộc họp (mã lấy từ /hop)"""
REFUSED = (
    "Chat này chưa được phép dùng Meety. Mã chat: {chat_id}. "
    "Người quản trị thêm mã này vào MEETY_TELEGRAM_CHAT_IDS nếu muốn mở."
)
FAILED = "Meety gặp lỗi khi xử lý, bạn thử lại sau."
RECENT_MEETINGS = 10
TABLE_ROWS = 10
TABLE_COLUMNS = 6
CELL_WIDTH = 24


@dataclass
class BotServices:
    """Những thứ bot cần; test thay bằng bản giả."""

    llm: LLM
    store: MemoryStore
    chat_ids: frozenset[int]
    reader_url: str | None = None
    today: date | None = None
    # lưu lịch sử trò chuyện của mỗi chat trong Postgres; None: chỉ nhớ trong bộ nhớ tiến trình
    checkpoint_url: str | None = None
    _sql_agent: Any = field(default=None, repr=False)
    _memory_agent: Any = field(default=None, repr=False)
    _store_ready: bool = field(default=False, repr=False)

    def sql_agent(self):
        if self._sql_agent is None:
            from meety.agent.text_to_sql import TextToSQLAgent

            self._sql_agent = TextToSQLAgent(self.llm, self.reader_url)
        return self._sql_agent

    def memory_agent(self):
        if self._memory_agent is None:
            from meety.memory.agent import MemoryAgent, postgres_checkpointer

            checkpointer = (
                postgres_checkpointer(self.checkpoint_url) if self.checkpoint_url else None
            )
            self._memory_agent = MemoryAgent(self.llm, self.store, checkpointer=checkpointer)
        return self._memory_agent

    def ready_store(self) -> MemoryStore:
        """Kho trí nhớ, tạo bảng ở lần dùng đầu (database mới chưa có bảng nào)."""
        if not self._store_ready:
            self.store.setup()
            self._store_ready = True
        return self.store


def default_services(settings: Settings) -> BotServices:
    from meety.agent.llm import OpenAIChat
    from meety.memory.store import OpenAIEmbedder

    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
    return BotServices(
        llm=OpenAIChat(settings.llm_model, api_key=key),
        store=MemoryStore(settings.database_url, OpenAIEmbedder(api_key=key)),
        chat_ids=frozenset(settings.telegram_chat_ids),
        reader_url=settings.reader_database_url,
        today=settings.today,
        checkpoint_url=settings.database_url,
    )


# --- định dạng câu trả lời ---------------------------------------------------------------


def thread_id(chat_id: int) -> str:
    """Mỗi chat Telegram là một cuộc trò chuyện: hỏi nối tiếp trong cùng chat."""
    return f"tg-{chat_id}"


def format_memory(answer: MemoryAnswer) -> str:
    lines = [answer.answer]
    if answer.citations:
        lines += ["", "Nguồn:"] + [f"- {cite(h)}" for h in answer.citations]
    return "\n".join(lines)


def format_value(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "có" if value else "không"
    # kiểu Việt Nam: chấm ngăn hàng nghìn, phẩy thập phân
    if isinstance(value, int):
        return f"{value:,}".replace(",", ".")
    if isinstance(value, float):
        text = f"{value:,.2f}".translate(str.maketrans(",.", ".,"))
        return text.rstrip("0").rstrip(",")
    text = str(value).replace("\n", " ")
    return text if len(text) <= CELL_WIDTH else text[: CELL_WIDTH - 1] + "…"


def format_table(result: QueryResult) -> str:
    """Bảng chữ ngắn: tối đa TABLE_ROWS dòng, TABLE_COLUMNS cột, số căn phải."""
    columns = result.columns[:TABLE_COLUMNS]
    rows = [[format_value(v) for v in row[:TABLE_COLUMNS]] for row in result.rows[:TABLE_ROWS]]
    numeric = [
        all(isinstance(row[i], int | float) and not isinstance(row[i], bool) for row in result.rows)
        for i in range(len(columns))
    ]
    widths = [max([len(c[:CELL_WIDTH])] + [len(r[i]) for r in rows]) for i, c in enumerate(columns)]

    def line(cells: list[str]) -> str:
        return " | ".join(
            cell.rjust(w) if num else cell.ljust(w)
            for cell, w, num in zip(cells, widths, numeric, strict=True)
        ).rstrip()

    out = [line([c[:CELL_WIDTH] for c in columns]), "-+-".join("-" * w for w in widths)]
    out += [line(r) for r in rows]
    notes = []
    if len(result.rows) > TABLE_ROWS or result.truncated:
        notes.append(f"còn {'nhiều' if result.truncated else len(result.rows) - TABLE_ROWS} dòng")
    if len(result.columns) > TABLE_COLUMNS:
        notes.append(f"còn {len(result.columns) - TABLE_COLUMNS} cột")
    if notes:
        out.append(f"(… {', '.join(notes)})")
    return "\n".join(out)


def format_data(answer: str, result: QueryResult | None) -> str:
    """Câu trả lời số liệu dạng HTML của Telegram: lời đáp, rồi bảng trong khối <pre>."""
    text = html.escape(answer)
    # một ô duy nhất thì lời đáp đã nói đủ
    if result is None or not result.rows or (len(result.rows) == 1 and len(result.columns) == 1):
        return text
    with_table = f"{text}\n\n<pre>{html.escape(format_table(result))}</pre>"
    return with_table if len(with_table) <= MAX_MESSAGE else text


def format_meetings(meetings: list[dict]) -> str:
    if not meetings:
        return "Chưa có cuộc họp nào được lưu."
    lines = ["Các cuộc họp gần đây:"]
    for m in meetings[:RECENT_MEETINGS]:
        note = "" if m["has_minutes"] else ", chưa có biên bản"
        lines.append(f"- {m['held_on']:%d/%m/%Y} · {m['title']} (mã {m['id']}{note})")
    lines += ["", "Xem biên bản: /bienban <mã>"]
    return "\n".join(lines)


# --- bot ---------------------------------------------------------------------------------


def _question(context: ContextTypes.DEFAULT_TYPE) -> str:
    return " ".join(context.args or []).strip()


async def _typing(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    with contextlib.suppress(Exception):  # chỉ là hiệu ứng "đang gõ", lỗi thì bỏ qua
        await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)


def build_application(
    services: BotServices, token: str, request: BaseRequest | None = None
) -> Application:
    """Ứng dụng Telegram với các lệnh của Meety. `request` giả dùng trong test."""
    builder = Application.builder().token(token).post_init(_set_commands)
    if request is not None:
        builder = builder.request(request)
    app = builder.build()

    async def guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Chạy trước mọi lệnh: chat ngoài danh sách thì từ chối và dừng ở đây."""
        chat = update.effective_chat
        if chat is not None and chat.id in services.chat_ids:
            return
        message = update.effective_message
        # chỉ trả lời lệnh, để không làm phiền nhóm lạ lỡ thêm bot vào
        if chat is not None and message is not None and (message.text or "").startswith("/"):
            log.warning("Từ chối chat %s", chat.id)
            await message.reply_text(REFUSED.format(chat_id=chat.id))
        raise ApplicationHandlerStop

    async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(HELP)

    async def hoi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        question = _question(context)
        if not question:
            await update.effective_message.reply_text("Gõ câu hỏi sau lệnh, ví dụ: /hoi ...")
            return
        await _typing(update, context)
        await asyncio.to_thread(services.ready_store)
        agent = await asyncio.to_thread(services.memory_agent)
        thread = thread_id(update.effective_chat.id)
        answer = await asyncio.to_thread(agent.ask, question, services.today, thread)
        await send_text(context.bot, update.effective_chat.id, format_memory(answer))

    async def moi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        agent = await asyncio.to_thread(services.memory_agent)
        await asyncio.to_thread(agent.forget, thread_id(update.effective_chat.id))
        await update.effective_message.reply_text("Đã bắt đầu cuộc trò chuyện mới.")

    async def so(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        question = _question(context)
        if not question:
            await update.effective_message.reply_text("Gõ câu hỏi sau lệnh, ví dụ: /so ...")
            return
        await _typing(update, context)
        answer = await asyncio.to_thread(services.sql_agent().ask, question, services.today)
        await update.effective_message.reply_text(
            format_data(answer.answer, answer.result), parse_mode=ParseMode.HTML
        )

    async def hop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        store = await asyncio.to_thread(services.ready_store)
        meetings = await asyncio.to_thread(store.list_meetings)
        await update.effective_message.reply_text(format_meetings(meetings))

    async def bienban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        meeting_id = _question(context)
        if not meeting_id:
            await update.effective_message.reply_text("Gõ mã cuộc họp: /bienban <mã> (xem /hop).")
            return
        store = await asyncio.to_thread(services.ready_store)
        found = await asyncio.to_thread(store.get_meeting, meeting_id)
        if found is None:
            text = f"Không có cuộc họp mã {meeting_id}. Gõ /hop để xem các mã."
        elif not found["minutes"]:
            text = f"Cuộc họp {found['title']} chưa có biên bản."
        else:
            minutes = Minutes.model_validate(found["minutes"])
            text = render_text(found["title"], found["held_on"], minutes)
        await send_text(context.bot, update.effective_chat.id, text)

    async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        # chỉ ghi loại lỗi: thông báo lỗi mạng của httpx có thể chứa token trong URL
        err = context.error
        log.error("Lỗi khi xử lý tin: %s", type(err).__name__, exc_info=_safe_trace(err))
        if isinstance(update, Update) and update.effective_message is not None:
            with contextlib.suppress(Exception):
                await update.effective_message.reply_text(FAILED)

    app.add_handler(TypeHandler(Update, guard), group=-1)
    app.add_handler(CommandHandler(["start", "help"], help_cmd))
    app.add_handler(CommandHandler("hoi", hoi))
    app.add_handler(CommandHandler("moi", moi))
    app.add_handler(CommandHandler("so", so))
    app.add_handler(CommandHandler("hop", hop))
    app.add_handler(CommandHandler("bienban", bienban))
    app.add_error_handler(on_error)
    return app


def _safe_trace(err: BaseException | None) -> BaseException | None:
    """Lỗi từ code của Meety (database, mô hình) thì in cả vết; lỗi mạng Telegram thì không."""
    from telegram.error import TelegramError

    return None if err is None or isinstance(err, TelegramError) else err


async def _set_commands(app: Application) -> None:
    await app.bot.set_my_commands([BotCommand(name, desc) for name, desc in COMMANDS])


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx ghi mỗi lần gọi kèm URL, mà URL của Telegram chứa token
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings = get_settings()
    token = bot_token(settings)
    if token is None:
        print("Chưa có MEETY_TELEGRAM_BOT_TOKEN trong .env (tạo bot qua @BotFather).")
        return 2
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        print("Chưa có MEETY_OPENAI_API_KEY trong .env: /hoi và /so cần gọi mô hình.")
        return 2
    if not settings.telegram_chat_ids:
        log.warning(
            "MEETY_TELEGRAM_CHAT_IDS trống: bot từ chối mọi chat. Gửi /start cho bot để biết "
            "mã chat, thêm vào .env rồi chạy lại."
        )
    app = build_application(default_services(settings), token)
    log.info(
        "Meety Telegram đang chạy (long polling), %d chat được phép",
        len(settings.telegram_chat_ids),
    )
    # bỏ các tin gửi lúc bot tắt: tránh trả lời dồn (và tốn tiền gọi mô hình) khi bật lại
    app.run_polling(allowed_updates=["message"], drop_pending_updates=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
