"""Database riêng cho test.

Test xoá và nạp lại dữ liệu (schema `company`, kho trí nhớ `bot`), nên không chạy trên database
chính, nơi trang demo đọc dữ liệu. Mỗi bản repo (thư mục gốc, hoặc mỗi worktree của một phiên
làm song song) có database test riêng, tên lấy từ đường dẫn thư mục: hai phiên chạy test cùng
lúc không ghi đè dữ liệu của nhau. Đặt MEETY_TEST_DB để chọn tên khác.
"""

import hashlib
import os
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from meety.config import get_settings

ROOT = Path(__file__).resolve().parents[1]


def db_name() -> str:
    if name := os.environ.get("MEETY_TEST_DB"):
        return name
    return "meety_test_" + hashlib.sha1(str(ROOT).lower().encode()).hexdigest()[:8]


def with_db(url: str, name: str) -> str:
    return make_conninfo(**(conninfo_to_dict(url) | {"dbname": name}))


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Database test của bản repo này, tạo nếu chưa có. Không có Postgres thì bỏ qua test
    (trên CI, MEETY_REQUIRE_DB=1 biến việc thiếu Postgres thành lỗi)."""
    url, name = get_settings().database_url, db_name()
    try:
        with psycopg.connect(url, connect_timeout=3, autocommit=True) as conn:
            exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
            if exists.fetchone() is None:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    except psycopg.OperationalError:
        if os.environ.get("MEETY_REQUIRE_DB"):
            raise
        pytest.skip("Không có Postgres: chạy `docker compose up -d db`")
    return with_db(url, name)


@pytest.fixture(scope="session")
def test_reader_url(test_db_url) -> str:
    """User chỉ đọc `meety_reader`, nối vào database test."""
    return with_db(get_settings().reader_database_url, db_name())
