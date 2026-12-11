"""Sửa tên riêng bị chép sai dấu: "lãng hạ" -> "Láng Hạ", "hoàng kiếm" -> "Hoàn Kiếm".

Bộ chép lời nghe đúng âm nhưng hay sai dấu hoặc lệch một chữ ở tên riêng. Tên sai thì tìm
kiếm theo từ khoá và biên bản đều hỏng. Cách sửa: so từng cụm cùng số âm tiết với danh sách
tên đã biết (cửa hàng, món), sau khi bỏ dấu và viết thường:
- bằng nhau -> thay bằng tên đúng;
- lệch đúng một chữ cái, tên dài từ 8 chữ cái trở lên, cùng chữ cái đầu -> cũng thay.

Chỉ dùng tên từ hai âm tiết trở lên. Tên người không đưa vào: "Gia Hân" bỏ dấu trùng
"gia hạn", "Minh" trùng "mình".
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from meety.text import strip_accents

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
FUZZY_MIN_LEN = 8


@dataclass(frozen=True)
class Term:
    text: str
    proper: bool = True  # tên riêng: viết hoa đúng như danh sách; món: giữ chữ hoa đầu câu

    @property
    def key(self) -> str:
        return strip_accents(self.text).lower()

    @property
    def syllables(self) -> int:
        return len(self.text.split())


def _close(a: str, b: str) -> bool:
    """Lệch đúng một chữ cái (thêm, bớt hoặc thay)."""
    if abs(len(a) - len(b)) > 1 or a[0] != b[0]:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


def _replacement(term: Term, original: str) -> str:
    if term.proper or not original[:1].islower():
        return term.text
    return term.text[0].lower() + term.text[1:]


def fix_terms(text: str, terms: Iterable[Term]) -> str:
    terms = [t for t in terms if t.syllables >= 2]
    if not terms:
        return text
    words = list(_WORD.finditer(text))
    out, pos, i = [], 0, 0
    while i < len(words):
        for term in sorted(terms, key=lambda t: -t.syllables):
            n = term.syllables
            window = words[i : i + n]
            if len(window) < n:
                continue
            # các âm tiết phải liền nhau, chỉ cách bằng khoảng trắng
            gaps = [text[a.end() : b.start()] for a, b in zip(window, window[1:], strict=False)]
            if any(g.strip() for g in gaps):
                continue
            original = text[window[0].start() : window[-1].end()]
            key = strip_accents(original).lower()
            if key == term.key or (len(term.key) >= FUZZY_MIN_LEN and _close(key, term.key)):
                out.append(text[pos : window[0].start()])
                out.append(_replacement(term, original))
                pos = window[-1].end()
                i += n
                break
        else:
            i += 1
    out.append(text[pos:])
    return "".join(out)


STORE_PREFIX = "Cà Phê Mây "


def load_terms(database_url: str) -> list[Term]:
    """Tên cửa hàng và món từ dữ liệu công ty giả; lỗi kết nối thì trả danh sách rỗng."""
    import psycopg

    try:
        with psycopg.connect(database_url, connect_timeout=3) as conn:
            stores = [r[0] for r in conn.execute("SELECT name FROM company.stores").fetchall()]
            products = [r[0] for r in conn.execute("SELECT name FROM company.products").fetchall()]
    except psycopg.Error:
        return []
    return [Term(s.removeprefix(STORE_PREFIX)) for s in stores] + [
        Term(p, proper=False) for p in products
    ]
