"""The SQL guard: what may run against a database the user connected."""

from __future__ import annotations

import pytest

from privia_security.sqlguard import check_sql, count_affected_sql, inserted_rows


@pytest.mark.parametrize(
    ("dialect", "sql"),
    [
        ("postgres", "SELECT name, SUM(total) FROM orders GROUP BY 1 ORDER BY 2 DESC LIMIT 5"),
        ("postgres", "WITH t AS (SELECT 1 AS a) SELECT * FROM t"),
        ("postgres", "SELECT 1 UNION SELECT 2"),
        ("mysql", "select * from products limit 3;"),
        ("sqlite", "```sql\nSELECT category, SUM(amount) FROM expenses GROUP BY category\n```"),
        ("postgres", "SELECT '10:30'::time, created_at::date FROM orders"),
    ],
)
def test_reads_are_allowed(dialect: str, sql: str) -> None:
    verdict = check_sql(sql, dialect)  # type: ignore[arg-type]
    assert verdict.kind == "read", verdict.reason
    assert not verdict.sql.endswith(";")
    assert not verdict.sql.startswith("`")


@pytest.mark.parametrize(
    ("dialect", "sql", "statement", "table", "all_rows"),
    [
        ("postgres", "UPDATE orders SET status='shipped' WHERE id=1042", "UPDATE", "orders", False),
        ("postgres", "DELETE FROM refunds", "DELETE", "refunds", True),
        ("sqlite", "INSERT INTO expenses (a, b) VALUES (1, 2)", "INSERT", "expenses", False),
        (
            "postgres",
            "UPDATE public.orders SET status='x' WHERE id=2",
            "UPDATE",
            "public.orders",
            False,
        ),
        ("postgres", "UPDATE orders o SET status='x' WHERE o.id=3", "UPDATE", "orders", False),
    ],
)
def test_writes_are_recognised(
    dialect: str, sql: str, statement: str, table: str, all_rows: bool
) -> None:
    verdict = check_sql(sql, dialect)  # type: ignore[arg-type]
    assert verdict.kind == "write"
    assert verdict.statement == statement
    assert verdict.table == table
    assert verdict.all_rows is all_rows


@pytest.mark.parametrize(
    ("dialect", "sql", "reason"),
    [
        ("postgres", "SELECT 1; DROP TABLE orders", "one statement"),
        ("postgres", "DROP TABLE orders", "DROP statements are not allowed"),
        ("postgres", "TRUNCATE orders", "TRUNCATE statements are not allowed"),
        ("postgres", "ALTER TABLE orders ADD COLUMN x int", "not allowed"),
        ("postgres", "GRANT ALL ON orders TO public", "GRANT"),
        ("postgres", "COPY orders TO '/tmp/x'", "COPY"),
        ("postgres", "SET statement_timeout = 0", "SET"),
        ("postgres", "EXPLAIN ANALYZE DELETE FROM orders", "EXPLAIN"),
        ("postgres", "CALL wipe()", "CALL"),
        ("postgres", "select pg_sleep(10)", "pg_sleep"),
        ("postgres", "select pg_read_file('/etc/passwd')", "pg_read_file"),
        ("postgres", "select nextval('orders_id_seq')", "nextval"),
        ("postgres", "select * from dblink('host=evil', 'select 1') as t(a int)", "dblink"),
        (
            "postgres",
            "with d as (delete from orders returning *) select * from d",
            "hides a change",
        ),
        ("postgres", "select * into copy_of_orders from orders", "creates a table"),
        ("postgres", "select * from orders for update", "Locking"),
        ("mysql", "SELECT SLEEP(5)", "sleep"),
        ("mysql", "select load_file('/etc/passwd')", "load_file"),
        ("mysql", "SHOW TABLES", "SHOW"),
        ("sqlite", "ATTACH DATABASE 'x.db' AS y", "not"),
        ("sqlite", "PRAGMA writable_schema = 1", "PRAGMA"),
        ("sqlite", "SELECT load_extension('evil')", "load_extension"),
        ("postgres", "", "no SQL"),
        ("postgres", "this is not sql at all (", "not"),
    ],
)
def test_everything_else_is_refused(dialect: str, sql: str, reason: str) -> None:
    verdict = check_sql(sql, dialect)  # type: ignore[arg-type]
    assert verdict.kind == "refused"
    assert reason.lower() in verdict.reason.lower()


def test_a_huge_statement_is_refused() -> None:
    assert check_sql("SELECT " + "1, " * 10_000 + "1", "postgres").kind == "refused"


def test_counting_the_rows_a_change_touches() -> None:
    assert (
        count_affected_sql("UPDATE orders SET status='shipped' WHERE id=1042", "postgres")
        == "SELECT COUNT(*) FROM orders WHERE id = 1042"
    )
    assert count_affected_sql("DELETE FROM refunds", "postgres") == "SELECT COUNT(*) FROM refunds"
    # A join can't be counted faithfully; the preview says so instead of guessing.
    assert (
        count_affected_sql(
            "UPDATE orders o SET status=1 FROM customers c WHERE c.id=o.customer_id", "postgres"
        )
        is None
    )
    assert count_affected_sql("SELECT 1", "postgres") is None


def test_rows_an_insert_adds() -> None:
    assert inserted_rows("INSERT INTO t (a) VALUES (1), (2), (3)", "sqlite") == 3
    assert inserted_rows("INSERT INTO t (a) SELECT a FROM s", "sqlite") is None
