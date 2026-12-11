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
SCALES = ["nghìn", "triệu", "tỷ"]

# Cách viết khác nhau của cùng một từ: đưa về một dạng trước khi so.
VARIANTS = {
    "nhăm": "lăm",
    "ngàn": "nghìn",
    "tỉ": "tỷ",
    "kilogram": "kg",
    "kilôgam": "kg",
    "kilôgram": "kg",
}
# Chỉ đổi khi đứng sau "mươi" ("hai mươi một" = "hai mươi mốt"); đứng riêng thì "tư" trong
# "đầu tư", "mốt" trong "ngày mốt" là từ thường.
AFTER_TENS = {"một": "mốt", "bốn": "tư"}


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
        words += _scale(i)
    return " ".join(words)


def _scale(i: int) -> list[str]:
    """Tên hàng của nhóm thứ i (đếm từ 0 ở hàng đơn vị): nghìn, triệu, tỷ, nghìn tỷ, triệu tỷ..."""
    if i == 0:
        return []
    return [SCALES[(i - 1) % 3]] + ["tỷ"] * ((i - 1) // 3)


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
            # "0,125" là số thập phân: không ai viết hàng nghìn bắt đầu bằng 0
            if len(parts) > 2 or (len(parts[1]) == 3 and parts[0] != "0"):
                return "".join(parts)
            return f"{parts[0]}.{parts[1]}"
    return token


def read_digits(token: str) -> str:
    return " ".join(DIGITS[int(d)] for d in token if d.isdigit())


def read_number(token: str) -> str:
    """Đọc một số: "335.000" -> "ba trăm ba mươi lăm nghìn", "8,5" -> "tám phẩy năm".

    Chuỗi số liền bắt đầu bằng 0 hoặc dài từ 10 chữ số (số điện thoại, mã đơn) đọc từng chữ số.
    """
    if token.isdigit() and ((len(token) > 1 and token[0] == "0") or len(token) >= 10):
        return read_digits(token)
    whole, _, frac = canonical_number(token).partition(".")
    words = read_integer(int(whole))
    if not frac:
        return words
    frac_words = (
        " ".join(DIGITS[int(d)] for d in frac) if frac.startswith("0") else read_integer(int(frac))
    )
    return f"{words} phẩy {frac_words}"


_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")
_HOUR = re.compile(r"\b(\d{1,2})h(\d{2})?(?:ph|p)?\b")
_PERCENT = re.compile(r"(\d+(?:,\d+)?)\s*%")
_KG = re.compile(r"(\d)\s*kg\b")
# viết tắt hay gặp: 59k, 2tr, 30p
_ABBR = re.compile(r"(\d)\s*(k|tr|ph|p)\b")
_ABBR_WORDS = {"k": "nghìn", "tr": "triệu", "ph": "phút", "p": "phút"}
# "20-25", "hoà 2-2": hai số riêng, ngắt bằng dấu phẩy để không dính thành một số dài
_RANGE = re.compile(r"(\d)\s*-\s*(\d)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# một "con số" khi chấm: cả ngày, giờ, phần trăm, "397 triệu", "59k" là một cụm
_NUMBER_PHRASE = re.compile(
    r"\b\d{1,2}/\d{1,2}(?:/\d{4})?\b|\b\d{1,2}h(?:\d{2})?\b"
    r"|\d+(?:[.,]\d+)*(?:\s*%|\s*(?:nghìn|ngàn|triệu|tỷ|tỉ|k|tr)\b)?"
)


def _date(m: re.Match) -> str:
    day, month, year = m.group(1), m.group(2), m.group(3)
    words = f"{read_integer(int(day))} tháng {read_integer(int(month))}"
    return words + (f" năm {read_integer(int(year))}" if year else "")


def _hour(m: re.Match) -> str:
    words = f"{read_integer(int(m.group(1)))} giờ"
    return words + (f" {read_integer(int(m.group(2)))}" if m.group(2) else "")


def _number(m: re.Match) -> str:
    words = read_number(m.group(0))
    # số dính vào chữ ("30cm"): chèn khoảng trắng để không thành "ba mươicm"
    before = m.string[m.start() - 1 : m.start()]
    after = m.string[m.end() : m.end() + 1]
    return (" " if before.isalpha() else "") + words + (" " if after.isalpha() else "")


def spoken(text: str) -> str:
    """Viết lại mọi con số trong câu thành chữ, như khi đọc to."""
    text = _DATE.sub(_date, text)
    text = _HOUR.sub(_hour, text)
    text = _PERCENT.sub(lambda m: f"{m.group(1)} phần trăm", text)
    text = _KG.sub(r"\1 ki lô gam", text)
    text = _ABBR.sub(lambda m: f"{m.group(1)} {_ABBR_WORDS[m.group(2)]}", text)
    text = _RANGE.sub(r"\1, \2", text)
    return _NUMBER.sub(_number, text)


_WORD = re.compile(r"[^\W_]+")
_KILO = re.compile(r"\bki\s*-?\s*lô\s*-?\s*(gam|gram)\b|\bkg\b")


def _words(spoken_text: str) -> list[str]:
    text = _KILO.sub(" kg ", unicodedata.normalize("NFC", spoken_text).lower())
    out: list[str] = []
    for w in _WORD.findall(text):
        w = VARIANTS.get(w, w)
        if out and out[-1] == "mươi":
            w = AFTER_TENS.get(w, w)
        elif w == "lẻ" and out and out[-1] in ("trăm", *SCALES):
            w = "linh"
        out.append(w)
    return out


def spoken_words(text: str) -> list[str]:
    """Các từ của câu ở dạng đọc, viết thường, đã gộp các cách đọc khác nhau của một số."""
    return _words(spoken(text))


def spoken_clauses(text: str) -> list[list[str]]:
    """Như `spoken_words` nhưng tách theo dấu câu, để "350 nghìn. Hai..." không dính thành
    một số dài. Số đã được viết thành chữ trước khi tách, nên dấu phẩy thập phân không bị cắt."""
    return [w for part in re.split(r"[.,;:!?…\n]", spoken(text)) if (w := _words(part))]


# Từ nối: sau chúng, một chữ số vẫn thuộc cùng con số ("hai mươi | bảy", "hai nghìn | ba trăm").
JOINERS = {"mươi", "mười", "trăm", "linh", "phẩy", *SCALES}
# Từ luôn nối dài con số đứng trước ("hai | trăm", "hai | triệu", "hai triệu | rưỡi").
EXTENDERS = {"mươi", "trăm", "linh", "phẩy", "rưỡi", *SCALES}
# Chỉ là hàng đơn vị khi đứng sau "mươi" / "mười".
UNIT_ONLY = {"mốt", "tư", "lăm"}
# Chữ số nhưng cũng là từ thường: "năm" (năm tháng), "một" (mỗi: "335 nghìn một kg"),
# "không". Chỉ nối dài con số khi ngay sau là một hàng ("năm trăm", "không trăm").
AMBIGUOUS = {"một", "năm", "không"}


def number_phrases(text: str) -> list[str]:
    """Các con số trong câu, giữ nguyên cách viết; ngày, giờ, phần trăm tính là một."""
    return _NUMBER_PHRASE.findall(unicodedata.normalize("NFC", text))


def _continues_right(words: list[str], i: int) -> bool:
    """Từ ở vị trí i có nối dài con số kết thúc ở i - 1 không."""
    if i >= len(words):
        return False
    w, last = words[i], words[i - 1]
    if w in EXTENDERS:
        return True
    if w in UNIT_ONLY:
        return last in ("mươi", "mười")
    if w in DIGITS:
        if last not in JOINERS:
            return False  # "3 4 người", "năm 2026": hai số đứng cạnh nhau
        if w in AMBIGUOUS:
            return i + 1 < len(words) and words[i + 1] in EXTENDERS
        return True
    return False


def _continues_left(words: list[str], i: int) -> bool:
    """Con số bắt đầu ở i có phải đuôi của một số dài hơn không ("mười | hai", "trăm | hai")."""
    return i > 0 and words[i - 1] in JOINERS


def count_phrase(words: list[str], phrase: list[str]) -> int:
    """Số lần cụm số xuất hiện trọn vẹn: không dính vào một số dài hơn ("hai mươi" trong
    "hai mươi bảy" không tính, trong "hai mươi năm" thì tính)."""
    n, count, i = len(phrase), 0, 0
    while i + n <= len(words):
        if (
            words[i : i + n] == phrase
            and not _continues_left(words, i)
            and not _continues_right(words, i + n)
        ):
            count += 1
            i += n
        else:
            i += 1
    return count
