"""Kiểm tra và chạy câu SQL do model sinh ra, chỉ đọc.

Ba lớp chặn, không dựa vào lời dặn trong prompt:
1. `check_sql`: phân tích cú pháp, chỉ cho một câu SELECT trên các bảng của schema company,
   chặn hàm hệ thống.
2. `run_readonly`: chạy trong giao dịch READ ONLY, có thời gian chờ tối đa và giới hạn số dòng.
3. User `meety_reader` trong Postgres chỉ có quyền SELECT trên schema company.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

import psycopg
import sqlglot
from sqlglot import exp

SCHEMA = "company"
TABLES = {
    "stores",
    "staff",
    "products",
    "daily_sales",
    "inventory",
    "purchase_orders",
    "monthly_targets",
}
FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Into,
    exp.Lock,
)
FORBIDDEN_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink", "set_config", "current_setting", "txid_")
CLOCK_NODES = (exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentTime, exp.CurrentDatetime)
CLOCK_FUNCTIONS = {
    "now",
    "localtimestamp",
    "localtime",
    "clock_timestamp",
    "statement_timestamp",
    "transaction_timestamp",
}


class UnsafeSQL(ValueError):
    """Câu SQL không được phép chạy."""


def check_sql(query: str) -> str:
    """Trả lại câu SQL đã chuẩn hoá nếu an toàn, nếu không thì báo UnsafeSQL kèm lý do."""
    try:
        statements = [s for s in sqlglot.parse(query, read="postgres") if s is not None]
    except sqlglot.errors.ParseError as err:
        raise UnsafeSQL(f"Không đọc được câu SQL: {err}") from err
    if len(statements) != 1:
        raise UnsafeSQL("Chỉ được chạy đúng một câu lệnh.")
    stmt = statements[0]
    if not isinstance(stmt, exp.Query):
        raise UnsafeSQL("Chỉ được chạy câu SELECT.")
    for node_type in FORBIDDEN_NODES:
        if stmt.find(node_type):
            raise UnsafeSQL(f"Không được dùng {node_type.__name__.upper()}.")

    ctes = {cte.alias_or_name.lower() for cte in stmt.find_all(exp.CTE)}
    for table in stmt.find_all(exp.Table):
        name, schema = table.name.lower(), table.db.lower()
        if not schema and name in ctes:
            continue
        if schema not in ("", SCHEMA) or name not in TABLES:
            raise UnsafeSQL(f"Không có quyền đọc bảng {table.sql(dialect='postgres')}.")

    for func in stmt.find_all(exp.Func):
        name = (func.name if isinstance(func, exp.Anonymous) else func.sql_name()).lower()
        if name.startswith(FORBIDDEN_FUNCTION_PREFIXES):
            raise UnsafeSQL(f"Không được dùng hàm {name}.")
        # Ngày "hôm nay" do Meety đưa vào câu hỏi; giờ máy chủ có thể khác (múi giờ, dữ liệu thử).
        if isinstance(func, CLOCK_NODES) or name in CLOCK_FUNCTIONS:
            raise UnsafeSQL("Không dùng CURRENT_DATE / now(): hãy viết ngày cụ thể đã cho.")
    return stmt.sql(dialect="postgres")


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool


def _plain(value: object) -> object:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, date | datetime):
        return value.isoformat()
    return value


def run_readonly(
    conninfo: str, query: str, max_rows: int = 200, timeout_ms: int = 5000
) -> QueryResult:
    """Chạy câu SQL đã qua `check_sql` trong giao dịch chỉ đọc rồi huỷ giao dịch."""
    with psycopg.connect(conninfo, autocommit=False) as conn:
        try:
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            conn.execute(f"SET LOCAL search_path = {SCHEMA}")
            cur = conn.execute(query)
            columns = [c.name for c in cur.description or []]
            rows = cur.fetchmany(max_rows + 1) if cur.description else []
        finally:
            conn.rollback()
    return QueryResult(
        columns=columns,
        rows=[tuple(_plain(v) for v in row) for row in rows[:max_rows]],
        truncated=len(rows) > max_rows,
    )
