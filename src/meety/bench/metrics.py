"""Chỉ số chấm bản chép lời tiếng Việt.

- `normalize`: tách từ, viết thường, chuẩn hoá Unicode (NFC), đổi mọi con số sang cách đọc
  ("120 kg" và "một trăm hai mươi ki lô gam" là một).
- `word_error_rate`: tỉ lệ lỗi từ (WER) sau khi chuẩn hoá.
- `number_recall`: tỉ lệ con số trong đáp án xuất hiện trong bản chép, dù viết bằng số hay chữ.
"""

from collections import Counter
from collections.abc import Iterable

from meety.spoken import (
    canonical_number,
    count_phrase,
    number_phrases,
    spoken_clauses,
    spoken_words,
)

__all__ = [
    "canonical_number",
    "edit_distance",
    "extract_numbers",
    "normalize",
    "number_recall",
    "word_error_rate",
]


def normalize(text: str) -> list[str]:
    """Tách văn bản thành các từ đã chuẩn hoá, số viết thành chữ, bỏ dấu câu."""
    return spoken_words(text)


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    """Số lần thay, xoá, chèn từ ít nhất để biến `ref` thành `hyp`."""
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, start=1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, start=1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Số lần thay, xoá, chèn từ chia cho số từ của đáp án."""
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)


def extract_numbers(text: str) -> list[str]:
    """Các con số trong văn bản, giữ cách viết; ngày, giờ, phần trăm tính là một."""
    return number_phrases(text)


def number_recall(reference_numbers: Iterable[str], hypothesis: str) -> float:
    """Tỉ lệ con số của đáp án có trong bản chép (tính cả số lần xuất hiện)."""
    expected = Counter(tuple(spoken_words(n)) for n in reference_numbers)
    if not expected:
        return 1.0
    clauses = spoken_clauses(hypothesis)
    matched = sum(
        min(count, sum(count_phrase(c, list(p)) for c in clauses)) for p, count in expected.items()
    )
    return matched / sum(expected.values())
