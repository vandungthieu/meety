"""Đọc bộ cuộc họp có đáp án và lưu / đọc kết quả chép lời của từng hệ thống.

Cấu trúc thư mục:

    bench/meetings/<mã>/reference.json   đáp án (Reference)
    bench/meetings/<mã>/audio.<đuôi>     ghi âm, không đưa vào git
    bench/results/<hệ thống>/<mã>.json    kết quả chép lời (Hypothesis)

Thư mục bắt đầu bằng "_" (ví dụ `_example`) chỉ để làm mẫu, không được chấm.
"""

from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

AUDIO_SUFFIXES = (".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav", ".webm")


class Segment(BaseModel):
    """Một lượt nói. Thời gian tính bằng giây từ đầu ghi âm."""

    speaker: str | None = None
    start_s: float
    end_s: float
    text: str


class Reference(BaseModel):
    """Đáp án của một cuộc họp, do người sửa tay."""

    meeting_id: str
    duration_s: float
    language: str = "vi"
    utterances: list[Segment]
    numbers: list[str] = []
    decisions: list[str] = []
    action_items: list[str] = []

    @property
    def text(self) -> str:
        return " ".join(u.text for u in self.utterances)


class Hypothesis(BaseModel):
    """Kết quả chép lời của một hệ thống trên một cuộc họp."""

    system: str
    meeting_id: str
    utterances: list[Segment]
    elapsed_s: float | None = None

    @property
    def text(self) -> str:
        return " ".join(u.text for u in self.utterances)


@dataclass(frozen=True)
class Meeting:
    id: str
    dir: Path
    reference: Reference

    @property
    def audio(self) -> Path | None:
        for suffix in AUDIO_SUFFIXES:
            path = self.dir / f"audio{suffix}"
            if path.exists():
                return path
        return None


def load_meetings(root: Path) -> list[Meeting]:
    """Mọi cuộc họp có reference.json trong `root`, xếp theo mã."""
    meetings = []
    if not root.exists():
        return meetings
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_")):
        ref_file = folder / "reference.json"
        if not ref_file.exists():
            continue
        reference = Reference.model_validate_json(ref_file.read_text(encoding="utf-8"))
        if reference.meeting_id != folder.name:
            raise ValueError(
                f"{ref_file}: meeting_id '{reference.meeting_id}' khác tên thư mục '{folder.name}'"
            )
        meetings.append(Meeting(id=folder.name, dir=folder, reference=reference))
    return meetings


def result_path(results_root: Path, system: str, meeting_id: str) -> Path:
    return results_root / system / f"{meeting_id}.json"


def save_hypothesis(results_root: Path, hypothesis: Hypothesis) -> Path:
    path = result_path(results_root, hypothesis.system, hypothesis.meeting_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(hypothesis.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def load_hypotheses(results_root: Path) -> dict[str, dict[str, Hypothesis]]:
    """Kết quả đã lưu: {hệ thống: {mã cuộc họp: Hypothesis}}."""
    out: dict[str, dict[str, Hypothesis]] = {}
    if not results_root.exists():
        return out
    for system_dir in sorted(p for p in results_root.iterdir() if p.is_dir()):
        for file in sorted(system_dir.glob("*.json")):
            hyp = Hypothesis.model_validate_json(file.read_text(encoding="utf-8"))
            out.setdefault(hyp.system, {})[hyp.meeting_id] = hyp
    return out
