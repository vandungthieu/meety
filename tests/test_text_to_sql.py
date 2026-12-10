import json
import os

import psycopg
import pytest

from meety.agent.eval import load_questions, results_match
from meety.agent.sql import QueryResult, check_sql, run_readonly
from meety.agent.text_to_sql import GIVE_UP, TextToSQLAgent
from meety.company.seed import generate, seed
from meety.config import get_settings

TODAY, QUESTIONS = load_questions()


def qr(columns, rows):
    return QueryResult(columns=columns, rows=rows, truncated=False)


def test_generate_is_deterministic():
    data = generate()
    assert data == generate()
    assert len(data["stores"]) == 3
    assert len(data["daily_sales"]) == 3 * 12 * 75  # 01/10 – 14/12


def test_results_match_allows_extra_columns_and_any_row_order():
    gold = qr(["name"], [("Láng Hạ",), ("Hoàn Kiếm",)])
    pred = qr(["ten", "doanh_thu"], [("hoàn kiếm", 5), ("Láng Hạ", 4)])
    assert results_match(gold, pred)
    assert not results_match(gold, pred, ordered=True)


def test_results_match_numbers():
    assert results_match(qr(["avg"], [(16049903.23,)]), qr(["tb"], [(16049903,)]))
    assert not results_match(qr(["count"], [(3,)]), qr(["n"], [(4,)]))
    assert results_match(qr(["d"], [("2026-12-11",)]), qr(["ngay"], [("2026-12-11",)]))
    assert not results_match(qr(["x"], [(1,)]), qr(["x"], [(1,), (2,)]))


class FakeLLM:
    name = "fake"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    def complete(self, system, user, *, json_mode=False):
        self.prompts.append(user)
        return self.responses.pop(0)


def sql_reply(query):
    return json.dumps({"sql": query})


@pytest.fixture(scope="module")
def reader_url():
    settings = get_settings()
    try:
        psycopg.connect(settings.database_url, connect_timeout=3).close()
    except psycopg.OperationalError:
        if os.environ.get("MEETY_REQUIRE_DB"):  # CI: thiếu Postgres là lỗi, không được bỏ qua
            raise
        pytest.skip("Không có Postgres: chạy `docker compose up -d db`")
    seed(settings.database_url, settings.reader_database_url)
    return settings.reader_database_url


def test_every_gold_sql_returns_rows(reader_url):
    for q in QUESTIONS:
        result = run_readonly(reader_url, check_sql(q.gold_sql))
        assert result.rows, q.id


def test_reader_cannot_write_even_without_guard(reader_url):
    with pytest.raises(psycopg.Error):
        run_readonly(reader_url, "DELETE FROM stores")
    with pytest.raises(psycopg.Error):
        run_readonly(reader_url, "SELECT * FROM pg_authid")


def test_agent_answers_from_data(reader_url):
    gold = next(q for q in QUESTIONS if q.id == "q03")
    llm = FakeLLM(sql_reply(gold.gold_sql), "Doanh thu tháng 11 của Láng Hạ là ...")
    answer = TextToSQLAgent(llm, reader_url).ask(gold.question, today=TODAY)
    assert answer.trace == ["write_sql", "run_sql", "answer"]
    assert results_match(run_readonly(reader_url, gold.gold_sql), answer.result)
    assert "Kết quả truy vấn" in llm.prompts[-1]


def test_agent_fixes_unsafe_sql(reader_url):
    llm = FakeLLM(sql_reply("DROP TABLE stores"), sql_reply("SELECT count(*) FROM stores"), "3")
    answer = TextToSQLAgent(llm, reader_url).ask("Có bao nhiêu cửa hàng?", today=TODAY)
    assert answer.attempts == 2
    assert answer.trace == ["write_sql", "run_sql", "write_sql", "run_sql", "answer"]
    assert "bị lỗi" in llm.prompts[1]
    assert answer.result.rows == [(3,)]


def test_agent_retries_on_postgres_error_then_gives_up(reader_url):
    bad = sql_reply("SELECT no_such_column FROM stores")
    answer = TextToSQLAgent(FakeLLM(bad, bad, bad), reader_url).ask("?", today=TODAY)
    assert answer.attempts == 3
    assert answer.answer == GIVE_UP
    assert "no_such_column" in answer.error


def test_agent_gives_up_when_data_cannot_answer(reader_url):
    llm = FakeLLM(json.dumps({"sql": None, "reason": "Không có dữ liệu lương"}))
    answer = TextToSQLAgent(llm, reader_url).ask("Lương của Lan bao nhiêu?", today=TODAY)
    assert answer.trace == ["write_sql", "give_up"]
    assert answer.answer == GIVE_UP
