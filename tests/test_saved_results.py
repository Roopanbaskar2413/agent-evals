"""Checks on the committed data and results, so the README can't drift
from what the saved files actually say."""
import glob
import json
import sqlite3

import pytest

from src import report
from src.grading import is_correct, load_questions


def _rows(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def test_readme_tables_match_saved_results():
    readme = [l for l in open("README.md").read().splitlines() if l.startswith("|")]
    generated = "\n".join([report.overall_table(), report.difficulty_table(),
                           report.tokens_table(), report.failure_table()])
    assert readme == [l for l in generated.splitlines() if l.startswith("|")]


@pytest.mark.parametrize("path", sorted(glob.glob("data/results_*.jsonl")))
def test_every_saved_row_is_graded_by_the_shared_grader(path):
    questions = {"heldout": load_questions("data/questions_heldout.jsonl"),
                 "dev": load_questions("data/questions.jsonl")}
    by_id = {q["id"]: q for q in questions["heldout" if "heldout" in path else "dev"]}
    for row in _rows(path):
        assert row["correct"] == is_correct(row["got"], row["expected"]), (path, row["id"])
        if row["id"] in by_id:   # smoke-question files reuse a dev id
            assert row["expected"] == by_id[row["id"]]["expected"], (path, row["id"])


def test_stability_reruns_match_reported_result():
    reported = _rows("data/results_agent_nudge_normalizequotes_finalfromresult_precisiononly_heldout.jsonl")
    for n in (1, 2, 3):
        run = _rows(f"data/results_agent_normalizequotes_finalfromresult_precisiononly_heldout_run{n}.jsonl")
        assert [r["got"] for r in run] == [r["got"] for r in reported]
        assert sum(r["correct"] for r in run) == 43


def test_report_handles_an_empty_results_file(tmp_path, monkeypatch):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")
    monkeypatch.setattr(report, "CONFIGS", [("x", str(empty), str(empty))])
    assert "| x | dev | - | - | - |" in report.tokens_table()
    assert "| x | 0/0 | 0/0 |" in report.overall_table()


def test_database_and_questions_rebuild_identically(tmp_path, monkeypatch):
    committed = {name: open(f"data/{name}").read()
                 for name in ("questions.jsonl", "questions_heldout.jsonl")}
    committed_db = list(sqlite3.connect("data/shop.db").iterdump())
    monkeypatch.chdir(tmp_path)
    from src import make_db, make_questions, make_questions_heldout
    make_db.build()
    for module, name in ((make_questions, "questions.jsonl"),
                         (make_questions_heldout, "questions_heldout.jsonl")):
        items = module.build_questions()
        assert "".join(json.dumps(q) + "\n" for q in items) == committed[name]
    assert list(sqlite3.connect("data/shop.db").iterdump()) == committed_db
