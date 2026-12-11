"""Bot Telegram chạy với Telegram giả: một `BaseRequest` ghi lại các lời gọi API và trả lời
như máy chủ Telegram. python-telegram-bot vẫn chạy thật phần đọc lệnh, bộ lọc chat và gửi tin;
không gọi mạng, không gọi OpenAI."""

import asyncio
import json
from datetime import date

import psycopg
import pytest
from telegram import Bot, Update
from telegram.request import BaseRequest

from meety.agent.sql import QueryResult
from meety.agent.text_to_sql import AgentAnswer
from meety.asr.base import Utterance as Segment
from meety.config import Settings
from meety.memory.store import HashEmbedder, MemoryStore, Utterance
from meety.minutes.writer import Minutes
from meety.pipeline import process_recording
from meety.telegram import minutes_notifier, send_minutes, split_message
from meety.telegram.bot import FAILED, BotServices, build_application, format_data

TOKEN = "123:TEST"
ALLOWED, STRANGER, GROUP = 111, 999, -100222
TODAY = date(2026, 12, 15)


class FakeTelegram(BaseRequest):
    """Máy chủ Telegram giả. `blocked`: các chat đã chặn bot (trả lỗi 403)."""

    def __init__(self, blocked: tuple[int, ...] = ()) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.blocked = blocked

    @property
    def read_timeout(self) -> float:
        return 1.0

    async def initialize(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass

    async def do_request(self, url, method, request_data=None, **_):
        name = url.rsplit("/", 1)[-1]
        params = request_data.parameters if request_data else {}
        self.calls.append((name, params))
        if name == "getMe":
            result = {"id": 1, "is_bot": True, "first_name": "Meety", "username": "meety_bot"}
        elif name == "sendMessage":
            if params["chat_id"] in self.blocked:
                body = {"ok": False, "error_code": 403, "description": "Forbidden: blocked"}
                return 403, json.dumps(body).encode()
            result = {
                "message_id": len(self.calls),
                "date": 0,
                "chat": {"id": params["chat_id"], "type": "private"},
                "text": params["text"],
            }
        else:
            result = True
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def sent(self) -> list[dict]:
        return [p for name, p in self.calls if name == "sendMessage"]

    def texts(self) -> list[str]:
        return [p["text"] for p in self.sent()]


class FakeLLM:
    """Trả lời theo lời nhắc hệ thống: biên bản, kế hoạch tìm, câu trả lời trí nhớ."""

    name = "fake"

    def __init__(self) -> None:
        self.calls = 0
        self.plans: list[str] = []

    def complete(self, system, user, *, json_mode=False):
        self.calls += 1
        if "chuẩn bị tìm kiếm" in system:
            self.plans.append(user)
        if "thư ký" in system:
            return json.dumps({
                "decisions": ["Nhập 40 kg cà phê hạt cho Láng Hạ"],
                "topics": [{"title": "Cà phê hạt", "summary": "Láng Hạ nhập 40 kg."}],
                "action_items": [{"task": "Gửi đơn", "owner": "Minh", "due": "17/12/2026"}],
                "to_verify": [],
            })  # fmt: skip
        if "chuẩn bị tìm kiếm" in system:
            return json.dumps({"query": "cà phê hạt Láng Hạ", "date_from": None, "date_to": None})
        return json.dumps({"found": True, "answer": "Láng Hạ nhập 40 kg.", "sources": [1]})


class FakeSQLAgent:
    def __init__(self, answer: AgentAnswer | Exception) -> None:
        self.answer = answer

    def ask(self, question, today=None):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


MINUTES = Minutes.model_validate(json.loads(FakeLLM().complete("thư ký", "")))


@pytest.fixture(scope="module")
def store(test_db_url):
    s = MemoryStore(test_db_url, HashEmbedder())
    s.setup()
    # database test dùng chung với các file test khác: xoá hết cuộc họp để /hop chỉ thấy
    # cuộc họp của file này (test_memory nạp lại m1–m6 ở đầu file của nó)
    with psycopg.connect(test_db_url) as conn:
        conn.execute("DELETE FROM bot.meetings")
    s.add_meeting(
        "tg-1",
        "Họp kho Telegram",
        date(2026, 12, 14),
        [
            Utterance("Lan", 0.0, 3.0, "Chốt nhập 40 kg cà phê hạt cho Láng Hạ."),
            Utterance("Minh", 75.0, 80.0, "Em gửi đơn trước thứ Năm."),
        ],
    )
    s.save_minutes("tg-1", MINUTES.model_dump())
    s.add_meeting("tg-2", "Họp chưa có biên bản", date(2026, 12, 13), [Utterance("Lan", 0, 1, "Ừ")])
    return s


def update(bot: Bot, text: str, chat_id: int = ALLOWED, update_id: int = 1) -> Update:
    command = text.split()[0] if text.startswith("/") else ""
    message = {
        "message_id": update_id,
        "date": 0,
        "chat": {"id": chat_id, "type": "group" if chat_id < 0 else "private"},
        "from": {"id": 7, "is_bot": False, "first_name": "Lan"},
        "text": text,
    }
    if command:
        message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(command)}]
    return Update.de_json({"update_id": update_id, "message": message}, bot)


def chat(services: BotServices, *texts: str, chat_id: int = ALLOWED) -> FakeTelegram:
    """Gửi lần lượt các tin vào bot, trả máy chủ giả để xem bot đã gửi gì."""
    fake = FakeTelegram()
    app = build_application(services, TOKEN, request=fake)

    async def go():
        async with app:
            for i, text in enumerate(texts, start=1):
                await app.process_update(update(app.bot, text, chat_id, i))

    asyncio.run(go())
    return fake


@pytest.fixture
def services(store):
    return BotServices(FakeLLM(), store, frozenset({ALLOWED, GROUP}), today=TODAY)


def test_stranger_is_refused_without_calling_the_model(services):
    fake = chat(services, "/hoi Láng Hạ nhập bao nhiêu?", "/hop", "xin chào", chat_id=STRANGER)
    texts = fake.texts()
    assert len(texts) == 2  # trả lời hai lệnh, im lặng với tin thường
    assert all("chưa được phép" in t and str(STRANGER) in t for t in texts)
    assert services.llm.calls == 0


def test_hoi_answers_with_citation(services):
    fake = chat(services, "/hoi Láng Hạ nhập bao nhiêu cà phê hạt?")
    (text,) = fake.texts()
    assert text.startswith("Láng Hạ nhập 40 kg.")
    # đoạn số 1 tìm được; database test có thể có cuộc họp khác cùng nội dung
    assert "\n\nNguồn:\n- " in text and "(14/12) lúc 00:00" in text
    assert ("sendChatAction", {"chat_id": ALLOWED, "action": "typing"}) in fake.calls


def test_commands_need_an_argument(services):
    fake = chat(services, "/hoi", "/so", "/bienban")
    assert all("Gõ" in t for t in fake.texts()) and len(fake.texts()) == 3
    assert services.llm.calls == 0


def test_group_command_with_bot_name(services):
    fake = chat(services, "/hop@meety_bot", chat_id=GROUP)
    assert "Họp kho Telegram" in fake.texts()[0]


def test_hop_and_bienban(services):
    fake = chat(services, "/hop", "/bienban tg-1", "/bienban tg-2", "/bienban khong-co")
    listing, minutes, no_minutes, missing = fake.texts()
    assert "14/12/2026 · Họp kho Telegram (mã tg-1)" in listing
    assert "(mã tg-2, chưa có biên bản)" in listing
    assert listing.index("tg-1") < listing.index("tg-2")  # mới nhất trước
    assert minutes.startswith("BIÊN BẢN: Họp kho Telegram (14/12/2026)")
    assert "- Gửi đơn — Minh, hạn 17/12/2026" in minutes
    assert "chưa có biên bản" in no_minutes
    assert "Không có cuộc họp mã khong-co" in missing


def test_so_sends_answer_and_table(services):
    result = QueryResult(
        ["cửa hàng", "doanh thu"], [("Láng Hạ", 12500000), ("<Cầu Giấy>", 9.5)], False
    )
    services._sql_agent = FakeSQLAgent(
        AgentAnswer("q", "Láng Hạ cao nhất & hơn Cầu Giấy.", "SELECT 1", result, None, 1)
    )
    fake = chat(services, "/so Doanh thu tuần trước?")
    (sent,) = fake.sent()
    assert sent["parse_mode"] == "HTML"
    assert sent["text"].startswith("Láng Hạ cao nhất &amp; hơn Cầu Giấy.\n\n<pre>")
    assert "12.500.000" in sent["text"] and "&lt;Cầu Giấy&gt;" in sent["text"]
    assert "9,5" in sent["text"]


def test_error_reply_hides_details(services):
    services._sql_agent = FakeSQLAgent(RuntimeError("postgresql://meety:secret@db"))
    fake = chat(services, "/so Doanh thu?")
    assert fake.texts() == [FAILED]


def test_format_data_skips_single_cell_and_marks_cut_rows():
    one = QueryResult(["tổng"], [(5,)], False)
    assert format_data("Tổng là 5.", one) == "Tổng là 5."
    many = QueryResult(["n"], [(i,) for i in range(15)], False)
    assert "còn 5 dòng" in format_data("Có 15 dòng.", many)
    assert format_data("Không có.", None) == "Không có."


def test_split_message():
    text = "\n".join(f"dòng {i} " + "x" * 50 for i in range(200))
    parts = split_message(text, limit=500)
    assert all(len(p) <= 500 for p in parts)
    assert "\n".join(parts) == text
    assert split_message("a" * 1200, limit=500) == ["a" * 500, "a" * 500, "a" * 200]
    assert split_message("") == []


def test_chat_ids_from_env(monkeypatch):
    monkeypatch.setenv("MEETY_TELEGRAM_CHAT_IDS", " 111, -100222 ")
    assert Settings(_env_file=None).telegram_chat_ids == [111, -100222]
    monkeypatch.setenv("MEETY_TELEGRAM_CHAT_IDS", "")
    assert Settings(_env_file=None).telegram_chat_ids == []


def test_notifier_needs_token_and_chats():
    assert minutes_notifier(Settings(_env_file=None, telegram_chat_ids=[1])) is None
    assert minutes_notifier(Settings(_env_file=None, telegram_bot_token=TOKEN)) is None
    empty = Settings(_env_file=None, telegram_bot_token="", telegram_chat_ids=[1])
    assert minutes_notifier(empty) is None


def test_send_minutes_skips_blocked_chat(store):
    from meety.pipeline import ProcessedMeeting

    meeting = ProcessedMeeting("tg-1", "Họp kho Telegram", date(2026, 12, 14), [], MINUTES)
    fake = FakeTelegram(blocked=(222,))

    async def go():
        async with Bot(TOKEN, request=fake) as bot:
            return await send_minutes(bot, [111, 222, 333], meeting)

    assert asyncio.run(go()) == [111, 333]
    assert [p["chat_id"] for p in fake.sent()] == [111, 222, 333]
    assert fake.texts()[0].endswith("Mã cuộc họp: tg-1")


class FakeTranscriber:
    name = "fake"

    async def transcribe_file(self, path, language="vi", speakers=None):
        return [Segment("Lan", 0.0, 3.0, "Chốt nhập 40 kg cà phê hạt cho Láng Hạ.")]


def test_pipeline_sends_minutes_when_done(store, tmp_path):
    fake = FakeTelegram()
    settings = Settings(
        _env_file=None, telegram_bot_token=TOKEN, telegram_chat_ids=[ALLOWED, GROUP]
    )
    notify = minutes_notifier(settings, make_bot=lambda token: Bot(token, request=fake))
    audio = tmp_path / "hop.wav"
    audio.write_bytes(b"RIFF")
    result = asyncio.run(
        process_recording(
            audio,
            title="Họp gửi Telegram",
            held_on=date(2026, 12, 14),
            transcriber=FakeTranscriber(),
            llm=FakeLLM(),
            store=store,
            meeting_id="tg-pipeline",
            on_done=notify,
        )
    )
    assert [p["chat_id"] for p in fake.sent()] == [ALLOWED, GROUP]
    assert fake.texts()[0] == f"{result.text()}\n\nMã cuộc họp: tg-pipeline"


def test_failed_notify_does_not_break_pipeline(store, tmp_path):
    class Broken(BaseRequest):
        read_timeout = 1.0

        async def initialize(self):
            pass

        async def shutdown(self):
            pass

        async def do_request(self, *args, **kwargs):
            raise OSError("mạng lỗi")

    settings = Settings(_env_file=None, telegram_bot_token=TOKEN, telegram_chat_ids=[ALLOWED])
    notify = minutes_notifier(settings, make_bot=lambda token: Bot(token, request=Broken()))
    audio = tmp_path / "hop.wav"
    audio.write_bytes(b"RIFF")
    result = asyncio.run(
        process_recording(
            audio,
            title="Họp mạng lỗi",
            held_on=date(2026, 12, 14),
            transcriber=FakeTranscriber(),
            llm=FakeLLM(),
            store=store,
            meeting_id="tg-broken",
            on_done=notify,
        )
    )
    assert result.meeting_id == "tg-broken"
    assert store.get_meeting("tg-broken")["minutes"]


def test_hoi_follow_up_remembers_chat_and_moi_forgets(services):
    chat(services, "/hoi Láng Hạ nhập bao nhiêu cà phê hạt?", "/hoi Giá bao nhiêu?")
    assert "Người dùng: Láng Hạ nhập bao nhiêu cà phê hạt?" in services.llm.plans[1]
    chat(services, "/hoi Giá bao nhiêu?", chat_id=GROUP)  # chat khác: không thấy lịch sử
    assert "Lịch sử" not in services.llm.plans[2]
    fake = chat(services, "/moi", "/hoi Giá bao nhiêu?")
    assert fake.texts()[0] == "Đã bắt đầu cuộc trò chuyện mới."
    assert "Lịch sử" not in services.llm.plans[3]
