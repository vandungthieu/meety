import asyncio
import json
import unicodedata
import wave
from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient

from meety.api.app import Services, create_app
from meety.asr.base import Utterance as Segment
from meety.glossary import Term, fix_terms
from meety.memory.store import HashEmbedder, MemoryStore
from meety.pipeline import merge_turns, process_recording, safe_name, voice_samples

TERMS = [Term("Láng Hạ"), Term("Hoàn Kiếm"), Term("Cầu Giấy"), Term("Bánh mì que", proper=False)]


@pytest.mark.parametrize(
    ("heard", "fixed"),
    [
        ("Vậy lãng hạ bốn mươi kg", "Vậy Láng Hạ bốn mươi kg"),
        ("Kho hoàng kiếm chứa được", "Kho Hoàn Kiếm chứa được"),
        ("Cầu giấy, ba mươi kg", "Cầu Giấy, ba mươi kg"),
        ("mua hai tặng một bánh mì qué", "mua hai tặng một bánh mì que"),
        # tên ngắn (dưới 8 chữ cái) chỉ sửa khi bỏ dấu giống hệt, lệch một chữ thì không
        ("long hạ giá", "long hạ giá"),
        # hai âm tiết cách nhau bằng dấu câu thì không phải một tên
        ("Lãng, hạ giá", "Lãng, hạ giá"),
    ],
)
def test_fix_terms(heard, fixed):
    assert fix_terms(heard, TERMS) == fixed


@pytest.mark.parametrize(
    "sentence",
    [
        # từ thường giống tên cửa hàng hoặc tên món khi bỏ dấu: không được sửa
        "nhu cầu giảm mạnh tuần này",
        "khách yêu cầu giảm giá",
        "câu giải thích này",
        "lô cà phê đến hôm qua",
        "cà phê để lâu bị mất mùi",
        "cà phê đều ngon",
        "bánh mì quá đắt",
    ],
)
def test_fix_terms_leaves_ordinary_words(sentence):
    terms = TERMS + [Term("Cà phê đen", proper=False)]
    assert fix_terms(sentence, terms) == sentence


def test_fix_terms_tone_only_for_dishes_and_nfd_input():
    assert fix_terms("trà đáo ngon", [Term("Trà đào", proper=False)]) == "trà đào ngon"
    assert fix_terms(unicodedata.normalize("NFD", "lãng hạ"), TERMS) == "Láng Hạ"


def test_fix_terms_leaves_people_names_out():
    # "Gia Hân" bỏ dấu trùng "gia hạn": tên người không có trong danh sách
    assert fix_terms("gia hạn thêm một tuần", TERMS) == "gia hạn thêm một tuần"


def test_merge_turns_joins_same_speaker_and_keeps_order():
    segments = [
        Segment("Lan", 0.0, 2.0, "Chào mọi người,"),
        Segment("Lan", 2.3, 4.0, "bắt đầu họp nhé."),
        Segment("Minh", 4.2, 6.0, "Dạ."),
        Segment("Lan", 9.0, 10.0, "Tiếp."),
        Segment(None, 10.2, 11.0, "  "),
        Segment(None, 11.0, 12.0, "Ai đó nói."),
    ]
    turns = merge_turns(segments)
    assert [(t.speaker, t.text) for t in turns] == [
        ("Lan", "Chào mọi người, bắt đầu họp nhé."),
        ("Minh", "Dạ."),
        ("Lan", "Tiếp."),
        ("Không rõ", "Ai đó nói."),
    ]
    assert (turns[0].start_s, turns[0].end_s) == (0.0, 4.0)


def silent_wav(path, seconds=1.0):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\x00\x00" * int(16000 * seconds))


def test_voice_samples(tmp_path):
    for name in ["Lan", "Minh", "Nam", "Phương", "Thu Hà"]:
        silent_wav(tmp_path / f"{name}.wav")
    assert set(voice_samples(tmp_path, ["Lan", "Minh"])) == {"Lan", "Minh"}
    # tên gửi lên ở dạng tổ hợp (NFD) vẫn khớp file
    assert set(voice_samples(tmp_path, [unicodedata.normalize("NFD", "Phương")])) == {"Phương"}
    with pytest.raises(ValueError, match="Bảo"):
        voice_samples(tmp_path, ["Lan", "Bảo"])
    with pytest.raises(ValueError, match="tối đa 4"):
        voice_samples(tmp_path, ["Lan", "Minh", "Nam", "Phương", "Thu Hà"])
    # không nêu tên, có hơn 4 mẫu giọng: không dùng mẫu nào (gắn nhãn A, B...)
    assert voice_samples(tmp_path) == {}
    assert voice_samples(tmp_path / "chưa-có") == {}


def test_safe_name():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("Họp tuần 1.wav") == "Họp_tuần_1.wav"


class FakeTranscriber:
    name = "fake"

    def __init__(self):
        self.calls = []

    async def transcribe_file(self, path, language="vi", speakers=None):
        self.calls.append((path, dict(speakers or {})))
        return [
            Segment("Lan", 0.0, 3.0, "Chốt nhập 40 kg cà phê hạt cho lãng hạ."),
            Segment("Minh", 3.5, 6.0, "Em gửi đơn trước thứ Năm."),
        ]


class FakeLLM:
    """Trả biên bản cho lời gọi viết biên bản, kế hoạch / câu trả lời cho trí nhớ."""

    name = "fake"

    def complete(self, system, user, *, json_mode=False):
        if "thư ký" in system:
            return json.dumps({
                "decisions": ["Nhập 40 kg cà phê hạt cho Láng Hạ"],
                "topics": [{"title": "Cà phê hạt", "summary": "Láng Hạ nhập 40 kg."}],
                "action_items": [{"task": "Gửi đơn", "owner": "Minh", "due": "17/12/2026"}],
                "to_verify": [],
            })  # fmt: skip
        if "chuẩn bị tìm kiếm" in system:
            if hasattr(self, "plans"):
                self.plans.append(user)
            return json.dumps({"query": "cà phê hạt Láng Hạ", "date_from": None, "date_to": None})
        return json.dumps({"found": True, "answer": "Láng Hạ nhập 40 kg.", "sources": [1]})


@pytest.fixture
def store(test_db_url):
    s = MemoryStore(test_db_url, HashEmbedder())
    s.setup()
    return s


def test_process_recording(store, tmp_path):
    audio = tmp_path / "hop.wav"
    silent_wav(audio)
    steps = []
    result = asyncio.run(
        process_recording(
            audio,
            title="Họp thử",
            held_on=date(2026, 12, 14),
            transcriber=FakeTranscriber(),
            llm=FakeLLM(),
            store=store,
            terms=TERMS,
            meeting_id="t-pipeline",
            on_step=steps.append,
        )
    )
    assert steps == ["transcribing", "writing", "indexing"]
    assert result.utterances[0].text.endswith("cho Láng Hạ.")
    saved = store.get_meeting("t-pipeline")
    assert saved["minutes"]["action_items"][0]["owner"] == "Minh"
    assert saved["audio_path"] == str(audio)
    assert [u.speaker for u in saved["utterances"]] == ["Lan", "Minh"]
    assert any(m["id"] == "t-pipeline" and m["has_minutes"] for m in store.list_meetings())


def test_api_upload_then_read_and_ask(store, tmp_path):
    voices = tmp_path / "voices"
    voices.mkdir()
    for name in ["Lan", "Minh"]:
        silent_wav(voices / f"{name}.wav")
    transcriber = FakeTranscriber()
    services = Services(
        transcriber=transcriber,
        llm=FakeLLM(),
        store=store,
        voices_dir=voices,
        recordings_dir=tmp_path / "recordings",
        today=date(2026, 12, 15),
        terms=TERMS,
    )
    client = TestClient(create_app(services))

    assert client.get("/voices").json() == ["Lan", "Minh"]
    assert "Meety" in client.get("/").text

    bad = client.post(
        "/meetings",
        files={"file": ("a.wav", b"RIFF", "audio/wav")},
        data={"title": "x", "held_on": "2026-12-14", "participants": "Lan,Bảo"},
    )
    assert bad.status_code == 400

    audio = tmp_path / "hop.wav"
    silent_wav(audio)
    with audio.open("rb") as f:
        response = client.post(
            "/meetings",
            files={"file": ("hop tuần.wav", f, "audio/wav")},
            data={"title": "Họp qua API", "held_on": "2026-12-14", "participants": "Lan, Minh"},
        )
    assert response.status_code == 202
    job = client.get(f"/jobs/{response.json()['id']}").json()
    assert job["status"] == "done", job
    assert set(transcriber.calls[0][1]) == {"Lan", "Minh"}

    meeting = client.get(f"/meetings/{job['meeting_id']}").json()
    assert meeting["has_audio"]
    assert meeting["minutes"]["decisions"] == ["Nhập 40 kg cà phê hạt cho Láng Hạ"]
    assert "BIÊN BẢN: Họp qua API" in meeting["minutes_text"]
    assert client.get(f"/meetings/{job['meeting_id']}/audio").status_code == 200
    assert client.get("/meetings/khong-co").status_code == 404

    answer = client.post("/ask", json={"question": "Láng Hạ nhập bao nhiêu cà phê?"}).json()
    assert answer["found"] and answer["citations"][0]["label"]

    # cùng thread_id: câu sau thấy câu trước; không có thread_id: hỏi riêng
    llm = services.llm
    llm.plans = []
    body = {"question": "Láng Hạ nhập bao nhiêu?", "thread_id": "web-test"}
    client.post("/ask", json=body)
    client.post("/ask", json={"question": "Giá bao nhiêu?", "thread_id": "web-test"})
    client.post("/ask", json={"question": "Giá bao nhiêu?"})
    assert "Người dùng: Láng Hạ nhập bao nhiêu?" in llm.plans[1]
    assert "Lịch sử" not in llm.plans[2]

    # mỗi lần chạy tạo một mã cuộc họp mới: xoá đi để database test không phình dần
    with psycopg.connect(store.conninfo) as conn:
        conn.execute("DELETE FROM bot.meetings WHERE id = %s", (job["meeting_id"],))
