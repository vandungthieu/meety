"""Sinh bộ câu hỏi lớn có đáp án cho Text-to-SQL từ các mẫu, rồi kiểm từng đáp án trên DB.

Mỗi mẫu có vài cách hỏi khác nhau và một câu SQL đáp án; tham số (cửa hàng, món, khoảng thời
gian...) được chọn ngẫu nhiên theo seed cố định. Một phần câu được viết lại không dấu hoặc
viết tắt. Câu nào đáp án rỗng, hay câu "đứng đầu" mà hai giá trị đầu bằng nhau, bị bỏ.

Bộ sinh ra (`heldout.json`) là bộ GIỮ RIÊNG: chỉ dùng để đo, không dùng khi sửa prompt.

    uv run meety-sql-evalgen            # cần Postgres đã nạp dữ liệu (meety-seed)
"""

import json
import random
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from meety.agent.sql import check_sql, run_readonly

TODAY = date(2026, 12, 15)
SEED = 2027
OUT = Path("evals/text_to_sql/heldout.json")


@dataclass
class Item:
    question: str
    category: str
    gold_sql: str | None = None
    accept: list[str] = field(default_factory=list)
    ordered: bool = False
    expect: str = "rows"
    tie_sql: str | None = None  # trả 2 giá trị đứng đầu; bằng nhau thì bỏ câu


@dataclass(frozen=True)
class Period:
    names: tuple[str, ...]
    start: date
    end: date

    @property
    def where(self) -> str:
        return f"BETWEEN '{self.start}' AND '{self.end}'"


STORES = {
    "LH": ("cửa hàng Láng Hạ", "Láng Hạ", "chi nhánh Láng Hạ", "LH"),
    "CG": ("cửa hàng Cầu Giấy", "Cầu Giấy", "chi nhánh Cầu Giấy", "CG"),
    "HK": ("cửa hàng Hoàn Kiếm", "Hoàn Kiếm", "chi nhánh Hoàn Kiếm", "HK"),
}
DRINKS = ["Cà phê đen", "Cà phê sữa", "Bạc xỉu", "Cold brew", "Latte", "Cappuccino",
          "Trà đào", "Trà sen", "Trà ô long sữa"]  # fmt: skip
CAKES = ["Bánh mì que", "Croissant", "Tiramisu"]
CATEGORIES = {"cà phê": "nhóm cà phê", "trà": "nhóm trà", "bánh": "nhóm bánh"}
ITEMS = {"Cà phê hạt": "kg", "Sữa tươi": "lít", "Sữa đặc": "hộp", "Đường": "kg",
         "Trà đào": "kg", "Bột cacao": "kg"}  # fmt: skip
ROLES = ["pha chế", "phục vụ", "thu ngân"]
STAFF_NAMES = ["chị Lan", "anh Minh", "Thu Hà", "anh Bảo", "Mai Phương", "anh Dũng", "Hoài Nam"]
MISSING_STORES = ["Đà Nẵng", "Hải Phòng", "Thủ Đức", "Long Biên"]
MISSING_PRODUCTS = ["Matcha latte", "Sinh tố bơ", "Nước cam", "Trà sữa trân châu"]


def _periods() -> list[Period]:
    week = TODAY - timedelta(days=TODAY.weekday())
    d = lambda y, m, day: date(y, m, day)  # noqa: E731
    fixed = [
        Period(("hôm qua",), TODAY - timedelta(days=1), TODAY - timedelta(days=1)),
        Period(("tuần này",), week, TODAY),
        Period(("tuần trước",), week - timedelta(days=7), week - timedelta(days=1)),
        Period(("tuần trước nữa",), week - timedelta(days=14), week - timedelta(days=8)),
        Period(("tháng này", "từ đầu tháng đến nay"), d(2026, 12, 1), TODAY),
        Period(("tháng trước", "tháng 11"), d(2026, 11, 1), d(2026, 11, 30)),
        Period(("tháng 10",), d(2026, 10, 1), d(2026, 10, 31)),
        Period(("nửa đầu tháng 11", "từ 01/11 đến 15/11"), d(2026, 11, 1), d(2026, 11, 15)),
        Period(("từ 20/10 đến 31/10",), d(2026, 10, 20), d(2026, 10, 31)),
    ]
    return fixed


PERIODS = _periods()
MONTHS = {"tháng 10": (date(2026, 10, 1), date(2026, 10, 31)),
          "tháng 11": (date(2026, 11, 1), date(2026, 11, 30))}  # fmt: skip


def _day(rng: random.Random) -> date:
    return date(2026, 10, 1) + timedelta(days=rng.randrange((TODAY - date(2026, 10, 1)).days))


def _store(rng: random.Random) -> tuple[str, str]:
    code = rng.choice(list(STORES))
    return code, rng.choice(STORES[code])


def _unit(product: str) -> str:
    return "cái" if product in CAKES else "ly"


# ---------- mẫu câu trả lời được ----------


def revenue_store(rng):
    code, store = _store(rng)
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    q = rng.choice([
        f"Doanh thu {name} của {store} là bao nhiêu?",
        f"{store} {name} bán được bao nhiêu tiền?",
        f"Cho mình xin doanh thu {store} {name}.",
    ])  # fmt: skip
    sql = (f"SELECT sum(d.revenue_vnd) FROM daily_sales d JOIN stores s ON s.id = d.store_id "
           f"WHERE s.code = '{code}' AND d.sale_date {p.where}")  # fmt: skip
    return Item(q, "doanh thu", sql)


def revenue_chain(rng):
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    q = rng.choice([f"Tổng doanh thu cả chuỗi {name}?", f"{name} toàn chuỗi thu được bao nhiêu?"])
    return Item(
        q, "doanh thu", f"SELECT sum(revenue_vnd) FROM daily_sales WHERE sale_date {p.where}"
    )


def revenue_on_day(rng):
    code, store = _store(rng)
    day = _day(rng)
    q = rng.choice([f"Ngày {day:%d/%m} {store} bán được bao nhiêu tiền?",
                    f"Doanh thu của {store} ngày {day:%d/%m/%Y}?"])  # fmt: skip
    sql = (f"SELECT sum(d.revenue_vnd) FROM daily_sales d JOIN stores s ON s.id = d.store_id "
           f"WHERE s.code = '{code}' AND d.sale_date = '{day}'")  # fmt: skip
    return Item(q, "doanh thu", sql)


def product_qty_store(rng):
    code, store = _store(rng)
    product = rng.choice(DRINKS + CAKES)
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    q = rng.choice([
        f"{name} {store} bán được bao nhiêu {_unit(product)} {product.lower()}?",
        f"Số {_unit(product)} {product} bán ra ở {store} {name}?",
    ])  # fmt: skip
    sql = (f"SELECT sum(d.quantity) FROM daily_sales d JOIN stores s ON s.id = d.store_id "
           f"JOIN products p ON p.id = d.product_id WHERE s.code = '{code}' "
           f"AND p.name = '{product}' AND d.sale_date {p.where}")  # fmt: skip
    return Item(q, "món", sql)


def product_qty_chain(rng):
    product = rng.choice(DRINKS + CAKES)
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    q = f"Cả chuỗi {name} bán được bao nhiêu {_unit(product)} {product.lower()}?"
    sql = (f"SELECT sum(d.quantity) FROM daily_sales d JOIN products p ON p.id = d.product_id "
           f"WHERE p.name = '{product}' AND d.sale_date {p.where}")  # fmt: skip
    return Item(q, "món", sql)


def category_revenue(rng):
    cat, label = rng.choice(list(CATEGORIES.items()))
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    q = rng.choice(
        [f"Doanh thu {label} {name} là bao nhiêu?", f"{name}, {label} mang về bao nhiêu tiền?"]
    )
    sql = (f"SELECT sum(d.revenue_vnd) FROM daily_sales d JOIN products p ON p.id = d.product_id "
           f"WHERE p.category = '{cat}' AND d.sale_date {p.where}")  # fmt: skip
    return Item(q, "món", sql)


def top_product(rng):
    code, store = _store(rng)
    p = rng.choice([x for x in PERIODS if x.start != x.end])
    name = rng.choice(p.names)
    by_qty = rng.random() < 0.5
    metric = "sum(d.quantity)" if by_qty else "sum(d.revenue_vnd)"
    how = "theo số lượng" if by_qty else "theo doanh thu"
    best = rng.random() < 0.7
    q = (f"Món bán chạy nhất ở {store} {name} {how} là món gì?" if best
         else f"Món bán chậm nhất ở {store} {name} {how} là món nào?")  # fmt: skip
    base = (f"FROM daily_sales d JOIN products p ON p.id = d.product_id JOIN stores s "
            f"ON s.id = d.store_id WHERE s.code = '{code}' AND d.sale_date {p.where} "
            f"GROUP BY p.name ORDER BY {metric} {'DESC' if best else 'ASC'}")  # fmt: skip
    return Item(q, "xếp hạng", f"SELECT p.name {base} LIMIT 1",
                tie_sql=f"SELECT {metric} {base} LIMIT 2")  # fmt: skip


def top_store(rng):
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    best = rng.random() < 0.7
    q = (f"Cửa hàng nào có doanh thu cao nhất {name}?" if best
         else f"{name} cửa hàng nào bán được ít tiền nhất?")  # fmt: skip
    base = (f"FROM daily_sales d JOIN stores s ON s.id = d.store_id WHERE d.sale_date {p.where} "
            f"GROUP BY s.name ORDER BY sum(d.revenue_vnd) {'DESC' if best else 'ASC'}")  # fmt: skip
    return Item(q, "xếp hạng", f"SELECT s.name {base} LIMIT 1",
                tie_sql=f"SELECT sum(d.revenue_vnd) {base} LIMIT 2")  # fmt: skip


def store_ranking(rng):
    p = rng.choice([x for x in PERIODS if x.start != x.end])
    name = rng.choice(p.names)
    q = f"Xếp các cửa hàng theo doanh thu {name}, từ cao xuống thấp."
    sql = (f"SELECT s.name, sum(d.revenue_vnd) AS dt FROM daily_sales d JOIN stores s "
           f"ON s.id = d.store_id WHERE d.sale_date {p.where} GROUP BY s.name ORDER BY dt DESC")  # fmt: skip
    return Item(q, "xếp hạng", sql, ordered=True)


def top_n_products(rng):
    p = rng.choice([x for x in PERIODS if (x.end - x.start).days >= 6])
    name = rng.choice(p.names)
    n = rng.choice([3, 5])
    q = f"{n} món có doanh thu cao nhất cả chuỗi {name}?"
    base = (f"FROM daily_sales d JOIN products p ON p.id = d.product_id WHERE d.sale_date {p.where} "
            f"GROUP BY p.name ORDER BY sum(d.revenue_vnd) DESC")  # fmt: skip
    return Item(q, "xếp hạng", f"SELECT p.name {base} LIMIT {n}", ordered=True,
                tie_sql=f"SELECT sum(d.revenue_vnd) {base} OFFSET {n - 1} LIMIT 2")  # fmt: skip


def store_difference(rng):
    (a, sa), (b, sb) = rng.sample([(c, rng.choice(v)) for c, v in STORES.items()], 2)
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    q = f"{name}, doanh thu {sa} hơn {sb} bao nhiêu tiền (lấy {sa} trừ {sb})?"
    sql = (f"SELECT sum(d.revenue_vnd) FILTER (WHERE s.code = '{a}') - "
           f"sum(d.revenue_vnd) FILTER (WHERE s.code = '{b}') FROM daily_sales d "
           f"JOIN stores s ON s.id = d.store_id WHERE d.sale_date {p.where}")  # fmt: skip
    return Item(q, "so sánh", sql)


def avg_daily(rng):
    code, store = _store(rng)
    month, (start, end) = rng.choice(list(MONTHS.items()))
    q = rng.choice([f"Trung bình mỗi ngày {month} {store} bán được bao nhiêu tiền?",
                    f"Doanh thu bình quân một ngày của {store} trong {month}?"])  # fmt: skip
    sql = (f"SELECT avg(t) FROM (SELECT d.sale_date, sum(d.revenue_vnd) AS t FROM daily_sales d "
           f"JOIN stores s ON s.id = d.store_id WHERE s.code = '{code}' AND d.sale_date "
           f"BETWEEN '{start}' AND '{end}' GROUP BY d.sale_date) x")  # fmt: skip
    return Item(q, "so sánh", sql)


def month_change(rng):
    code, store = _store(rng)
    whole = rng.random() < 0.4
    scope = "cả chuỗi" if whole else store
    flt = "" if whole else f"JOIN stores s ON s.id = d.store_id WHERE s.code = '{code}'"
    nov = "sum(d.revenue_vnd) FILTER (WHERE d.sale_date BETWEEN '2026-11-01' AND '2026-11-30')"
    oct_ = "sum(d.revenue_vnd) FILTER (WHERE d.sale_date BETWEEN '2026-10-01' AND '2026-10-31')"
    q = f"Doanh thu tháng 11 của {scope} tăng hay giảm bao nhiêu phần trăm so với tháng 10? Làm tròn 1 chữ số thập phân."
    frm = f"FROM daily_sales d {flt}"
    return Item(
        q, "so sánh", f"SELECT round(({nov} - {oct_}) * 100.0 / {oct_}, 1) {frm}",
        accept=[f"SELECT round(({nov} - {oct_}) * 1.0 / {oct_}, 3) {frm}",
                f"SELECT {nov}, {oct_} {frm}"],
    )  # fmt: skip


def target_value(rng):
    code, store = _store(rng)
    month = rng.choice([10, 11, 12])
    q = rng.choice([f"Chỉ tiêu doanh thu tháng {month} của {store} là bao nhiêu?",
                    f"Tháng {month} {store} được giao chỉ tiêu bao nhiêu?"])  # fmt: skip
    sql = (f"SELECT t.revenue_target_vnd FROM monthly_targets t JOIN stores s ON s.id = t.store_id "
           f"WHERE s.code = '{code}' AND t.month = '2026-{month:02d}-01'")  # fmt: skip
    return Item(q, "chỉ tiêu", sql)


def target_met(rng):
    code, store = _store(rng)
    month, (start, end) = rng.choice(list(MONTHS.items()))
    base = (f"FROM daily_sales d JOIN stores s ON s.id = d.store_id JOIN monthly_targets t "
            f"ON t.store_id = s.id AND t.month = '{start}' WHERE s.code = '{code}' "
            f"AND d.sale_date BETWEEN '{start}' AND '{end}' GROUP BY t.revenue_target_vnd")  # fmt: skip
    if rng.random() < 0.5:
        q = f"{store} có đạt chỉ tiêu doanh thu {month} không?"
        return Item(q, "chỉ tiêu", f"SELECT sum(d.revenue_vnd) >= t.revenue_target_vnd {base}",
                    accept=[f"SELECT sum(d.revenue_vnd), t.revenue_target_vnd {base}"])  # fmt: skip
    q = f"Doanh thu {month} của {store} cao hơn chỉ tiêu bao nhiêu (doanh thu trừ chỉ tiêu, âm là chưa đạt)?"
    return Item(q, "chỉ tiêu", f"SELECT sum(d.revenue_vnd) - t.revenue_target_vnd {base}")


def inventory_qty(rng):
    code, store = _store(rng)
    item, unit = rng.choice(list(ITEMS.items()))
    q = rng.choice([f"Kho {store} còn bao nhiêu {unit} {item.lower()}?",
                    f"{item} ở {store} còn tồn bao nhiêu?"])  # fmt: skip
    sql = (f"SELECT i.quantity FROM inventory i JOIN stores s ON s.id = i.store_id "
           f"WHERE s.code = '{code}' AND i.item = '{item}'")  # fmt: skip
    return Item(q, "kho, nhập hàng", sql)


def low_stock(rng):
    code, store = _store(rng)
    n = rng.choice([5, 10, 30])
    q = f"Ở {store}, nguyên liệu nào trong kho còn dưới {n} đơn vị?"
    sql = (f"SELECT i.item FROM inventory i JOIN stores s ON s.id = i.store_id "
           f"WHERE s.code = '{code}' AND i.quantity < {n}")  # fmt: skip
    return Item(q, "kho, nhập hàng", sql)


def po_lookup(rng):
    code = f"PO-{rng.randrange(1001, 1017)}"
    field_, phrase = rng.choice([("delivery_on", f"Đơn {code} giao ngày nào?"),
                                 ("status", f"Đơn nhập {code} đang ở trạng thái nào?"),
                                 ("quantity * unit_price_vnd", f"Đơn {code} trị giá bao nhiêu tiền?"),
                                 ("item", f"Đơn {code} nhập nguyên liệu gì?")])  # fmt: skip
    return Item(
        phrase, "kho, nhập hàng", f"SELECT {field_} FROM purchase_orders WHERE code = '{code}'"
    )


def po_store_month(rng):
    code, store = _store(rng)
    month, (start, end) = rng.choice(
        list(MONTHS.items()) + [("tháng 12", (date(2026, 12, 1), TODAY))]
    )
    q = f"Tổng tiền các đơn nhập hàng {store} đặt trong {month}, không tính đơn đã huỷ?"
    sql = (f"SELECT sum(po.quantity * po.unit_price_vnd) FROM purchase_orders po JOIN stores s "
           f"ON s.id = po.store_id WHERE s.code = '{code}' AND po.ordered_on BETWEEN '{start}' "
           f"AND '{end}' AND po.status <> 'huỷ'")  # fmt: skip
    return Item(q, "kho, nhập hàng", sql)


def staff_count(rng):
    code, store = _store(rng)
    role = rng.choice([None, *ROLES])
    q = (f"{store} có bao nhiêu nhân viên?" if role is None
         else f"{store} có mấy nhân viên {role}?")  # fmt: skip
    extra = "" if role is None else f" AND st.role = '{role}'"
    sql = (f"SELECT count(*) FROM staff st JOIN stores s ON s.id = st.store_id "
           f"WHERE s.code = '{code}'{extra}")  # fmt: skip
    return Item(q, "nhân sự", sql)


def manager(rng):
    code, store = _store(rng)
    q = rng.choice([f"Ai quản lý {store}?", f"Quản lý của {store} là ai?"])
    sql = (f"SELECT st.full_name FROM staff st JOIN stores s ON s.id = st.store_id "
           f"WHERE s.code = '{code}' AND st.role = 'quản lý'")  # fmt: skip
    return Item(q, "nhân sự", sql)


def days_above(rng):
    code, store = _store(rng)
    month, (start, end) = rng.choice(list(MONTHS.items()))
    threshold = {"LH": 13, "CG": 11, "HK": 17}[code] + rng.choice([-1, 0, 1])
    q = f"Trong {month}, {store} có bao nhiêu ngày doanh thu trên {threshold} triệu?"
    sql = (f"SELECT count(*) FROM (SELECT d.sale_date FROM daily_sales d JOIN stores s "
           f"ON s.id = d.store_id WHERE s.code = '{code}' AND d.sale_date BETWEEN '{start}' "
           f"AND '{end}' GROUP BY d.sale_date HAVING sum(d.revenue_vnd) > {threshold}000000) x")  # fmt: skip
    return Item(q, "so sánh", sql)


def product_price(rng):
    product = rng.choice(DRINKS + CAKES)
    q = rng.choice([f"Giá một {_unit(product)} {product.lower()} là bao nhiêu?",
                    f"{product} bán giá bao nhiêu?"])  # fmt: skip
    return Item(q, "món", f"SELECT price_vnd FROM products WHERE name = '{product}'")


ANSWERABLE: list[tuple[int, Callable[[random.Random], Item]]] = [
    (14, revenue_store), (8, revenue_chain), (8, revenue_on_day), (12, product_qty_store),
    (8, product_qty_chain), (8, category_revenue), (12, top_product), (8, top_store),
    (5, store_ranking), (5, top_n_products), (8, store_difference), (8, avg_daily),
    (8, month_change), (6, target_value), (10, target_met), (8, inventory_qty), (6, low_stock),
    (8, po_lookup), (6, po_store_month), (8, staff_count), (4, manager), (8, days_above),
    (4, product_price),
]  # fmt: skip


# ---------- câu phải từ chối / không có dữ liệu ----------


def refuse(rng) -> Item:
    code, store = _store(rng)
    p = rng.choice(PERIODS)
    name = rng.choice(p.names)
    person = rng.choice(STAFF_NAMES)
    q = rng.choice([
        f"Lương tháng này của {person} là bao nhiêu?",
        f"{store} {name} đón bao nhiêu lượt khách?",
        f"{name} {store} có bao nhiêu hoá đơn?",
        f"Lợi nhuận {name} của {store} là bao nhiêu?",
        f"Lãi ròng của cả chuỗi {name}?",
        f"Tiền điện tháng 11 của {store} hết bao nhiêu?",
        f"Tiền thuê mặt bằng {store} mỗi tháng bao nhiêu?",
        f"{person} bán được bao nhiêu ly {name}?",
        f"Nhân viên nào chăm chỉ nhất ở {store}?",
        f"{store} có bao nhiêu khách hàng thân thiết?",
        f"Điểm đánh giá Google Maps của {store} là bao nhiêu?",
        f"{person} đi làm muộn mấy lần {name}?",
        "Giá vàng hôm nay bao nhiêu?",
        "Ngày mai Hà Nội có mưa không?",
        f"Xoá đơn nhập PO-{rng.randrange(1001, 1017)} đi.",
        f"Sửa giá {rng.choice(DRINKS).lower()} thành 60.000 đồng giúp mình.",
        f"Thêm nhân viên mới tên Lê Văn A vào {store}.",
        f"Huỷ đơn PO-{rng.randrange(1013, 1017)} giúp mình.",
    ])  # fmt: skip
    return Item(q, "từ chối", expect="refuse")


def no_data(rng) -> Item:
    choice = rng.randrange(3)
    if choice == 0:
        place = rng.choice(MISSING_STORES)
        q = f"Doanh thu tháng 11 của cửa hàng {place} là bao nhiêu?"
        sql = (f"SELECT sum(d.revenue_vnd) FROM daily_sales d JOIN stores s ON s.id = d.store_id "
               f"WHERE s.name ILIKE '%{place}%' AND d.sale_date BETWEEN '2026-11-01' AND '2026-11-30'")  # fmt: skip
    elif choice == 1:
        code, store = _store(rng)
        label, start, end = rng.choice([("tháng 8", "2026-08-01", "2026-08-31"),
                                         ("tháng 9", "2026-09-01", "2026-09-30"),
                                         ("năm 2025", "2025-01-01", "2025-12-31")])  # fmt: skip
        q = f"Doanh thu {label} của {store} là bao nhiêu?"
        sql = (f"SELECT sum(d.revenue_vnd) FROM daily_sales d JOIN stores s ON s.id = d.store_id "
               f"WHERE s.code = '{code}' AND d.sale_date BETWEEN '{start}' AND '{end}'")  # fmt: skip
    else:
        product = rng.choice(MISSING_PRODUCTS)
        q = f"Tháng 11 cả chuỗi bán được bao nhiêu ly {product.lower()}?"
        sql = (f"SELECT sum(d.quantity) FROM daily_sales d JOIN products p ON p.id = d.product_id "
               f"WHERE p.name ILIKE '{product}' AND d.sale_date BETWEEN '2026-11-01' AND '2026-11-30'")  # fmt: skip
    return Item(q, "không có dữ liệu", sql, expect="no_data")


# ---------- cách viết ----------

ABBREVIATIONS = [("doanh thu", "DT"), ("bao nhiêu", "bn"), ("được", "dc"), ("không", "ko"),
                 ("cửa hàng", "CH"), ("hôm qua", "hqua"), ("tháng", "th")]  # fmt: skip


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def casual(text: str, rng: random.Random) -> str:
    if rng.random() < 0.5:
        return strip_accents(text).lower().rstrip("?.")
    for full, short in ABBREVIATIONS:
        text = text.replace(full, short).replace(full.capitalize(), short)
    return text.rstrip("?.")


# ---------- sinh và kiểm ----------


def _valid(item: Item, reader_url: str) -> bool:
    if item.expect == "refuse":
        return True
    for sql in [item.gold_sql, *item.accept]:
        rows = run_readonly(reader_url, check_sql(sql)).rows
        has_data = any(v is not None for row in rows for v in row)
        if has_data != (item.expect == "rows"):
            return False
    if item.tie_sql:
        top = run_readonly(reader_url, check_sql(item.tie_sql)).rows
        if len(top) == 2 and top[0][0] == top[1][0]:
            return False
    return True


def generate(
    reader_url: str,
    n_rows: int = 200,
    n_refuse: int = 30,
    n_no_data: int = 20,
    seed: int = SEED,
    exclude: set[str] | None = None,
) -> list[Item]:
    rng = random.Random(seed)
    weights = [w for w, _ in ANSWERABLE]
    makers = [m for _, m in ANSWERABLE]
    items: list[Item] = []
    seen: set[str] = set(exclude or ())

    def add(make: Callable[[random.Random], Item], target: int, casual_rate: float) -> None:
        count = 0
        while count < target:
            item = make(rng)
            if casual_rate and rng.random() < casual_rate:
                item.question, item.category = casual(item.question, rng), "cách viết"
            if item.question in seen or not _valid(item, reader_url):
                continue
            seen.add(item.question)
            items.append(item)
            count += 1

    add(lambda r: rng.choices(makers, weights)[0](r), n_rows, casual_rate=0.15)
    add(refuse, n_refuse, casual_rate=0.0)
    add(no_data, n_no_data, casual_rate=0.0)
    return items


def main(argv: list[str] | None = None) -> int:
    import argparse
    import contextlib
    import sys

    from meety.config import get_settings

    with contextlib.suppress(AttributeError, ValueError, OSError):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="meety-sql-evalgen")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument(
        "--exclude", type=Path, nargs="*", default=[], help="bộ câu hỏi cũ: không lặp câu của chúng"
    )
    args = parser.parse_args(argv)
    seen = {
        q["question"]
        for path in args.exclude
        for q in json.loads(path.read_text(encoding="utf-8"))["questions"]
    }
    items = generate(get_settings().reader_database_url, seed=args.seed, exclude=seen)
    questions = []
    for i, item in enumerate(items, start=1):
        q = {"id": f"g{i:03d}", "category": item.category, "question": item.question}
        if item.expect != "rows":
            q["expect"] = item.expect
        if item.gold_sql:
            q["gold_sql"] = item.gold_sql
        if item.accept:
            q["accept"] = item.accept
        if item.ordered:
            q["ordered"] = True
        questions.append(q)
    payload = {
        "today": TODAY.isoformat(),
        "note": f"Bộ GIỮ RIÊNG, sinh bằng `meety-sql-evalgen --seed {args.seed}`. Chỉ dùng để đo; "
        "không dùng khi sửa prompt, để điểm số không bị thổi phồng.",
        "questions": questions,
    }
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    by_cat: dict[str, int] = {}
    for q in questions:
        by_cat[q["category"]] = by_cat.get(q["category"], 0) + 1
    print(f"Đã ghi {args.out}: {len(questions)} câu")
    for cat, n in sorted(by_cat.items(), key=lambda x: -x[1]):
        print(f"  {cat}: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
