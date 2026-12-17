import json
import sys

import pytest

from src import agent
from src.agent import answer, get_arg, is_whole_number, normalize_quotes, questions_tag, to_number
from tests.conftest import FakeProvider, text, tool_call

Q = "How many orders are there in total?"


# --- parsing helpers -------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    (300, 300.0), (291.52, 291.52), ("300", 300.0), (" 20,232.22 ", 20232.22),
    ([300], 300.0), ("abc", None), ([1, 2], None), (None, None), (True, None),
    ("nan", None), ("inf", None), ({}, None),
])
def test_to_number(raw, expected):
    assert to_number(raw) == expected


def test_get_arg_handles_renamed_dict_and_json_string():
    assert get_arg({"number": 5}, "number") == 5
    assert get_arg({"a": 5}, "number") == 5           # renamed single arg
    assert get_arg({"a": 1, "b": 2}, "number") is None
    assert get_arg('{"number": 5}', "number") == 5    # JSON string arguments
    assert get_arg("not json", "number") is None
    assert get_arg(None, "number") is None


@pytest.mark.parametrize("rows, whole", [
    ([(77,)], True),
    ([(77.0,)], True),
    ([(291.52,)], False),
    ([(3, 291.52)], False),                    # used to read only the 3
    ([("2026-03-01", 5.5)], False),            # used to read 2026
    ([("Customer 12", 40.75)], False),         # used to read 12
    ([(1e-05,)], False),                       # used to read the 1
    ([(None,)], False),
    ([], False),
    (None, False),
])
def test_is_whole_number(rows, whole):
    assert is_whole_number(rows) is whole


def test_normalize_quotes():
    assert normalize_quotes("city = \u201cChennai\u201d") == "city = 'Chennai'"
    assert normalize_quotes("city = \u2018Pune\u2019") == "city = 'Pune'"


def test_questions_tag():
    assert questions_tag("data/questions.jsonl") == ""
    assert questions_tag("data/questions_heldout.jsonl") == "heldout"
    assert questions_tag("other/questions.jsonl") == ""


# --- the tool loop ---------------------------------------------------------

def test_happy_path_query_then_submit():
    provider = FakeProvider([
        tool_call("run_sql", {"sql": "SELECT COUNT(*) FROM orders"}),
        tool_call("submit_answer", {"number": 300}),
    ])
    out = answer(Q, provider)
    assert out["got"] == 300.0
    assert out["error"] is None
    assert out["steps_used"] == 2
    assert out["trajectory"][0]["output"] == "[(300,)]"
    assert out["tokens_in"] == 20 and out["tokens_out"] == 4


@pytest.mark.parametrize("bad_number", ["abc", [300, 301], {"x": 1}, None])
def test_unreadable_submitted_number_is_an_error_not_a_crash(bad_number):
    out = answer(Q, FakeProvider([tool_call("submit_answer", {"number": bad_number})]))
    assert out["got"] is None
    assert "unreadable" in out["error"]


def test_number_with_thousands_comma_is_read():
    out = answer(Q, FakeProvider([tool_call("submit_answer", {"number": "20,232.22"})]))
    assert out["got"] == 20232.22


def test_arguments_given_as_json_string():
    out = answer(Q, FakeProvider([tool_call("submit_answer", '{"number": 300}')]))
    assert out["got"] == 300.0


def test_non_string_sql_with_normalize_quotes_does_not_crash():
    provider = FakeProvider([
        tool_call("run_sql", {"sql": 123}),
        tool_call("submit_answer", {"number": 300}),
    ])
    out = answer(Q, provider, normalize=True)
    assert out["trajectory"][0]["output"].startswith("TypeError")
    assert out["got"] == 300.0


def test_sql_error_is_shown_to_model_and_loop_continues():
    provider = FakeProvider([
        tool_call("run_sql", {"sql": "SELECT MONTH(order_date) FROM orders"}),
        tool_call("run_sql", {"sql": "SELECT COUNT(*) FROM orders"}),
        tool_call("submit_answer", {"number": 300}),
    ])
    out = answer(Q, provider)
    assert out["trajectory"][0]["output"].startswith("OperationalError")
    assert provider.calls[1]["messages"][-1]["role"] == "tool"
    assert out["got"] == 300.0


def test_curly_quotes_fail_without_normalize_and_work_with_it():
    sql = "SELECT COUNT(*) FROM customers WHERE city = \u201cChennai\u201d"
    plain = answer(Q, FakeProvider([tool_call("run_sql", {"sql": sql}),
                                    tool_call("submit_answer", {"number": 1})]))
    fixed = answer(Q, FakeProvider([tool_call("run_sql", {"sql": sql}),
                                    tool_call("submit_answer", {"number": 1})]), normalize=True)
    assert "Error" in plain["trajectory"][0]["output"]
    assert fixed["trajectory"][0]["output"].startswith("[(")


def test_unknown_tool_name_is_reported_back():
    provider = FakeProvider([tool_call("delete_everything", {}),
                             tool_call("submit_answer", {"number": 1})])
    out = answer(Q, provider)
    assert out["trajectory"][0]["output"] == "unknown tool: delete_everything"


def test_plain_text_without_nudge_stops():
    out = answer(Q, FakeProvider([text("The answer is 300.")]))
    assert out["got"] is None
    assert out["error"] == "no tool call"


def test_nudge_gives_one_second_chance():
    provider = FakeProvider([text("It is 300."), tool_call("submit_answer", {"number": 300})])
    out = answer(Q, provider, nudge=True)
    assert out["got"] == 300.0 and out["nudges"] == 1
    assert provider.calls[1]["messages"][-1] == {"role": "user", "content": agent.NUDGE}


def test_nudge_is_used_only_once():
    out = answer(Q, FakeProvider([text("300"), text("still 300")]), nudge=True)
    assert out["error"] == "no tool call (after nudge)"


def test_max_steps_without_submit():
    replies = [tool_call("run_sql", {"sql": "SELECT 1"})] * agent.MAX_STEPS
    out = answer(Q, FakeProvider(replies))
    assert out["got"] is None
    assert out["steps_used"] == agent.MAX_STEPS
    assert out["error"] == "max steps reached without submit_answer"


# --- the extra final-answer calls -----------------------------------------

def _decimal_run(extra_reply, **flags):
    provider = FakeProvider([
        tool_call("run_sql", {"sql": "SELECT 291.521724137931"}),
        tool_call("submit_answer", {"number": 291}),   # truncated, as llama3.2 does
        extra_reply,
    ])
    return answer(Q, provider, **flags), provider


def test_final_from_result_recovers_decimals():
    out, provider = _decimal_run(text(json.dumps({"number": 291.521724137931})),
                                 final_from_result=True)
    assert out["got"] == 291.521724137931
    extra = provider.calls[-1]["messages"]
    assert len(extra) == 1 and "Query result: [(291.521724137931,)]" in extra[0]["content"]


def test_final_from_result_bad_json_keeps_submitted_answer():
    out, _ = _decimal_run(text("about 291"), final_from_result=True)
    assert out["got"] == 291.0
    assert "not valid JSON" in out["error"]


def test_structured_final_bad_json_keeps_submitted_answer():
    out, _ = _decimal_run(text("{oops"), structured_final=True)
    assert out["got"] == 291.0
    assert "not valid JSON" in out["error"]


def test_precision_only_skips_extra_call_for_whole_numbers():
    provider = FakeProvider([
        tool_call("run_sql", {"sql": "SELECT COUNT(*) FROM orders"}),
        tool_call("submit_answer", {"number": 300}),
    ])
    out = answer(Q, provider, final_from_result=True, precision_only=True)
    assert len(provider.calls) == 2
    assert out["trajectory"][-1]["input"]["skipped"] == "whole number"
    assert out["got"] == 300.0


def test_precision_only_still_fixes_decimal_after_a_whole_number_column():
    # Before the fix, '[(3, 291.52)]' counted as a whole number (it read the
    # 3), so the decimal fix was skipped and the truncated 291 was kept.
    provider = FakeProvider([
        tool_call("run_sql", {"sql": "SELECT 3, 291.52"}),
        tool_call("submit_answer", {"number": 291}),
        text(json.dumps({"number": 291.52})),
    ])
    out = answer(Q, provider, final_from_result=True, precision_only=True)
    assert len(provider.calls) == 3
    assert out["got"] == 291.52


def test_final_from_result_without_any_query_gives_none():
    out = answer(Q, FakeProvider([tool_call("submit_answer", {"number": 300})]),
                 final_from_result=True)
    assert out["got"] is None


# --- the command-line run --------------------------------------------------

def _run_main(monkeypatch, provider, *flags):
    monkeypatch.setattr(agent, "get_provider", lambda name: provider)
    monkeypatch.setattr(sys, "argv", ["agent", *flags])
    agent.main()


def test_main_writes_one_row_per_question(scratch_repo, monkeypatch):
    replies = [tool_call("submit_answer", {"number": 300})] * 31
    _run_main(monkeypatch, FakeProvider(replies), "--nudge")
    rows = [json.loads(l) for l in open("data/results_agent_nudge.jsonl")]
    assert len(rows) == 31
    assert sum(r["correct"] for r in rows) == 1    # only "how many orders" is 300
    assert not (scratch_repo / "data/results_agent_nudge.jsonl.partial").exists()


def test_crash_mid_run_keeps_saved_results(scratch_repo, monkeypatch):
    # Before the fix: the results file was opened with "w" up front, so a
    # crash at question 4 left 3 rows where 31 saved rows used to be.
    path = scratch_repo / "data/results_agent_nudge.jsonl"
    before = path.read_text()
    replies = [tool_call("submit_answer", {"number": 1})] * 3 + [ConnectionError("Ollama is not running")]
    with pytest.raises(ConnectionError):
        _run_main(monkeypatch, FakeProvider(replies), "--nudge")
    assert path.read_text() == before
    partial = (scratch_repo / "data/results_agent_nudge.jsonl.partial").read_text().splitlines()
    assert len(partial) == 3


def test_structured_final_and_final_from_result_are_exclusive(monkeypatch):
    with pytest.raises(SystemExit):
        _run_main(monkeypatch, FakeProvider([]), "--structured-final", "--final-from-result")
