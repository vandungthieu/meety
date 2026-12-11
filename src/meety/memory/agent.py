"""Trả lời câu hỏi về các cuộc họp trước, có trích dẫn cuộc họp và đúng giây, nhớ được ngữ cảnh
của cuộc trò chuyện.

Graph LangGraph, mỗi câu hỏi đi qua:
1. `plan`: mô hình đọc câu hỏi cùng lịch sử trò chuyện, viết lại câu hỏi cụt thành câu đầy đủ
   ("Còn Hoàn Kiếm thì sao?" -> "Doanh thu tháng 11 của Hoàn Kiếm là bao nhiêu?"), viết câu tìm
   kiếm và khoảng ngày cần lọc. Hỏi nối tiếp không tốn thêm lời gọi mô hình nào.
2. `retrieve`: tìm đoạn hội thoại trong kho; lọc ngày ra rỗng thì tìm lại không lọc.
3. `answer`: mô hình trả lời câu đầy đủ, chỉ dựa trên các đoạn tìm được, kèm số thứ tự đoạn.
4. `compact`: lịch sử dài quá thì tóm tắt các lượt cũ (một lời gọi mô hình), giữ nguyên các
   lượt gần nhất.

Lịch sử mỗi cuộc trò chuyện (`thread_id`, ví dụ một chat Telegram) được checkpointer của
LangGraph lưu lại: `PostgresSaver` khi chạy thật, nên khởi động lại vẫn nhớ. Không truyền
`thread_id` thì mỗi câu hỏi đứng riêng.
"""

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from meety.agent.llm import LLM
from meety.agent.text_to_sql import date_ranges
from meety.memory.store import Hit, MemoryStore, Mode

KEEP_TURNS = 4  # số lượt gần nhất giữ nguyên văn
MAX_TURNS = 6  # quá số lượt này thì tóm tắt các lượt cũ
ANSWER_CHARS = 400  # câu trả lời cũ đưa vào lịch sử bị cắt cho gọn

PLAN_SYSTEM = """Bạn chuẩn bị tìm kiếm trong kho bản chép lời các cuộc họp của chuỗi cà phê
"Cà Phê Mây". Đọc câu hỏi mới (và lịch sử trò chuyện nếu có), trả về đúng một JSON:
{{"standalone": "<câu hỏi mới viết lại cho đủ ý, đọc riêng vẫn hiểu>",
  "query": "<cụm từ để tìm: giữ tên người, cửa hàng, món, con số; bỏ từ để hỏi>",
  "date_from": "YYYY-MM-DD hoặc null", "date_to": "YYYY-MM-DD hoặc null"}}
- standalone: câu hỏi cụt ("giá bao nhiêu?", "còn Cầu Giấy thì sao?", "ai lo việc đó?",
  "từ khi nào?") được hiểu theo chủ đề, cửa hàng, món, cuộc họp của các lượt trước, rồi viết
  thành câu đầy đủ. Câu hỏi đã đủ ý, hoặc đổi sang chuyện khác, thì giữ nguyên ý câu hỏi,
  không ghép chủ đề cũ vào.
- query: viết từ câu standalone.
- Chỉ đặt khoảng ngày khi câu hỏi (hoặc lượt trước mà câu hỏi đang nối tiếp) nói rõ thời gian
  họp ("tuần trước", "hôm qua", "họp ngày 10/12").
Các mốc thời gian đã tính sẵn:
{dates}"""

ANSWER_SYSTEM = """Bạn là Meety, trả lời câu hỏi về các cuộc họp trước của chuỗi cà phê
"Cà Phê Mây", CHỈ dựa vào các đoạn hội thoại được đưa (mỗi đoạn có số thứ tự).
- Trả lời đúng điều được hỏi, không kể thêm các con số, giá cả khác không được hỏi.
- Nếu trong họp có người nói nhầm rồi sửa, hoặc quyết định bị đổi lại, trả lời theo điều cuối cùng.
- Giữ đúng con số như trong đoạn hội thoại. Không suy đoán. Đoạn hội thoại có thể viết số
  bằng chữ ("ba phẩy năm triệu", "hai mươi tháng một"): trả lời bằng chữ số (3,5 triệu, 20/01).
- Đoạn hội thoại cho thấy rõ "chưa ai nhận", "chưa quyết", "để sau tính" thì đó vẫn là câu trả
  lời: found = true, nói đúng như vậy và dẫn đoạn đó.
- Các đoạn không nhắc tới chuyện được hỏi: found = false và nói ngắn là không thấy trong các
  cuộc họp.
Trả về đúng một JSON:
{"found": true/false, "answer": "<1–2 câu tiếng Việt>", "sources": [<số thứ tự đoạn đã dùng>]}"""

SUMMARY_SYSTEM = """Tóm tắt cuộc trò chuyện giữa người dùng và Meety (trợ lý hỏi về các cuộc họp
của chuỗi cà phê "Cà Phê Mây") trong tối đa 5 câu tiếng Việt: các chủ đề đã hỏi, cửa hàng, món,
cuộc họp, con số và kết luận đã nêu. Chỉ dùng thông tin có trong tóm tắt cũ và các lượt được đưa.
Trả về đúng một JSON: {"summary": "..."}"""

NOT_FOUND = "Mình không thấy nội dung này trong các cuộc họp."


def timestamp(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes:02d}:{secs:02d}"


def cite(hit: Hit) -> str:
    """Trích dẫn đọc được; khi có ghi âm thật sẽ là link nhảy tới giây start_s."""
    return f"{hit.title} ({hit.held_on:%d/%m}) lúc {timestamp(hit.start_s)}"


@dataclass(frozen=True)
class MemoryAnswer:
    question: str
    found: bool
    answer: str
    citations: list[Hit]
    query: str
    date_from: date | None
    date_to: date | None
    hits: list[Hit] = field(default_factory=list)
    standalone: str = ""  # câu hỏi sau khi viết lại theo ngữ cảnh trò chuyện

    def text(self) -> str:
        if not self.citations:
            return self.answer
        return f"{self.answer} (Nguồn: {'; '.join(cite(h) for h in self.citations)})"


class State(TypedDict, total=False):
    # đầu vào mỗi lượt
    question: str
    today: str
    # lịch sử, được checkpointer lưu giữa các lượt
    turns: list[dict]
    summary: str
    # kết quả từng bước của lượt hiện tại
    standalone: str
    query: str
    date_from: str | None
    date_to: str | None
    hits: list[dict]
    found: bool
    answer: str
    sources: list[int]


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _json(llm: LLM, system: str, user: str) -> dict:
    try:
        data = json.loads(llm.complete(system, user, json_mode=True))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _hit_to_dict(hit: Hit) -> dict:
    return asdict(hit) | {"held_on": hit.held_on.isoformat()}


def _hit_from_dict(data: dict) -> Hit:
    return Hit(**(data | {"held_on": date.fromisoformat(data["held_on"])}))


def history_text(state: State) -> str:
    """Lịch sử đưa cho bước `plan`: tóm tắt các lượt cũ và vài lượt gần nhất."""
    parts = []
    if state.get("summary"):
        parts.append(f"Tóm tắt các lượt trước: {state['summary']}")
    for turn in state.get("turns") or []:
        answer = turn["answer"][:ANSWER_CHARS]
        parts.append(f"Người dùng: {turn['question']}\nMeety: {answer}")
    return "\n\n".join(parts)


def build_graph(llm: LLM, store: MemoryStore, k: int = 6, mode: Mode = "hybrid") -> StateGraph:
    def plan(state: State) -> State:
        today = date.fromisoformat(state["today"])
        history = history_text(state)
        user = (
            f"Lịch sử trò chuyện:\n{history}\n\nCâu hỏi mới: {state['question']}"
            if history
            else state["question"]
        )
        data = _json(llm, PLAN_SYSTEM.format(dates=date_ranges(today)), user)
        standalone = str(data.get("standalone") or state["question"])
        return {
            "standalone": standalone,
            "query": str(data.get("query") or standalone),
            "date_from": data.get("date_from") if _date(data.get("date_from")) else None,
            "date_to": data.get("date_to") if _date(data.get("date_to")) else None,
        }

    def retrieve(state: State) -> State:
        date_from, date_to = _date(state.get("date_from")), _date(state.get("date_to"))
        hits = store.search(state["query"], k, mode, date_from, date_to)
        if not hits and (date_from or date_to):  # lọc ngày quá chặt: tìm lại không lọc
            hits = store.search(state["query"], k, mode)
            return {"hits": [_hit_to_dict(h) for h in hits], "date_from": None, "date_to": None}
        return {"hits": [_hit_to_dict(h) for h in hits]}

    def answer(state: State) -> State:
        hits = [_hit_from_dict(h) for h in state["hits"]]
        if not hits:
            found, text, sources = False, NOT_FOUND, []
        else:
            excerpts = "\n\n".join(
                f"[{i}] {h.title} ({h.held_on:%d/%m/%Y}), "
                f"{timestamp(h.start_s)}–{timestamp(h.end_s)}\n{h.text}"
                for i, h in enumerate(hits, start=1)
            )
            data = _json(
                llm, ANSWER_SYSTEM, f"Câu hỏi: {state['standalone']}\n\nCác đoạn:\n{excerpts}"
            )
            found = bool(data.get("found"))
            text = str(data.get("answer") or "Mình chưa trả lời được câu này.")
            sources = [
                s for s in data.get("sources") or [] if isinstance(s, int) and 1 <= s <= len(hits)
            ]
        turn = {"question": state["question"], "standalone": state["standalone"], "answer": text}
        return {
            "found": found,
            "answer": text,
            "sources": sources if found else [],
            "turns": [*(state.get("turns") or []), turn],
        }

    def compact(state: State) -> State:
        turns = state.get("turns") or []
        if len(turns) <= MAX_TURNS:
            return {}
        old, recent = turns[:-KEEP_TURNS], turns[-KEEP_TURNS:]
        lines = "\n".join(f"- Hỏi: {t['standalone']} / Đáp: {t['answer']}" for t in old)
        data = _json(
            llm, SUMMARY_SYSTEM, f"Tóm tắt cũ: {state.get('summary') or '(chưa có)'}\n{lines}"
        )
        return {"summary": str(data.get("summary") or state.get("summary") or ""), "turns": recent}

    graph = StateGraph(State)
    graph.add_node("plan", plan)
    graph.add_node("retrieve", retrieve)
    graph.add_node("answer", answer)
    graph.add_node("compact", compact)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "retrieve")
    graph.add_edge("retrieve", "answer")
    graph.add_edge("answer", "compact")
    graph.add_edge("compact", END)
    return graph


class MemoryAgent:
    def __init__(
        self,
        llm: LLM,
        store: MemoryStore,
        k: int = 6,
        mode: Mode = "hybrid",
        checkpointer=None,
    ) -> None:
        self.llm, self.store, self.k, self.mode = llm, store, k, mode
        graph = build_graph(llm, store, k, mode)
        self._stateless = graph.compile()
        if checkpointer is None:
            from langgraph.checkpoint.memory import InMemorySaver

            checkpointer = InMemorySaver()
        self.checkpointer = checkpointer
        self._graph = graph.compile(checkpointer=checkpointer)

    def ask(
        self, question: str, today: date | None = None, thread_id: str | None = None
    ) -> MemoryAnswer:
        today = today or date.today()
        inputs = {"question": question, "today": today.isoformat()}
        if thread_id is None:
            final = self._stateless.invoke(inputs)
        else:
            final = self._graph.invoke(inputs, {"configurable": {"thread_id": thread_id}})
        hits = [_hit_from_dict(h) for h in final.get("hits") or []]
        return MemoryAnswer(
            question=question,
            found=bool(final.get("found")),
            answer=final.get("answer", ""),
            citations=[hits[s - 1] for s in final.get("sources") or []],
            query=final.get("query", question),
            date_from=_date(final.get("date_from")),
            date_to=_date(final.get("date_to")),
            hits=hits,
            standalone=final.get("standalone", question),
        )

    def forget(self, thread_id: str) -> None:
        """Xoá lịch sử một cuộc trò chuyện (lệnh "trò chuyện mới")."""
        self.checkpointer.delete_thread(thread_id)


def postgres_checkpointer(database_url: str):
    """Checkpointer lưu lịch sử trò chuyện trong Postgres (các bảng checkpoint* của LangGraph)."""
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row

    conn = psycopg.connect(database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row)
    saver = PostgresSaver(conn)
    saver.setup()
    return saver


def new_thread_id(prefix: str = "web") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"
