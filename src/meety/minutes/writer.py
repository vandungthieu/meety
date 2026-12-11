"""Viết biên bản từ bản chép lời bằng mô hình ngôn ngữ, theo khuôn JSON cố định."""

import json
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, ValidationError

from meety.agent.llm import LLM

WEEKDAYS = ["thứ Hai", "thứ Ba", "thứ Tư", "thứ Năm", "thứ Sáu", "thứ Bảy", "Chủ nhật"]


class Topic(BaseModel):
    title: str
    summary: str


class ActionItem(BaseModel):
    task: str
    owner: str = "Không rõ"
    due: str | None = None


class Minutes(BaseModel):
    decisions: list[str] = []
    topics: list[Topic] = []
    action_items: list[ActionItem] = []
    to_verify: list[str] = []


@dataclass(frozen=True)
class Line:
    speaker: str
    text: str


SYSTEM = """Bạn là thư ký cuộc họp của chuỗi cà phê "Cà Phê Mây". Viết biên bản từ bản chép lời.

Quy tắc:
- decisions: chỉ những điều cả cuộc họp đã CHỐT. Đề xuất bị bác, ý kiến chưa ai đồng ý,
  hay việc "để sau tính" thì không phải kết luận. Nếu một quyết định bị đổi lại trong họp,
  chỉ ghi quyết định cuối cùng. Họp chỉ bàn ý tưởng, không chốt gì, thì để danh sách rỗng.
- topics: mỗi vấn đề đã bàn một mục, tóm tắt 1–3 câu, giữ mọi con số, mã, số tiền, ngày.
- action_items: việc ai đó nhận làm. owner là tên người nhận, đúng như trong bản chép;
  không ai nhận thì "Không rõ"; cả nhóm cùng làm thì "Mọi người". due: hạn bằng ngày cụ thể
  dạng DD/MM/YYYY nếu nói được (tính từ ngày họp), không có thì null.
- to_verify: điều còn chưa chắc, mâu thuẫn, hay cần ai đó kiểm lại.
- Con số: chép đúng như người nói. Nếu có người nói sai rồi sửa lại, dùng con số đã sửa.
  Không tự tính, làm tròn hay thêm con số không có trong bản chép. Bản chép lời từ ghi âm có
  thể viết số bằng chữ ("ba phẩy năm triệu", "hai mươi tháng một"): viết lại bằng chữ số
  (3,5 triệu, 20/01).
- Bỏ qua chuyện ngoài lề không liên quan công việc.
- Viết tiếng Việt, ngắn gọn.

Trả về đúng một JSON:
{"decisions": ["..."],
 "topics": [{"title": "...", "summary": "..."}],
 "action_items": [{"task": "...", "owner": "...", "due": "DD/MM/YYYY hoặc null"}],
 "to_verify": ["..."]}"""


def transcript_text(lines: list[Line]) -> str:
    return "\n".join(f"[{line.speaker}] {line.text}" for line in lines)


def write_minutes(llm: LLM, meeting_date: date, title: str, lines: list[Line]) -> Minutes:
    """Gọi mô hình một lần; trả JSON sai khuôn thì thử lại một lần, kèm lỗi."""
    weekday = WEEKDAYS[meeting_date.weekday()]
    user = (
        f"Cuộc họp: {title}\nNgày họp: {meeting_date:%d/%m/%Y} ({weekday})\n\n"
        f"Bản chép lời:\n{transcript_text(lines)}"
    )
    error = ""
    for _ in range(2):
        raw = llm.complete(SYSTEM, user + error, json_mode=True)
        try:
            return Minutes.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError) as err:
            error = f"\n\nLần trước trả JSON sai khuôn: {err}. Hãy trả lại đúng khuôn."
    raise ValueError(f"Mô hình không trả biên bản đúng khuôn: {error}")


def render_text(title: str, meeting_date: date, minutes: Minutes) -> str:
    """Biên bản dạng chữ để gửi Telegram hoặc lưu Google Docs."""
    parts = [f"BIÊN BẢN: {title} ({meeting_date:%d/%m/%Y})", "", "Kết luận:"]
    parts += [f"- {d}" for d in minutes.decisions] or ["- Chưa chốt điều gì."]
    for topic in minutes.topics:
        parts += ["", f"{topic.title}:", topic.summary]
    parts += ["", "Việc cần làm:"]
    parts += [
        f"- {a.task} — {a.owner}" + (f", hạn {a.due}" if a.due else "")
        for a in minutes.action_items
    ] or ["- Không có."]
    if minutes.to_verify:
        parts += ["", "Cần kiểm lại:"] + [f"- {v}" for v in minutes.to_verify]
    return "\n".join(parts)
