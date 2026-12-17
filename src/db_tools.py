import re
import sqlite3
import time

DB_URI = "file:data/shop.db?mode=ro"
QUERY_TIMEOUT_SECONDS = 5

# Leading whitespace, SQL comments (-- ... and /* ... */) and opening
# parentheses are skipped before checking the first keyword.
_LEADING_NOISE = re.compile(r"^(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/|\()*", re.DOTALL)

SCHEMA = """Tables:
customers(id INTEGER, name TEXT, city TEXT)
orders(id INTEGER, customer_id INTEGER, category TEXT, amount REAL, status TEXT, order_date TEXT)
Notes: status is one of delivered, cancelled, pending. order_date is YYYY-MM-DD text, all from 2026.
SQLite has no MONTH() or YEAR() function -- filter by month with order_date LIKE '2026-03-%' (for March), not MONTH()/YEAR().
orders.customer_id = customers.id. Customer names look like 'Customer 12' where 12 is the id."""


class QueryTimeout(Exception):
    """Raised when a query runs longer than QUERY_TIMEOUT_SECONDS."""


def is_read_query(sql: str) -> bool:
    """True if the statement starts with SELECT or WITH once leading
    whitespace, comments and opening parentheses are skipped. This is a
    friendly early check only -- the real write protection is the
    read-only connection (mode=ro) plus PRAGMA query_only."""
    if not isinstance(sql, str):
        return False
    head = _LEADING_NOISE.sub("", sql, count=1).lower()
    return head.startswith(("select", "with"))


def run_query(sql: str, limit: int = 20, timeout: float = QUERY_TIMEOUT_SECONDS,
              db_uri: str = DB_URI):
    if not isinstance(sql, str):
        raise TypeError(f"SQL must be a string, got {type(sql).__name__}")
    if not is_read_query(sql):
        raise ValueError("Only SELECT queries are allowed")
    con = sqlite3.connect(db_uri, uri=True)
    deadline = time.monotonic() + timeout
    # SQLite calls this every 10,000 VM steps; returning True aborts the
    # query. Without it, one endless query (e.g. a recursive CTE) hangs
    # the whole run forever.
    con.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
    try:
        con.execute("PRAGMA query_only = ON")
        try:
            return con.execute(sql).fetchmany(limit)
        except sqlite3.OperationalError as e:
            if str(e) == "interrupted" and time.monotonic() > deadline:
                raise QueryTimeout(f"query took longer than {timeout:g}s and was stopped") from None
            raise
    finally:
        con.close()