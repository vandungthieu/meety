import json
import uuid
from datetime import date

import pytest

from meety.memory.agent import KEEP_TURNS, MAX_TURNS, MemoryAgent, cite, postgres_checkpointer
from meety.memory.eval import index_meetings, judge, load_questions, retrieved, timed
from meety.memory.store import HashEmbedder, Hit, MemoryStore, Utterance, chunk_utterances, rrf
from meety.text import search_terms

TODAY, QUESTIONS = load_questions()


def utterances(n: int) -> list[Utterance]:
    return [Utterance("A", i * 5.0, i * 5.0 + 4, f"câu {i}") for i in range(n)]


@pytest.mark.parametrize("n", [1, 2, 3, 7, 10, 16])
def test_chunks_cover_every_line_with_overlap(n):
    chunks = chunk_utterances(utterances(n))
    covered = {i for c in chunks for i in range(c.first_idx, c.last_idx + 1)}
    assert covered == set(range(n))
    assert all(c.last_idx - c.first_idx <= 2 for c in chunks)


def test_rrf_prefers_items_ranked_high_in_both_lists():
    assert rrf([[1, 2, 3], [3, 2, 9]])[0] in (2, 3)
    assert rrf([[1, 2, 3], [3, 2, 9]])[-1] == 9


def test_search_terms_strip_accents_and_stopwords():
    assert search_terms("Cầu Giấy đã chốt đặt bao nhiêu kg cà phê hạt?") == [
        "cau", "giay", "chot", "dat", "kg", "ca", "phe", "hat",
    ]  # fmt: skip


def test_timed_utterances_increase():
    from meety.minutes.eval import load_meetings

    lines = timed(load_meetings()[0].lines)
    assert all(a.end_s < b.start_s for a, b in zip(lines, lines[1:], strict=False))


def hit(meeting, first, last):
    return Hit(meeting, "t", date(2026, 12, 14), first, last, first * 5.0, last * 5.0, "", 1.0)


def test_retrieved_and_judge():
    q01 = next(q for q in QUESTIONS if q.id == "q01")
    assert retrieved(q01, [hit("m1", 4, 6)])
    assert not retrieved(q01, [hit("m1", 6, 8), hit("m2", 2, 4)])
    assert judge(q01, True, "Cầu Giấy chốt đặt 40kg.", [hit("m1", 4, 6)]) == {
        "answer_ok": True,
        "citation_ok": True,
    }
    assert not judge(q01, True, "Đặt 50 kg.", [])["answer_ok"]
    q19 = next(q for q in QUESTIONS if q.id == "q19")  # cần cả hai cuộc họp
    assert not retrieved(q19, [hit("m1", 2, 4)])
    assert retrieved(q19, [hit("m1", 2, 4), hit("m6", 2, 4)])
    n01 = next(q for q in QUESTIONS if q.id == "n01")
    assert judge(n01, False, "Không thấy.", [])["answer_ok"]


@pytest.fixture(scope="module")
def store(test_db_url):
    s = MemoryStore(test_db_url, HashEmbedder())
    index_meetings(s)
    return s


@pytest.mark.parametrize("mode", ["vector", "text", "hybrid"])
def test_search_finds_the_right_meeting(store, mode):
    hits = store.search("đặt bao nhiêu kg cà phê hạt Cầu Giấy", k=3, mode=mode)
    assert hits and hits[0].meeting_id in ("m1", "m6")


def test_search_filters_by_date(store):
    hits = store.search("cà phê hạt", k=6, date_from=date(2026, 12, 15), date_to=date(2026, 12, 15))
    assert hits and {h.meeting_id for h in hits} == {"m6"}


class FakeLLM:
    name = "fake"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    def complete(self, system, user, *, json_mode=False):
        self.prompts.append(user)
        return self.responses.pop(0)


def test_agent_answers_with_citations(store):
    llm = FakeLLM(
        json.dumps({"query": "trà vải giá", "date_from": None, "date_to": None}),
        json.dumps({"found": True, "answer": "Trà vải, giá 49.000.", "sources": [1]}),
    )
    answer = MemoryAgent(llm, store).ask("Món mới ở Hoàn Kiếm là gì?", today=TODAY)
    assert answer.found and answer.citations
    assert "Các đoạn:" in llm.prompts[1] and "[1]" in llm.prompts[1]
    assert "(Nguồn: " in answer.text()


def test_agent_not_found_drops_citations(store):
    llm = FakeLLM(
        json.dumps({"query": "lương"}),
        json.dumps({"found": False, "answer": "Không thấy.", "sources": [1, 2]}),
    )
    answer = MemoryAgent(llm, store).ask("Lương của Lan?", today=TODAY)
    assert not answer.found and answer.citations == []


def test_cite_format():
    h = Hit("m1", "Họp vận hành tuần", date(2026, 12, 14), 2, 4, 75.4, 90, "", 1.0)
    assert cite(h) == "Họp vận hành tuần (14/12) lúc 01:15"


class ScriptedLLM:
    """Trả lời theo loại lời gọi (plan / answer / summary) và ghi lại mọi lời gọi."""

    name = "fake"

    def __init__(self, standalone_for: dict[str, str] | None = None):
        self.standalone_for = standalone_for or {}
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, user, *, json_mode=False):
        if "chuẩn bị tìm kiếm" in system:
            self.calls.append(("plan", user))
            question = user.rsplit("Câu hỏi mới: ", 1)[-1]
            standalone = self.standalone_for.get(question, question)
            return json.dumps({"standalone": standalone, "query": standalone})
        if "Tóm tắt cuộc trò chuyện" in system:
            self.calls.append(("summary", user))
            return json.dumps({"summary": "Đã hỏi về cà phê hạt Cầu Giấy."})
        self.calls.append(("answer", user))
        return json.dumps({"found": True, "answer": "Trả lời.", "sources": [1]})

    def kinds(self):
        return [kind for kind, _ in self.calls]


def test_follow_up_sees_history_and_is_rewritten(store):
    llm = ScriptedLLM({"Giá một kg là bao nhiêu?": "Giá một kg cà phê hạt Cầu Giấy là bao nhiêu?"})
    agent = MemoryAgent(llm, store)
    agent.ask("Cầu Giấy chốt đặt bao nhiêu kg cà phê hạt?", today=TODAY, thread_id="t1")
    answer = agent.ask("Giá một kg là bao nhiêu?", today=TODAY, thread_id="t1")
    assert answer.standalone == "Giá một kg cà phê hạt Cầu Giấy là bao nhiêu?"
    plan_prompt = llm.calls[2][1]
    assert "Người dùng: Cầu Giấy chốt đặt bao nhiêu kg cà phê hạt?" in plan_prompt
    assert "Meety: Trả lời." in plan_prompt
    # câu trả lời dùng câu đã viết lại, không dùng câu cụt
    assert "Câu hỏi: Giá một kg cà phê hạt Cầu Giấy" in llm.calls[3][1]
    assert llm.kinds() == ["plan", "answer", "plan", "answer"]  # không tốn thêm lời gọi


def test_threads_are_separate_and_stateless_without_thread(store):
    llm = ScriptedLLM()
    agent = MemoryAgent(llm, store)
    agent.ask("Cầu Giấy chốt đặt bao nhiêu kg cà phê hạt?", today=TODAY, thread_id="a")
    agent.ask("Giá bao nhiêu?", today=TODAY, thread_id="b")
    agent.ask("Giá bao nhiêu?", today=TODAY)
    assert "Lịch sử" not in llm.calls[2][1] and "Lịch sử" not in llm.calls[4][1]


def test_long_conversation_is_summarized(store):
    llm = ScriptedLLM()
    agent = MemoryAgent(llm, store)
    for i in range(MAX_TURNS + 1):
        agent.ask(f"Câu hỏi số {i} về cà phê hạt?", today=TODAY, thread_id="long")
    assert llm.kinds().count("summary") == 1
    agent.ask("Thêm một câu nữa?", today=TODAY, thread_id="long")
    last_plan = [u for k, u in llm.calls if k == "plan"][-1]
    assert "Tóm tắt các lượt trước: Đã hỏi về cà phê hạt Cầu Giấy." in last_plan
    assert last_plan.count("Người dùng:") == KEEP_TURNS + 0  # 4 lượt gần nhất, câu mới tách riêng


def test_postgres_checkpointer_remembers_across_restarts(store, test_db_url):
    thread = f"pg-{uuid.uuid4().hex[:8]}"
    first = MemoryAgent(ScriptedLLM(), store, checkpointer=postgres_checkpointer(test_db_url))
    first.ask("Cầu Giấy chốt đặt bao nhiêu kg cà phê hạt?", today=TODAY, thread_id=thread)

    llm = ScriptedLLM()  # agent mới, như sau khi khởi động lại bot
    second = MemoryAgent(llm, store, checkpointer=postgres_checkpointer(test_db_url))
    second.ask("Giá bao nhiêu?", today=TODAY, thread_id=thread)
    assert "Người dùng: Cầu Giấy chốt đặt" in llm.calls[0][1]

    second.forget(thread)
    second.ask("Giá bao nhiêu?", today=TODAY, thread_id=thread)
    assert "Lịch sử" not in llm.calls[2][1]
