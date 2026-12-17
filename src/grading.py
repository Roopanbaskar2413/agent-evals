import json
import math
from collections import defaultdict


def load_questions(path="data/questions.jsonl"):
    with open(path) as f:
        return [json.loads(line) for line in f]


def is_correct(got, expected):
    """True if got matches expected within 0.01. A missing or non-numeric
    value on either side is never correct (and never raises)."""
    if isinstance(got, bool) or isinstance(expected, bool):
        return False
    if not isinstance(got, (int, float)) or not isinstance(expected, (int, float)):
        return False
    return math.isclose(got, expected, abs_tol=0.01)


def summarize(results):
    by_level = defaultdict(list)
    for r in results:
        by_level[r["difficulty"]].append(r["correct"])
    total = [r["correct"] for r in results]
    if not total:
        print("Overall: 0/0 (no results)")
        return
    print(f"Overall: {sum(total)}/{len(total)} = {sum(total) / len(total):.0%}")
    for level in ("easy", "medium", "hard"):
        scores = by_level.get(level, [])
        if scores:
            print(f"  {level}: {sum(scores)}/{len(scores)} = {sum(scores) / len(scores):.0%}")