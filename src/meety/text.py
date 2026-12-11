"""Xử lý chữ tiếng Việt dùng chung."""

import re
import unicodedata


def strip_accents(text: str) -> str:
    """Bỏ dấu tiếng Việt: 'Đống Đa' -> 'Dong Da'."""
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


# Âm tiết hay gặp trong câu hỏi nhưng không giúp tìm đoạn hội thoại (đã bỏ dấu). Không bỏ
# những âm tiết trùng với từ có nghĩa sau khi bỏ dấu, ví dụ "may" (máy), "ban" (bán).
STOPWORDS = {
    "a", "ai", "bao", "cho", "chua", "co", "cua", "cuoc", "da", "di", "dau", "day", "de",
    "den", "do", "duoc", "gi", "hay", "hoi", "hop", "khi", "khong", "la", "lam", "luc", "ma",
    "minh", "nao", "nay", "ne", "nhe", "nhieu", "nhung", "no", "oi", "ra", "roi", "sao", "se",
    "tai", "the", "thi", "trong", "tu", "va", "ve", "vay", "vi", "voi",
}  # fmt: skip


def search_terms(text: str) -> list[str]:
    """Âm tiết dùng để tìm theo từ khoá: viết thường, bỏ dấu, bỏ âm tiết phổ biến."""
    words = re.findall(r"[a-z0-9]+", strip_accents(text).lower())
    return [w for w in dict.fromkeys(words) if w not in STOPWORDS]
