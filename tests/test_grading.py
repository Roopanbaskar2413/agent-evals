import math

import pytest

from src.grading import is_correct, load_questions, summarize


@pytest.mark.parametrize("got, expected, ok", [
    (77.0, 77, True),
    (20232.22, 20232.22, True),
    (20232.225, 20232.22, True),    # within 0.01
    (20232.0, 20232.22, False),     # truncated decimals
    (None, 5, False),
    (math.nan, 5, False),
    (math.inf, 5, False),
    (True, 1, False),               # a bool is not an answer
    ("5", 5, False),
    (5, None, False),
])
def test_is_correct(got, expected, ok):
    assert is_correct(got, expected) is ok


def test_summarize_empty_results_does_not_crash(capsys):
    summarize([])
    assert "0/0" in capsys.readouterr().out


def test_summarize_counts_by_difficulty(capsys):
    summarize([{"difficulty": "easy", "correct": True},
               {"difficulty": "easy", "correct": False},
               {"difficulty": "hard", "correct": True}])
    out = capsys.readouterr().out
    assert "Overall: 2/3" in out
    assert "easy: 1/2" in out
    assert "hard: 1/1" in out


def test_question_files_load_with_expected_shape():
    for path, count in (("data/questions.jsonl", 31), ("data/questions_heldout.jsonl", 60)):
        qs = load_questions(path)
        assert len(qs) == count
        assert len({q["id"] for q in qs}) == count
        for q in qs:
            assert isinstance(q["expected"], (int, float))
            assert q["difficulty"] in ("easy", "medium", "hard")
