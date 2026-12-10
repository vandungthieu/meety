"""Chấm kết quả chép lời so với đáp án, theo từng cuộc họp và cho cả hệ thống."""

from dataclasses import dataclass

from meety.bench.dataset import Hypothesis, Reference, Segment
from meety.bench.metrics import edit_distance, normalize, number_recall


@dataclass(frozen=True)
class MeetingScore:
    meeting_id: str
    ref_words: int
    word_errors: int
    numbers: int
    numbers_found: float
    speaker_accuracy: float | None
    rtf: float | None

    @property
    def wer(self) -> float:
        return self.word_errors / self.ref_words if self.ref_words else 0.0


@dataclass(frozen=True)
class SystemScore:
    system: str
    meetings: int
    wer: float
    number_recall: float | None
    speaker_accuracy: float | None
    rtf: float | None


def _overlap(a: Segment, b: Segment) -> float:
    return max(0.0, min(a.end_s, b.end_s) - max(a.start_s, b.start_s))


def _same_speaker(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


def speaker_accuracy(reference: list[Segment], hypothesis: list[Segment]) -> float | None:
    """Tỉ lệ lượt nói của đáp án được gắn đúng tên người nói.

    Mỗi lượt của đáp án được so với lượt của bản chép trùng thời gian nhiều nhất.
    Trả về None khi bản chép không gắn người nói hoặc đáp án không có tên người nói.
    """
    labelled = [u for u in reference if u.speaker]
    hyp = [h for h in hypothesis if h.speaker and h.end_s > h.start_s]
    if not labelled or not hyp:
        return None
    correct = 0
    for ref in labelled:
        best = max(hyp, key=lambda h: _overlap(ref, h))
        if _overlap(ref, best) > 0 and _same_speaker(ref.speaker, best.speaker):
            correct += 1
    return correct / len(labelled)


def score_meeting(reference: Reference, hypothesis: Hypothesis) -> MeetingScore:
    ref_words = normalize(reference.text)
    hyp_words = normalize(hypothesis.text)
    rtf = None
    if hypothesis.elapsed_s is not None and reference.duration_s > 0:
        rtf = hypothesis.elapsed_s / reference.duration_s
    return MeetingScore(
        meeting_id=reference.meeting_id,
        ref_words=len(ref_words),
        word_errors=edit_distance(ref_words, hyp_words),
        numbers=len(reference.numbers),
        numbers_found=number_recall(reference.numbers, hypothesis.text) * len(reference.numbers),
        speaker_accuracy=speaker_accuracy(reference.utterances, hypothesis.utterances),
        rtf=rtf,
    )


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def aggregate(system: str, scores: list[MeetingScore]) -> SystemScore:
    """Gộp điểm các cuộc họp. WER và số liệu tính theo tổng (cuộc họp dài nặng hơn)."""
    words = sum(s.ref_words for s in scores)
    numbers = sum(s.numbers for s in scores)
    return SystemScore(
        system=system,
        meetings=len(scores),
        wer=sum(s.word_errors for s in scores) / words if words else 0.0,
        number_recall=sum(s.numbers_found for s in scores) / numbers if numbers else None,
        speaker_accuracy=_mean(
            [s.speaker_accuracy for s in scores if s.speaker_accuracy is not None]
        ),
        rtf=_mean([s.rtf for s in scores if s.rtf is not None]),
    )


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def render_table(results: list[SystemScore]) -> str:
    """Bảng Markdown, WER thấp nhất lên đầu."""
    lines = [
        "| Hệ thống | Cuộc họp | WER ↓ | Số liệu đúng ↑ | Người nói đúng ↑ | RTF ↓ |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in sorted(results, key=lambda r: r.wer):
        rtf = "—" if r.rtf is None else f"{r.rtf:.2f}"
        lines.append(
            f"| {r.system} | {r.meetings} | {_pct(r.wer)} | {_pct(r.number_recall)} "
            f"| {_pct(r.speaker_accuracy)} | {rtf} |"
        )
    return "\n".join(lines)
