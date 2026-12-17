import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def repo_cwd(monkeypatch):
    """Every script uses paths relative to the repo root (data/shop.db,
    data/questions.jsonl), so run each test from there."""
    monkeypatch.chdir(REPO)


@pytest.fixture
def scratch_repo(tmp_path, monkeypatch):
    """A throwaway copy of data/ to run scripts that write files, so tests
    never touch the committed results."""
    shutil.copytree(REPO / "data", tmp_path / "data",
                    ignore=shutil.ignore_patterns("scratch"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


class FakeProvider:
    """Plays back a fixed list of model replies, one per chat() call."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, tools=None, response_schema=None, temperature=0):
        self.calls.append({"messages": list(messages), "tools": tools,
                           "response_schema": response_schema})
        if not self.replies:
            raise AssertionError("FakeProvider ran out of scripted replies")
        message = self.replies.pop(0)
        if isinstance(message, Exception):
            raise message
        return {"message": message, "prompt_eval_count": 10,
                "eval_count": 2, "cost_usd": 0.0}


def tool_call(name, arguments):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def text(content):
    return {"role": "assistant", "content": content}
