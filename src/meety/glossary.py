"""Sửa tên riêng bị chép sai dấu: "lãng hạ" -> "Láng Hạ", "hoàng kiếm" -> "Hoàn Kiếm".

Bộ chép lời nghe đúng âm nhưng hay sai dấu ở tên riêng. Tên sai thì tìm kiếm theo từ khoá và
biên bản đều hỏng. Cách sửa: so từng cụm cùng số âm tiết với danh sách tên đã biết.

Luật so khắt khe để không sửa nhầm câu thường:
- Tên cửa hàng: mọi âm tiết trùng nhau sau khi bỏ hết dấu ("lãng hạ" = "Láng Hạ"); riêng
  một âm tiết được lệch "n" / "ng" ở cuối ("hoàng" = "hoàn"), lỗi nghe hay gặp nhất.
  "nhu cầu giảm" không thành "nhu Cầu Giấy": "giam" khác "giay".
- Tên món: ghép từ từ thường ("cà phê đen" ~ "cà phê đến"), nên chỉ sửa khi chỉ sai dấu
  thanh, còn dấu mũ, dấu móc, chữ đ phải đúng ("trà đáo" -> "trà đào", "cà phê đến" giữ nguyên).

Chỉ dùng tên từ hai âm tiết trở lên. Tên người không đưa vào: "Gia Hân" bỏ dấu trùng
"gia hạn", "Minh" trùng "mình".
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from meety.text import strip_accents

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
# huyền, sắc, ngã, hỏi, nặng
_TONES = {"\u0300", "\u0301", "\u0303", "\u0309", "\u0323"}


def strip_tones(text: str) -> str:
    """Bỏ dấu thanh, giữ dấu mũ, dấu móc, chữ đ: "đến" -> "đên", "đào" -> "đao"."""
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in decomposed if c not in _TONES))


@dataclass(frozen=True)
class Term:
    text: str
    proper: bool = True  # tên cửa hàng: so khi bỏ hết dấu; món: chỉ bỏ dấu thanh

    @property
    def syllables(self) -> int:
        return len(self.text.split())

    def keys(self, text: str) -> list[str]:
        fold = strip_accents if self.proper else strip_tones
        return [fold(w).lower() for w in text.split()]


def _n_ng(a: str, b: str) -> bool:
    """Hai âm tiết chỉ khác "n" / "ng" ở cuối."""
    return (a + "g" == b and a.endswith("n")) or (b + "g" == a and b.endswith("n"))


def same_term(term: Term, original: str) -> bool:
    heard, want = term.keys(original), term.keys(term.text)
    if heard == want:
        return True
    if not term.proper:
        return False
    diffs = [(h, w) for h, w in zip(heard, want, strict=True) if h != w]
    return len(diffs) == 1 and _n_ng(*diffs[0])


def _replacement(term: Term, original: str) -> str:
    if term.proper or not original[:1].islower():
        return term.text
    return term.text[0].lower() + term.text[1:]


def fix_terms(text: str, terms: Iterable[Term]) -> str:
    terms = sorted((t for t in terms if t.syllables >= 2), key=lambda t: -t.syllables)
    if not terms:
        return text
    text = unicodedata.normalize("NFC", text)
    words = list(_WORD.finditer(text))
    out, pos, i = [], 0, 0
    while i < len(words):
        for term in terms:
            n = term.syllables
            window = words[i : i + n]
            if len(window) < n:
                continue
            # các âm tiết phải liền nhau, chỉ cách bằng khoảng trắng
            gaps = [text[a.end() : b.start()] for a, b in zip(window, window[1:], strict=False)]
            if any(g.strip() for g in gaps):
                continue
            original = text[window[0].start() : window[-1].end()]
            if same_term(term, original):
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
