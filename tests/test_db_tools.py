import sqlite3
import time

import pytest

from src.db_tools import QueryTimeout, is_read_query, run_query


def test_simple_select_returns_rows():
    assert run_query("SELECT COUNT(*) FROM orders") == [(300,)]


def test_results_are_capped_at_limit():
    assert len(run_query("SELECT id FROM orders")) == 20
    assert len(run_query("SELECT id FROM orders", limit=5)) == 5


@pytest.mark.parametrize("sql", [
    "WITH t AS (SELECT 1) SELECT * FROM t",
    "-- count orders\nSELECT COUNT(*) FROM orders",
    "/* block comment */ SELECT 1",
    "   select 1",
])
def test_valid_read_queries_are_allowed(sql):
    assert is_read_query(sql)
    run_query(sql)  # does not raise


@pytest.mark.parametrize("sql", [
    "UPDATE orders SET amount = 0",
    "DELETE FROM orders",
    "DROP TABLE orders",
    "-- SELECT\nDELETE FROM orders",
    "",
])
def test_write_statements_are_rejected_early(sql):
    with pytest.raises(ValueError):
        run_query(sql)


def test_write_hidden_inside_with_is_blocked_by_read_only_connection():
    with pytest.raises(sqlite3.OperationalError):
        run_query("WITH t AS (SELECT 1) DELETE FROM orders")
    assert run_query("SELECT COUNT(*) FROM orders") == [(300,)]


def test_second_statement_is_never_run():
    with pytest.raises(sqlite3.ProgrammingError):
        run_query("SELECT 1; DROP TABLE orders")
    assert run_query("SELECT COUNT(*) FROM orders") == [(300,)]


def test_non_string_sql_raises_type_error():
    with pytest.raises(TypeError):
        run_query(123)


def test_endless_query_is_stopped_by_timeout():
    # Before the fix this ran forever: the guard only checked the first
    # word, and SQLite happily recursed with no end.
    endless = ("SELECT * FROM (WITH RECURSIVE c(x) AS "
               "(SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c)")
    start = time.monotonic()
    with pytest.raises(QueryTimeout):
        run_query(endless, timeout=0.5)
    assert time.monotonic() - start < 5


def test_normal_heavy_query_finishes_within_timeout():
    rows = run_query("SELECT COUNT(*) FROM orders a, orders b, orders c")
    assert rows == [(300 ** 3,)]
