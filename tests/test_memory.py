import json
import os
from datetime import date

import psycopg
import pytest

from meety.config import get_settings
from meety.memory.agent import MemoryAgent, cite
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
def store():
    settings = get_settings()
    try:
        psycopg.connect(settings.database_url, connect_timeout=3).close()
    except psycopg.OperationalError:
        if os.environ.get("MEETY_REQUIRE_DB"):
            raise
        pytest.skip("Không có Postgres: chạy `docker compose up -d db`")
    s = MemoryStore(settings.database_url, HashEmbedder())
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
