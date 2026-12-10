"""Chỉ số chấm bản chép lời tiếng Việt.

- `normalize`: tách từ, viết thường, chuẩn hoá Unicode (NFC) và cách viết số,
  để "1.500.000", "1,500,000" và "1500000" được coi là một.
- `word_error_rate`: tỉ lệ lỗi từ (WER) sau khi chuẩn hoá.
- `number_recall`: tỉ lệ con số trong đáp án xuất hiện trong bản chép.

Giới hạn hiện tại: số đọc thành chữ ("một triệu rưỡi") chưa được đổi thành chữ số.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

_TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def canonical_number(token: str) -> str:
    """Đưa một số về dạng chung: không dấu phân cách hàng nghìn, dấu thập phân là '.'.

    Quy ước: nhóm đúng 3 chữ số sau dấu phân cách là hàng nghìn ("1.500", "1,500" -> "1500");
    còn lại là thập phân ("1,6", "1.6" -> "1.6"). Có cả '.' và ',' thì dấu đứng sau là thập phân.
    """
    if "." in token and "," in token:
        decimal = "." if token.rfind(".") > token.rfind(",") else ","
        thousands = "," if decimal == "." else "."
        return token.replace(thousands, "").replace(decimal, ".")
    for sep in (".", ","):
        if sep in token:
            parts = token.split(sep)
            if len(parts) > 2 or len(parts[1]) == 3:
                return "".join(parts)
            return f"{parts[0]}.{parts[1]}"
    return token


def normalize(text: str) -> list[str]:
    """Tách văn bản thành các từ đã chuẩn hoá, bỏ dấu câu."""
    text = unicodedata.normalize("NFC", text).lower()
    return [canonical_number(tok) if tok[0].isdigit() else tok for tok in _TOKEN_RE.findall(text)]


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
    """Các con số trong văn bản, ở dạng chung."""
    return [canonical_number(n) for n in _NUMBER_RE.findall(unicodedata.normalize("NFC", text))]


def number_recall(reference_numbers: Iterable[str], hypothesis: str) -> float:
    """Tỉ lệ con số của đáp án có trong bản chép (tính cả số lần xuất hiện)."""
    expected = Counter(canonical_number(n) for n in reference_numbers)
    if not expected:
        return 1.0
    found = Counter(extract_numbers(hypothesis))
    matched = sum(min(count, found[n]) for n, count in expected.items())
    return matched / sum(expected.values())
