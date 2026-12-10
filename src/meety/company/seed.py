"""Tạo dữ liệu chuỗi cà phê giả lập trong schema `company` và user chỉ đọc `meety_reader`.

Dữ liệu cố định theo seed, lần nào chạy cũng giống nhau, để bộ câu hỏi có đáp án ổn định.
Chạy: `uv run meety-seed` (xoá và tạo lại schema `company`).
"""

import random
from datetime import date, timedelta
from importlib.resources import files

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

SCHEMA = "company"
READER_ROLE = "meety_reader"
TODAY = date(2026, 12, 15)
SALES_START = date(2026, 10, 1)
SALES_END = TODAY - timedelta(days=1)
SEED = 20261215

STORES = [
    (1, "LH", "Cà Phê Mây Láng Hạ", "Đống Đa", date(2024, 3, 1)),
    (2, "CG", "Cà Phê Mây Cầu Giấy", "Cầu Giấy", date(2024, 9, 15)),
    (3, "HK", "Cà Phê Mây Hoàn Kiếm", "Hoàn Kiếm", date(2025, 6, 1)),
]
STORE_FACTOR = {1: 1.0, 2: 0.8, 3: 1.25}

STAFF = [
    (1, 1, "Nguyễn Thị Lan", "quản lý", date(2024, 2, 15)),
    (2, 1, "Trần Văn Minh", "pha chế", date(2024, 2, 20)),
    (3, 1, "Lê Thu Hà", "pha chế", date(2025, 4, 7)),
    (4, 1, "Phạm Quốc Bảo", "thu ngân", date(2024, 3, 1)),
    (5, 1, "Đỗ Ngọc Anh", "phục vụ", date(2025, 9, 12)),
    (6, 1, "Vũ Đức Huy", "phục vụ", date(2026, 6, 3)),
    (7, 2, "Hoàng Mai Phương", "quản lý", date(2024, 8, 26)),
    (8, 2, "Bùi Tiến Dũng", "pha chế", date(2024, 9, 2)),
    (9, 2, "Ngô Thảo Vy", "thu ngân", date(2024, 9, 9)),
    (10, 2, "Đặng Minh Khoa", "phục vụ", date(2025, 1, 20)),
    (11, 2, "Phan Thị Hồng", "phục vụ", date(2026, 3, 16)),
    (12, 3, "Trịnh Hoài Nam", "quản lý", date(2025, 5, 5)),
    (13, 3, "Lý Gia Hân", "pha chế", date(2025, 5, 12)),
    (14, 3, "Mai Xuân Trường", "pha chế", date(2025, 5, 19)),
    (15, 3, "Cao Bích Ngọc", "pha chế", date(2026, 11, 20)),
    (16, 3, "Tạ Quang Vinh", "thu ngân", date(2025, 5, 26)),
    (17, 3, "Dương Khánh Linh", "phục vụ", date(2025, 6, 1)),
    (18, 3, "Hà Văn Tùng", "phục vụ", date(2026, 8, 10)),
]

# id, sku, tên, nhóm, giá, số lượng trung bình mỗi ngày ở cửa hàng chuẩn
PRODUCTS = [
    (1, "CF-DEN", "Cà phê đen", "cà phê", 35000, 30),
    (2, "CF-SUA", "Cà phê sữa", "cà phê", 39000, 45),
    (3, "CF-BACXIU", "Bạc xỉu", "cà phê", 45000, 40),
    (4, "CF-COLDBREW", "Cold brew", "cà phê", 55000, 15),
    (5, "CF-LATTE", "Latte", "cà phê", 55000, 20),
    (6, "CF-CAPPU", "Cappuccino", "cà phê", 55000, 12),
    (7, "TRA-DAO", "Trà đào", "trà", 45000, 35),
    (8, "TRA-SEN", "Trà sen", "trà", 49000, 18),
    (9, "TRA-OLONG", "Trà ô long sữa", "trà", 49000, 25),
    (10, "BANH-MIQUE", "Bánh mì que", "bánh", 25000, 20),
    (11, "BANH-CROI", "Croissant", "bánh", 35000, 12),
    (12, "BANH-TIRA", "Tiramisu", "bánh", 45000, 8),
]

INVENTORY_ITEMS = [
    ("Cà phê hạt", "kg"),
    ("Sữa tươi", "lít"),
    ("Sữa đặc", "hộp"),
    ("Đường", "kg"),
    ("Trà đào", "kg"),
    ("Bột cacao", "kg"),
]
INVENTORY_QTY = {
    1: [35, 60, 48, 25, 6, 4],
    2: [8.5, 22, 30, 12, 3, 9],
    3: [42, 75, 55, 30, 7.5, 5],
}

# mã, cửa hàng, nguyên liệu, số lượng, đơn vị, giá nhập, ngày đặt, ngày giao, trạng thái
PURCHASE_ORDERS = [
    ("PO-1001", 1, "Cà phê hạt", 50, "kg", 320000, "2026-11-02", "2026-11-05", "đã giao"),
    ("PO-1002", 2, "Sữa tươi", 100, "lít", 32000, "2026-11-03", "2026-11-04", "đã giao"),
    ("PO-1003", 3, "Cà phê hạt", 60, "kg", 320000, "2026-11-06", "2026-11-09", "đã giao"),
    ("PO-1004", 1, "Sữa đặc", 48, "hộp", 25000, "2026-11-10", "2026-11-11", "đã giao"),
    ("PO-1005", 2, "Cà phê hạt", 30, "kg", 320000, "2026-11-12", "2026-11-15", "huỷ"),
    ("PO-1006", 3, "Trà đào", 10, "kg", 180000, "2026-11-14", "2026-11-17", "đã giao"),
    ("PO-1007", 2, "Cà phê hạt", 40, "kg", 330000, "2026-11-16", "2026-11-19", "đã giao"),
    ("PO-1008", 1, "Bột cacao", 5, "kg", 210000, "2026-11-20", "2026-11-22", "đã giao"),
    ("PO-1009", 3, "Sữa tươi", 120, "lít", 32000, "2026-11-24", "2026-11-25", "đã giao"),
    ("PO-1010", 1, "Cà phê hạt", 50, "kg", 330000, "2026-11-28", "2026-12-01", "đã giao"),
    ("PO-1011", 2, "Trà đào", 8, "kg", 180000, "2026-12-02", "2026-12-04", "đã giao"),
    ("PO-1012", 3, "Cà phê hạt", 60, "kg", 335000, "2026-12-08", "2026-12-11", "đã giao"),
    ("PO-1013", 2, "Cà phê hạt", 40, "kg", 335000, "2026-12-12", "2026-12-16", "chờ giao"),
    ("PO-1014", 1, "Sữa tươi", 100, "lít", 33000, "2026-12-13", "2026-12-17", "chờ giao"),
    ("PO-1015", 3, "Bột cacao", 6, "kg", 215000, "2026-12-14", "2026-12-18", "chờ giao"),
    ("PO-1016", 2, "Bột cacao", 5, "kg", 215000, "2026-12-14", "2026-12-15", "chờ giao"),
]

# cửa hàng: chỉ tiêu tháng 10, 11, 12 (triệu đồng)
TARGETS_MILLION = {1: (370, 380, 420), 2: (300, 340, 330), 3: (450, 480, 520)}


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def generate() -> dict[str, list[tuple]]:
    """Mọi dòng dữ liệu, theo bảng. Gọi nhiều lần luôn ra cùng kết quả."""
    rng = random.Random(SEED)
    sales = []
    for day in _days(SALES_START, SALES_END):
        weekend = 1.3 if day.weekday() >= 5 else 1.0
        december = 1.05 if day.month == 12 else 1.0
        for store_id, *_ in STORES:
            for pid, _sku, _name, _cat, price, base in PRODUCTS:
                mean = base * STORE_FACTOR[store_id] * weekend * december
                qty = max(0, round(mean * rng.uniform(0.8, 1.2)))
                sales.append((store_id, day, pid, qty, qty * price))

    inventory = [
        (store_id, item, unit, qty, SALES_END)
        for store_id, quantities in INVENTORY_QTY.items()
        for (item, unit), qty in zip(INVENTORY_ITEMS, quantities, strict=True)
    ]
    orders = [
        (
            1001 + i,
            code,
            store,
            item,
            qty,
            unit,
            price,
            date.fromisoformat(o),
            date.fromisoformat(d),
            st,
        )
        for i, (code, store, item, qty, unit, price, o, d, st) in enumerate(PURCHASE_ORDERS)
    ]
    targets = [
        (store_id, date(2026, month, 1), million * 1_000_000)
        for store_id, values in TARGETS_MILLION.items()
        for month, million in zip((10, 11, 12), values, strict=True)
    ]
    return {
        "stores": STORES,
        "staff": STAFF,
        "products": [p[:5] for p in PRODUCTS],
        "daily_sales": sales,
        "inventory": inventory,
        "purchase_orders": orders,
        "monthly_targets": targets,
    }


def schema_sql() -> str:
    return files("meety.company").joinpath("schema.sql").read_text(encoding="utf-8")


def seed(admin_url: str, reader_url: str) -> dict[str, int]:
    """Xoá và tạo lại schema `company`, nạp dữ liệu, cấp quyền chỉ đọc cho `meety_reader`."""
    reader_password = conninfo_to_dict(reader_url).get("password")
    if not reader_password:
        raise ValueError("MEETY_READER_DATABASE_URL phải có mật khẩu cho meety_reader")
    data = generate()
    with psycopg.connect(admin_url) as conn:
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(SCHEMA)))
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(SCHEMA)))
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(SCHEMA)))
        conn.execute(schema_sql())
        with conn.cursor() as cur:
            for table, rows in data.items():
                placeholders = sql.SQL(", ").join(sql.Placeholder() * len(rows[0]))
                cur.executemany(
                    sql.SQL("INSERT INTO {} VALUES ({})").format(
                        sql.Identifier(table), placeholders
                    ),
                    rows,
                )
        _grant_reader(conn, reader_password)
    return {table: len(rows) for table, rows in data.items()}


def _grant_reader(conn: psycopg.Connection, password: str) -> None:
    role, schema = sql.Identifier(READER_ROLE), sql.Identifier(SCHEMA)
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (READER_ROLE,)).fetchone()
    verb = "ALTER" if exists else "CREATE"
    conn.execute(
        sql.SQL(verb + " ROLE {} WITH LOGIN PASSWORD {}").format(role, sql.Literal(password))
    )
    conn.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(role))
    conn.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(role))
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, role))
    conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(schema, role))


def main() -> int:
    from meety.config import get_settings

    settings = get_settings()
    counts = seed(settings.database_url, settings.reader_database_url)
    for table, count in counts.items():
        print(f"{table}: {count} dòng")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
