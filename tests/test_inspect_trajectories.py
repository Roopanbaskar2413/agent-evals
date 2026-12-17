import sys

from src import inspect_trajectories as it


def _row(trajectory, expected=10):
    return {"id": 1, "difficulty": "easy", "question": "q", "expected": expected,
            "trajectory": trajectory}


def test_classify_each_failure_type():
    sql = lambda out: {"step": 1, "tool": "run_sql", "input": {}, "output": out}
    submit = {"step": 2, "tool": "submit_answer", "input": {}, "output": 9.0}
    assert it.classify(_row([{"step": 1, "tool": None, "input": None, "output": "x"}])) == "no_submit_text"
    assert it.classify(_row([sql("[(1,)]")] * it.MAX_STEPS)) == "ran_out_of_steps"
    assert it.classify(_row([sql("[(10,)]"), submit])) == "wrong_after_recovery"
    assert it.classify(_row([sql("OperationalError: no such column"), submit])) == "gave_up_after_errors"
    assert it.classify(_row([sql("QueryTimeout: query took longer than 5s"), submit])) == "gave_up_after_errors"
    assert it.classify(_row([sql("[(3,)]"), submit])) == "silent_wrong"


def test_cli_default_results_file_exists_and_runs(monkeypatch, capsys):
    # Before the fix the default was data/results_agent.jsonl, which is not
    # in the repo, so running the inspector as documented crashed.
    monkeypatch.setattr(sys, "argv", ["inspect_trajectories"])
    it.main()
    assert capsys.readouterr().out.startswith("Failures: 14/31")


def test_cli_results_flag_and_bad_listing(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["inspect_trajectories", "--results",
                                      "data/results_agent_nudge_heldout.jsonl", "--bad"])
    it.main()
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 60 - 32


def test_cli_single_question(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["inspect_trajectories", "--id", "1"])
    it.main()
    assert capsys.readouterr().out.startswith("Q1 (easy)")


def test_inspector_agrees_with_saved_verdicts_for_every_agent_config():
    # Before the fix the inspector read only submit_answer, so for the
    # final-from-result configs it counted recovered decimals as failures
    # (16/31 failures shown vs 14/31 actually wrong).
    import glob
    from src.grading import is_correct
    for path in glob.glob("data/results_agent*.jsonl"):
        for row in it.load(path):
            assert is_correct(it.strict_got(row), row["expected"]) == row["correct"], (path, row["id"])
