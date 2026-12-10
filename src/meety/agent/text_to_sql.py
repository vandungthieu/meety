"""Agent trả lời câu hỏi bằng dữ liệu công ty: viết SQL -> kiểm tra, chạy -> trả lời.

Luồng (LangGraph):

    write_sql ──(có SQL)──> run_sql ──(chạy được)──> answer
        ▲                      │
        └──(lỗi, còn lượt)─────┘──(hết lượt / không trả lời được)──> give_up
"""

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from meety.agent.llm import LLM
from meety.agent.sql import QueryResult, UnsafeSQL, check_sql, run_readonly
from meety.company.seed import schema_sql

WEEKDAYS = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật"]
MAX_ANSWER_ROWS = 50
GIVE_UP = "Mình chưa trả lời được câu này từ dữ liệu của công ty."
NOT_JSON = "Mô hình không trả về JSON."

# Phần đầu giống hệt nhau ở mọi lần gọi (quy tắc + schema) để OpenAI cache, tính giá rẻ hơn;
# phần thay đổi theo ngày (các mốc thời gian) đặt ở cuối.
SQL_SYSTEM = """Bạn viết câu SQL PostgreSQL để trả lời câu hỏi về chuỗi cà phê "Cà Phê Mây".
Dữ liệu bán hàng có đến hết hôm qua.

Quy tắc:
- Chỉ viết một câu SELECT (được dùng WITH), chỉ dùng các bảng dưới đây, không ghi tên schema.
- Viết ngày cụ thể dạng 'YYYY-MM-DD'; không dùng CURRENT_DATE, now() hay ngày của máy chủ.
- Cửa hàng: dùng stores.code ('LH' Láng Hạ, 'CG' Cầu Giấy, 'HK' Hoàn Kiếm) hoặc stores.name.
- Tên món, nguyên liệu: so khớp không phân biệt hoa thường.
- Chỉ trả về các cột cần để trả lời, đặt tên cột dễ hiểu. Số trả về dạng số
  (không ghép chữ hay dấu % vào số); câu hỏi có / không thì trả cột true / false.
- Trung bình mỗi ngày: chia cho số ngày có dữ liệu, không chia cho số ngày trên lịch.
- Không bọc tổng bằng COALESCE(..., 0): không có dòng nào thì để NULL, nghĩa là không có
  dữ liệu, khác với bán được 0.

Trả lời đúng một JSON: {{"sql": "<câu SQL>"}}.
Chỉ viết SQL khi các bảng có đúng thứ câu hỏi cần. Nếu phải đoán, phải dùng một đại lượng
khác để thay thế, hoặc câu hỏi đòi sửa dữ liệu, thì trả {{"sql": null, "reason": "<lý do>"}}.

Các bảng:
{schema}

Các mốc thời gian đã tính sẵn (dùng đúng các ngày này, không tự tính lại):
{dates}
- "tháng N" không nói năm: tháng N gần nhất, không sau hôm nay."""


def date_ranges(today: date) -> str:
    """Các mốc thời gian tương đối, tính bằng code để mô hình không phải tự tính ngày."""
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    last_month_end = month_start - timedelta(days=1)
    rows = [
        ("hôm nay", f"{today} ({WEEKDAYS[today.weekday()]})"),
        ("hôm qua", f"{today - timedelta(days=1)}"),
        ("tuần này", f"{week_start} đến {today}"),
        ("tuần trước", f"{week_start - timedelta(days=7)} đến {week_start - timedelta(days=1)}"),
        (
            "cuối tuần trước (thứ Bảy, Chủ nhật)",
            f"{week_start - timedelta(days=2)} đến {week_start - timedelta(days=1)}",
        ),
        (
            "tuần trước nữa",
            f"{week_start - timedelta(days=14)} đến {week_start - timedelta(days=8)}",
        ),
        ("tháng này", f"{month_start} đến {today}"),
        ("tháng trước", f"{last_month_end.replace(day=1)} đến {last_month_end}"),
        ("năm nay", f"{today.replace(month=1, day=1)} đến {today}"),
    ]
    return "\n".join(f"- {name}: {value}" for name, value in rows)


ANSWER_SYSTEM = """Bạn là Meety, trợ lý trong cuộc họp của chuỗi cà phê "Cà Phê Mây".
Trả lời câu hỏi bằng tiếng Việt, 1–2 câu, chỉ dựa vào kết quả truy vấn được đưa.
Viết số kiểu Việt Nam (152.400.000 đồng), ngày kiểu 16/12/2026. Không dùng Markdown
(câu trả lời được gửi vào chat cuộc họp). Không bịa số. Kết quả rỗng thì nói là không có dữ liệu."""


class State(TypedDict, total=False):
    question: str
    today: date
    sql: str | None
    error: str | None
    attempts: int
    result: QueryResult | None
    answer: str


@dataclass(frozen=True)
class AgentAnswer:
    question: str
    answer: str
    sql: str | None
    result: QueryResult | None
    error: str | None
    attempts: int
    trace: list[str] = field(default_factory=list)


def build_graph(llm: LLM, reader_url: str, max_attempts: int = 3):
    schema = schema_sql()

    def write_sql(state: State) -> State:
        system = SQL_SYSTEM.format(dates=date_ranges(state["today"]), schema=schema)
        user = state["question"]
        if state.get("error"):
            user += f"\n\nCâu SQL trước:\n{state.get('sql')}\nbị lỗi: {state['error']}\nHãy sửa."
        attempts = state.get("attempts", 0) + 1
        try:
            data = json.loads(llm.complete(system, user, json_mode=True))
        except json.JSONDecodeError:
            return {"sql": None, "error": NOT_JSON, "attempts": attempts}
        sql = data.get("sql") if isinstance(data, dict) else None
        if not sql:
            reason = (
                data.get("reason") if isinstance(data, dict) else None
            ) or "Không viết được SQL."
            return {"sql": None, "error": reason, "attempts": attempts}
        return {"sql": sql, "error": None, "attempts": attempts}

    def run_sql(state: State) -> State:
        try:
            safe = check_sql(state["sql"])
            return {"sql": safe, "result": run_readonly(reader_url, safe), "error": None}
        except UnsafeSQL as err:
            return {"error": str(err), "result": None}
        except Exception as err:  # lỗi từ Postgres: sai tên cột, quá thời gian...
            return {"error": f"{type(err).__name__}: {err}".strip(), "result": None}

    def answer(state: State) -> State:
        result = state["result"]
        payload = {
            "cột": result.columns,
            "dòng": result.rows[:MAX_ANSWER_ROWS],
            "bị cắt bớt": result.truncated or len(result.rows) > MAX_ANSWER_ROWS,
        }
        user = (
            f"Câu hỏi: {state['question']}\n"
            f"Kết quả truy vấn: {json.dumps(payload, ensure_ascii=False, default=str)}"
        )
        return {"answer": llm.complete(ANSWER_SYSTEM, user).strip()}

    def give_up(state: State) -> State:
        return {"answer": GIVE_UP}

    def after_write(state: State) -> str:
        if state.get("sql"):
            return "run_sql"
        # Mô hình trả sai định dạng thì thử lại; mô hình nói không trả lời được thì dừng.
        retry = state.get("error") == NOT_JSON and state["attempts"] < max_attempts
        return "write_sql" if retry else "give_up"

    def after_run(state: State) -> str:
        if not state.get("error"):
            return "answer"
        return "write_sql" if state["attempts"] < max_attempts else "give_up"

    graph = StateGraph(State)
    graph.add_node("write_sql", write_sql)
    graph.add_node("run_sql", run_sql)
    graph.add_node("answer", answer)
    graph.add_node("give_up", give_up)
    graph.add_edge(START, "write_sql")
    graph.add_conditional_edges("write_sql", after_write, ["run_sql", "write_sql", "give_up"])
    graph.add_conditional_edges("run_sql", after_run, ["answer", "write_sql", "give_up"])
    graph.add_edge("answer", END)
    graph.add_edge("give_up", END)
    return graph.compile()


class TextToSQLAgent:
    def __init__(self, llm: LLM, reader_url: str, max_attempts: int = 3) -> None:
        self.llm = llm
        self._graph = build_graph(llm, reader_url, max_attempts)

    def ask(self, question: str, today: date | None = None) -> AgentAnswer:
        trace: list[str] = []
        final: State = {}
        for step in self._graph.stream(
            {"question": question, "today": today or date.today(), "attempts": 0},
            stream_mode="updates",
        ):
            for node, update in step.items():
                trace.append(node)
                final.update(update or {})
        return AgentAnswer(
            question=question,
            answer=final.get("answer", GIVE_UP),
            sql=final.get("sql"),
            result=final.get("result"),
            error=final.get("error"),
            attempts=final.get("attempts", 0),
            trace=trace,
        )
