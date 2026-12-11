"""Đổi số sang cách đọc tiếng Việt: "335.000" -> "ba trăm ba mươi lăm nghìn".

Dùng ở hai nơi:
- Tạo ghi âm giả: đưa câu đã viết số thành chữ cho giọng máy, để nó không đọc sai ngày,
  giờ, số tiền.
- Chấm chép lời: model chép lời lúc viết "120 kg", lúc viết "một trăm hai mươi ki lô gam".
  Đổi cả đáp án lẫn bản chép về dạng chữ rồi mới so, để hai cách viết được coi là một.
"""

import re
import unicodedata

DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
SCALES = ["", "nghìn", "triệu", "tỷ"]

# Cách đọc khác nhau của cùng một số: đưa về một dạng trước khi so.
VARIANTS = {
    "lăm": "năm",
    "mốt": "một",
    "tư": "bốn",
    "lẻ": "linh",
    "ngàn": "nghìn",
    "tỉ": "tỷ",
    "kilogram": "kg",
    "kilôgam": "kg",
    "kilôgram": "kg",
}


def _tens(n: int, full: bool) -> list[str]:
    """Đọc 0–99. `full`: số đứng sau hàng trăm (05 đọc là "linh năm")."""
    tens, unit = divmod(n, 10)
    if tens == 0:
        if unit == 0:
            return []
        return (["linh"] if full else []) + [DIGITS[unit]]
    words = ["mười"] if tens == 1 else [DIGITS[tens], "mươi"]
    if unit == 1 and tens > 1:
        words.append("mốt")
    elif unit == 4 and tens > 1:
        words.append("tư")
    elif unit == 5:
        words.append("lăm")
    elif unit:
        words.append(DIGITS[unit])
    return words


def _hundreds(n: int, full: bool) -> list[str]:
    """Đọc 0–999. `full`: nhóm không đứng đầu, nên 50 đọc là "không trăm năm mươi"."""
    hundreds, rest = divmod(n, 100)
    if hundreds == 0 and not full:
        return _tens(rest, full=False)
    return [DIGITS[hundreds], "trăm"] + _tens(rest, full=True)


def read_integer(n: int) -> str:
    if n == 0:
        return "không"
    groups = []
    while n:
        n, group = divmod(n, 1000)
        groups.append(group)
    words: list[str] = []
    top = len(groups) - 1
    for i in range(top, -1, -1):
        group = groups[i]
        if group == 0:
            continue
        words += _hundreds(group, full=i < top)
        if SCALES[i]:
            words.append(SCALES[i])
    return " ".join(words)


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


def read_number(token: str) -> str:
    """Đọc một số: "335.000" -> "ba trăm ba mươi lăm nghìn", "8,5" -> "tám phẩy năm"."""
    whole, _, frac = canonical_number(token).partition(".")
    words = read_integer(int(whole))
    if not frac:
        return words
    frac_words = (
        " ".join(DIGITS[int(d)] for d in frac) if frac.startswith("0") else read_integer(int(frac))
    )
    return f"{words} phẩy {frac_words}"


_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")
_HOUR = re.compile(r"\b(\d{1,2})h(\d{2})?\b")
_PERCENT = re.compile(r"(\d+(?:,\d+)?)\s*%")
_KG = re.compile(r"(\d)\s*kg\b")
_RANGE = re.compile(r"(\d)-(\d)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# một "con số" khi chấm: cả ngày, giờ, phần trăm, "397 triệu" là một cụm
_NUMBER_PHRASE = re.compile(
    r"\b\d{1,2}/\d{1,2}(?:/\d{4})?\b|\b\d{1,2}h(?:\d{2})?\b"
    r"|\d+(?:[.,]\d+)*(?:\s*%|\s+(?:nghìn|ngàn|triệu|tỷ|tỉ)\b)?"
)


def _date(m: re.Match) -> str:
    day, month, year = m.group(1), m.group(2), m.group(3)
    words = f"{read_integer(int(day))} tháng {read_integer(int(month))}"
    return words + (f" năm {read_integer(int(year))}" if year else "")


def _hour(m: re.Match) -> str:
    words = f"{read_integer(int(m.group(1)))} giờ"
    return words + (f" {read_integer(int(m.group(2)))}" if m.group(2) else "")


def _number(m: re.Match) -> str:
    return read_number(m.group(0))


def spoken(text: str) -> str:
    """Viết lại mọi con số trong câu thành chữ, như khi đọc to."""
    text = _DATE.sub(_date, text)
    text = _HOUR.sub(_hour, text)
    text = _PERCENT.sub(lambda m: f"{m.group(1)} phần trăm", text)
    text = _KG.sub(r"\1 ki lô gam", text)
    text = _RANGE.sub(r"\1 \2", text)
    return _NUMBER.sub(_number, text)


_WORD = re.compile(r"[^\W_]+")
_KILO = re.compile(r"\bki\s*-?\s*lô\s*-?\s*(gam|gram)\b|\bkg\b")


def _words(spoken_text: str) -> list[str]:
    text = _KILO.sub(" kg ", unicodedata.normalize("NFC", spoken_text).lower())
    return [VARIANTS.get(w, w) for w in _WORD.findall(text)]


def spoken_words(text: str) -> list[str]:
    """Các từ của câu ở dạng đọc, viết thường, đã gộp các cách đọc khác nhau của một số."""
    return _words(spoken(text))


def spoken_clauses(text: str) -> list[list[str]]:
    """Như `spoken_words` nhưng tách theo dấu câu, để "350 nghìn. Hai..." không dính thành
    một số dài. Số đã được viết thành chữ trước khi tách, nên dấu phẩy thập phân không bị cắt."""
    return [w for part in re.split(r"[.,;:!?…\n]", spoken(text)) if (w := _words(part))]


# "không" vừa là số 0 vừa là "không" thường ("trước 20/01 không?"): không tính là từ số
NUMBER_WORDS = set(DIGITS[1:]) | {"mười", "mươi", "trăm", "nghìn", "triệu", "tỷ", "linh", "phẩy"}
NUMBER_WORDS |= {v for k, v in VARIANTS.items() if k in {"lăm", "mốt", "tư", "lẻ", "ngàn", "tỉ"}}


def number_phrases(text: str) -> list[str]:
    """Các con số trong câu, giữ nguyên cách viết; ngày, giờ, phần trăm tính là một."""
    return _NUMBER_PHRASE.findall(unicodedata.normalize("NFC", text))


def _continues(words: list[str], i: int) -> bool:
    """Từ ở vị trí i có nối dài con số đứng trước không. "một" theo sau là từ thường thì
    nghĩa là "mỗi" ("335 nghìn một kg"), không phải hàng đơn vị."""
    if i >= len(words) or words[i] not in NUMBER_WORDS:
        return False
    if words[i] == "một":
        return i + 1 < len(words) and words[i + 1] in NUMBER_WORDS
    return True


def count_phrase(words: list[str], phrase: list[str]) -> int:
    """Số lần cụm số xuất hiện trọn vẹn: không dính vào một số dài hơn ("hai mươi" trong
    "hai mươi bảy" không tính)."""
    n, count, i = len(phrase), 0, 0
    while i + n <= len(words):
        if (
            words[i : i + n] == phrase
            and (i == 0 or words[i - 1] not in NUMBER_WORDS)
            and not _continues(words, i + n)
        ):
            count += 1
            i += n
        else:
            i += 1
    return count
