import json
import sys

import pytest

from src import baseline_sql
from tests.conftest import FakeProvider, text

Q = "How many orders are there in total?"


def test_good_query_is_answered():
    out = baseline_sql.answer(Q, FakeProvider([text(json.dumps({"sql": "SELECT COUNT(*) FROM orders"}))]))
    assert out["got"] == 300.0 and out["error"] is None


def test_sql_error_is_recorded():
    out = baseline_sql.answer(Q, FakeProvider([text(json.dumps({"sql": "SELECT MONTH(x) FROM orders"}))]))
    assert out["got"] is None and out["error"].startswith("OperationalError")


def test_empty_result_gives_none():
    out = baseline_sql.answer(Q, FakeProvider([text(json.dumps({"sql": "SELECT id FROM orders WHERE 0"}))]))
    assert out["got"] is None and out["error"] is None


def test_bad_json_from_model_is_an_error_not_a_crash():
    out = baseline_sql.answer(Q, FakeProvider([text("SELECT COUNT(*) FROM orders")]))
    assert out["got"] is None and "not valid JSON" in out["error"]


def test_crash_mid_run_keeps_saved_results(scratch_repo, monkeypatch):
    path = scratch_repo / "data/results_baseline_sql.jsonl"
    before = path.read_text()
    good = text(json.dumps({"sql": "SELECT 1"}))
    provider = FakeProvider([good, good, RuntimeError("HTTP 429 (gave up after retries)")])
    monkeypatch.setattr(baseline_sql, "get_provider", lambda name: provider)
    monkeypatch.setattr(sys, "argv", ["baseline_sql"])
    with pytest.raises(RuntimeError):
        baseline_sql.main()
    assert path.read_text() == before
