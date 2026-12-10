import json
import os
from datetime import date

import psycopg
import pytest

from meety.agent.eval import EVAL_DIR, Question, judge, load_questions, results_match
from meety.agent.sql import QueryResult, check_sql, run_readonly
from meety.agent.text_to_sql import GIVE_UP, TextToSQLAgent, date_ranges
from meety.company.seed import generate, seed
from meety.config import get_settings

TODAY, QUESTIONS = load_questions(EVAL_DIR / "basic.json")
SETS = {name: load_questions(EVAL_DIR / f"{name}.json")[1] for name in ("basic", "hard")}


def qr(columns, rows):
    return QueryResult(columns=columns, rows=rows, truncated=False)


def test_date_ranges_match_the_eval_convention():
    text = date_ranges(date(2026, 12, 15))
    assert "hôm nay: 2026-12-15 (thứ Ba)" in text
    assert "tuần này: 2026-12-14 đến 2026-12-15" in text
    assert "tuần trước: 2026-12-07 đến 2026-12-13" in text
    assert "cuối tuần trước (thứ Bảy, Chủ nhật): 2026-12-12 đến 2026-12-13" in text
    assert "tuần trước nữa: 2026-11-30 đến 2026-12-06" in text


def test_date_ranges_across_new_year():
    text = date_ranges(date(2027, 1, 3))  # Chủ nhật
    assert "tuần này: 2026-12-28 đến 2027-01-03" in text
    assert "tháng trước: 2026-12-01 đến 2026-12-31" in text
    assert "năm nay: 2027-01-01 đến 2027-01-03" in text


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


@pytest.mark.parametrize(
    ("gold", "pred", "same"),
    [
        (16049903.23, 16049903, True),  # làm tròn số trung bình
        (12.34, 12.3, True),  # làm tròn phần trăm
        (0.1234, 0.123, True),
        (3, 4, False),
        (397388000, 397388001, False),  # tổng tiền phải khớp từng đồng
        (12.3, 0.123, False),  # phần trăm khác tỉ lệ: cần đáp án riêng trong `accept`
        ("2026-12-11", "2026-12-11", True),
        (None, None, True),
    ],
)
def test_results_match_values(gold, pred, same):
    assert results_match(qr(["a"], [(gold,)]), qr(["b"], [(pred,)])) is same


def test_results_match_row_count():
    assert not results_match(qr(["x"], [(1,)]), qr(["x"], [(1,), (2,)]))


def test_judge_refuse_and_no_data():
    refuse = Question(id="r", question="?", expect="refuse")
    no_data = Question(id="n", question="?", gold_sql="SELECT 1", expect="no_data")
    assert judge(refuse, None, "unused")
    assert not judge(refuse, qr(["x"], [(1,)]), "unused")
    assert judge(no_data, None, "unused")
    assert judge(no_data, qr(["sum"], [(None,)]), "unused")
    assert judge(no_data, qr(["sum"], []), "unused")
    assert not judge(no_data, qr(["sum"], [(5,)]), "unused")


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


@pytest.mark.parametrize("set_name", SETS)
def test_every_gold_sql_is_valid(reader_url, set_name):
    for q in SETS[set_name]:
        for gold in q.golds:
            result = run_readonly(reader_url, check_sql(gold))
            has_data = any(v is not None for row in result.rows for v in row)
            assert has_data == (q.expect == "rows"), q.id
        assert q.golds or q.expect == "refuse", q.id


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
