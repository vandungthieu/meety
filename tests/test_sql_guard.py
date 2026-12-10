import pytest

from meety.agent.sql import UnsafeSQL, check_sql


@pytest.mark.parametrize(
    "query",
    [
        "SELECT count(*) FROM stores",
        "SELECT name FROM company.stores ORDER BY opened_on LIMIT 1",
        "WITH t AS (SELECT store_id, sum(revenue_vnd) AS r FROM daily_sales GROUP BY 1) "
        "SELECT s.name, t.r FROM t JOIN stores s ON s.id = t.store_id",
        "SELECT name FROM stores UNION SELECT name FROM products",
        "SELECT date_trunc('month', sale_date), sum(quantity) FROM daily_sales GROUP BY 1",
        "SELECT count(*) FROM stores;",
    ],
)
def test_allows_reads(query):
    assert check_sql(query)


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        ("DELETE FROM stores", "SELECT"),
        ("UPDATE stores SET name = 'x'", "SELECT"),
        ("DROP TABLE stores", "SELECT"),
        ("SELECT 1; DROP TABLE stores", "một câu"),
        ("SELECT * INTO hack FROM stores", "INTO"),
        ("SELECT * FROM pg_catalog.pg_roles", "bảng"),
        ("SELECT * FROM public.users", "bảng"),
        ("SELECT * FROM salaries", "bảng"),
        ("SELECT pg_sleep(10)", "hàm"),
        ("SELECT pg_read_file('/etc/passwd')", "hàm"),
        ("SELECT set_config('search_path', 'public', false)", "hàm"),
        ("SELECT * FROM stores FOR UPDATE", "LOCK"),
        ("COPY stores TO '/tmp/x'", "SELECT"),
        ("this is not sql", None),
        ("SELECT sum(revenue_vnd) FROM daily_sales WHERE sale_date = CURRENT_DATE", "CURRENT_DATE"),
        ("SELECT * FROM daily_sales WHERE sale_date > now() - INTERVAL '7 days'", "CURRENT_DATE"),
        ("SELECT CURRENT_TIMESTAMP", "CURRENT_DATE"),
    ],
)
def test_blocks_unsafe(query, reason):
    with pytest.raises(UnsafeSQL, match=reason):
        check_sql(query)
