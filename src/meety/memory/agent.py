"""Trả lời câu hỏi về các cuộc họp trước, có trích dẫn cuộc họp và đúng giây.

Ba bước: (1) mô hình đọc câu hỏi, viết câu tìm kiếm và khoảng ngày cần lọc ("tuần trước");
(2) tìm đoạn hội thoại trong kho; (3) mô hình trả lời chỉ dựa trên các đoạn tìm được, kèm số
thứ tự đoạn được dùng. Không thấy câu trả lời trong các đoạn thì nói là không có.
"""

import json
from dataclasses import dataclass, field
from datetime import date

from meety.agent.llm import LLM
from meety.agent.text_to_sql import date_ranges
from meety.memory.store import Hit, MemoryStore, Mode

PLAN_SYSTEM = """Bạn chuẩn bị tìm kiếm trong kho bản chép lời các cuộc họp của chuỗi cà phê
"Cà Phê Mây". Đọc câu hỏi và trả về đúng một JSON:
{{"query": "<cụm từ để tìm: giữ tên người, cửa hàng, món, con số; bỏ từ để hỏi>",
  "date_from": "YYYY-MM-DD hoặc null", "date_to": "YYYY-MM-DD hoặc null"}}
Chỉ đặt khoảng ngày khi câu hỏi nói rõ thời gian họp ("tuần trước", "hôm qua", "họp ngày 10/12").
Các mốc thời gian đã tính sẵn:
{dates}"""

ANSWER_SYSTEM = """Bạn là Meety, trả lời câu hỏi về các cuộc họp trước của chuỗi cà phê
"Cà Phê Mây", CHỈ dựa vào các đoạn hội thoại được đưa (mỗi đoạn có số thứ tự).
- Nếu trong họp có người nói nhầm rồi sửa, hoặc quyết định bị đổi lại, trả lời theo điều cuối cùng.
- Giữ đúng con số như trong đoạn hội thoại. Không suy đoán. Đoạn hội thoại có thể viết số
  bằng chữ ("ba phẩy năm triệu", "hai mươi tháng một"): trả lời bằng chữ số (3,5 triệu, 20/01).
- Đoạn hội thoại cho thấy rõ "chưa ai nhận", "chưa quyết", "để sau tính" thì đó vẫn là câu trả
  lời: found = true, nói đúng như vậy và dẫn đoạn đó.
- Các đoạn không nhắc tới chuyện được hỏi: found = false và nói ngắn là không thấy trong các
  cuộc họp.
Trả về đúng một JSON:
{"found": true/false, "answer": "<1–2 câu tiếng Việt>", "sources": [<số thứ tự đoạn đã dùng>]}"""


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

    def text(self) -> str:
        if not self.citations:
            return self.answer
        return f"{self.answer} (Nguồn: {'; '.join(cite(h) for h in self.citations)})"


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


class MemoryAgent:
    def __init__(self, llm: LLM, store: MemoryStore, k: int = 6, mode: Mode = "hybrid") -> None:
        self.llm, self.store, self.k, self.mode = llm, store, k, mode

    def ask(self, question: str, today: date | None = None) -> MemoryAnswer:
        today = today or date.today()
        try:
            plan = json.loads(
                self.llm.complete(
                    PLAN_SYSTEM.format(dates=date_ranges(today)), question, json_mode=True
                )
            )
        except json.JSONDecodeError:
            plan = {}
        query = str(plan.get("query") or question)
        date_from, date_to = _date(plan.get("date_from")), _date(plan.get("date_to"))
        hits = self.store.search(query, self.k, self.mode, date_from, date_to)
        if not hits and (date_from or date_to):  # lọc ngày quá chặt: tìm lại không lọc
            date_from = date_to = None
            hits = self.store.search(query, self.k, self.mode)
        if not hits:
            return MemoryAnswer(question, False, "Mình không thấy nội dung này trong các cuộc họp.",
                                [], query, date_from, date_to)  # fmt: skip

        excerpts = "\n\n".join(
            f"[{i}] {h.title} ({h.held_on:%d/%m/%Y}), "
            f"{timestamp(h.start_s)}–{timestamp(h.end_s)}\n{h.text}"
            for i, h in enumerate(hits, start=1)
        )
        try:
            data = json.loads(
                self.llm.complete(
                    ANSWER_SYSTEM, f"Câu hỏi: {question}\n\nCác đoạn:\n{excerpts}", json_mode=True
                )
            )
        except json.JSONDecodeError:
            data = {"found": False, "answer": "Mình chưa trả lời được câu này.", "sources": []}
        sources = [
            s for s in data.get("sources") or [] if isinstance(s, int) and 1 <= s <= len(hits)
        ]
        found = bool(data.get("found"))
        return MemoryAnswer(
            question=question,
            found=found,
            answer=str(data.get("answer") or ""),
            citations=[hits[s - 1] for s in sources] if found else [],
            query=query,
            date_from=date_from,
            date_to=date_to,
            hits=hits,
        )
