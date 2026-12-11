import os

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from meety.config import get_settings

TEST_DB = "meety_test"


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Database riêng cho test, để test không ghi đè dữ liệu demo trong database chính."""
    url = get_settings().database_url
    try:
        with psycopg.connect(url, connect_timeout=3, autocommit=True) as conn:
            exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,))
            if exists.fetchone() is None:
                conn.execute(f"CREATE DATABASE {TEST_DB}")
    except psycopg.OperationalError:
        if os.environ.get("MEETY_REQUIRE_DB"):
            raise
        pytest.skip("Không có Postgres: chạy `docker compose up -d db`")
    return make_conninfo(**(conninfo_to_dict(url) | {"dbname": TEST_DB}))
