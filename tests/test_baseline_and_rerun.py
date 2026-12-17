import json
import sys

from src import baseline, rerun
from tests.conftest import FakeProvider, tool_call


def test_no_tools_baseline_reads_number(monkeypatch):
    monkeypatch.setattr(baseline.ollama, "chat", lambda **k: {
        "message": {"content": json.dumps({"number": 850000})},
        "prompt_eval_count": 5, "eval_count": 3})
    assert baseline.ask("How many orders?")["got"] == 850000.0


def test_no_tools_baseline_bad_json_gives_none(monkeypatch):
    monkeypatch.setattr(baseline.ollama, "chat", lambda **k: {
        "message": {"content": "I think about 7"}, "prompt_eval_count": 5, "eval_count": 3})
    assert baseline.ask("How many orders?")["got"] is None


def test_rerun_reports_stability(scratch_repo, monkeypatch, capsys):
    monkeypatch.setattr(rerun, "get_provider",
                        lambda name: FakeProvider([tool_call("submit_answer", {"number": 0})] * 120))
    monkeypatch.setattr(sys, "argv", ["rerun", "--runs", "2"])
    rerun.main()
    out = capsys.readouterr().out
    assert "run1:" in out and "run2:" in out and "range=0" in out
    table = [l for l in out.splitlines() if l.split()[:1] and l.split()[0].isdigit() and "True" in l]
    assert len(table) == 60   # every question stable across both runs
