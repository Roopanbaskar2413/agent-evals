import io
import json
import urllib.error

import pytest
from pydantic import BaseModel

from src import providers
from src.agent import TOOLS


class Number(BaseModel):
    number: float


def _call(name, args, sig=None):
    call = {"function": {"name": name, "arguments": args}}
    if sig:
        call["_gemini_thought_signature"] = sig
    return call


MESSAGES = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "q"},
    {"role": "assistant", "content": "", "tool_calls": [
        _call("run_sql", {"sql": "SELECT 1"}, sig="abc"),
        _call("submit_answer", {"number": 1}),
    ]},
    {"role": "tool", "tool_name": "run_sql", "content": "[(1,)]"},
]


def test_get_provider():
    assert isinstance(providers.get_provider("llama3.2"), providers.OllamaProvider)
    with pytest.raises(ValueError):
        providers.get_provider("nope")


def test_gemini_echoes_only_the_tool_call_that_was_run():
    system, contents = providers.GeminiProvider()._to_gemini_messages(MESSAGES)
    assert system == "sys"
    model_turn = contents[1]
    assert model_turn["role"] == "model"
    calls = [p for p in model_turn["parts"] if "functionCall" in p]
    responses = [p for p in contents[2]["parts"] if "functionResponse" in p]
    assert len(calls) == len(responses) == 1
    assert calls[0]["thoughtSignature"] == "abc"


def test_openai_links_tool_result_to_call_id():
    converted = providers.OpenAIProvider()._to_openai_messages(MESSAGES)
    call_id = converted[2]["tool_calls"][0]["id"]
    assert len(converted[2]["tool_calls"]) == 1
    assert converted[3] == {"role": "tool", "tool_call_id": call_id, "content": "[(1,)]"}
    assert json.loads(converted[2]["tool_calls"][0]["function"]["arguments"]) == {"sql": "SELECT 1"}


def test_schema_strip_removes_unsupported_keys():
    stripped = providers._strip_schema_for_api(Number.model_json_schema())
    assert "title" not in json.dumps(stripped)
    tools = providers.GeminiProvider()._to_gemini_tools(TOOLS)
    assert [d["name"] for d in tools[0]["functionDeclarations"]] == ["run_sql", "submit_answer"]


def test_missing_api_keys_raise_clear_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        providers.GeminiProvider().chat([{"role": "user", "content": "q"}])
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        providers.OpenAIProvider().chat([{"role": "user", "content": "q"}])


def _http_error(code, body="", headers=None):
    return urllib.error.HTTPError("https://x", code, "err", headers or {}, io.BytesIO(body.encode()))


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def no_sleep(monkeypatch):
    sleeps = []
    monkeypatch.setattr(providers.time, "sleep", sleeps.append)
    return sleeps


def _fake_urlopen(monkeypatch, outcomes):
    calls = []

    def urlopen(request, timeout):
        calls.append(request)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _Resp(json.dumps(outcome).encode())
    monkeypatch.setattr(providers.urllib.request, "urlopen", urlopen)
    return calls


def test_http_retries_429_using_server_delay(monkeypatch, no_sleep):
    body = json.dumps({"error": {"details": [{"retryDelay": "7s"}]}})
    calls = _fake_urlopen(monkeypatch, [_http_error(429, body), {"ok": 1}])
    assert providers._http_post_json("https://x", {}, {}) == {"ok": 1}
    assert len(calls) == 2 and no_sleep == [7.0]


def test_http_retries_5xx_then_gives_up(monkeypatch, no_sleep):
    _fake_urlopen(monkeypatch, [_http_error(503)] * (providers.MAX_RETRIES + 1))
    with pytest.raises(RuntimeError, match="gave up"):
        providers._http_post_json("https://x", {}, {})
    assert len(no_sleep) == providers.MAX_RETRIES


def test_http_never_retries_400(monkeypatch, no_sleep):
    calls = _fake_urlopen(monkeypatch, [_http_error(400, "bad schema")])
    with pytest.raises(RuntimeError, match="HTTP 400"):
        providers._http_post_json("https://x", {}, {})
    assert len(calls) == 1 and no_sleep == []


def test_gemini_reply_is_translated(monkeypatch, no_sleep):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    reply = {"candidates": [{"content": {"parts": [
        {"functionCall": {"name": "submit_answer", "args": {"number": 3}}, "thoughtSignature": "s"}]}}],
        "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 100}}
    _fake_urlopen(monkeypatch, [reply])
    out = providers.GeminiProvider().chat(MESSAGES[:2], tools=TOOLS)
    call = out["message"]["tool_calls"][0]
    assert call["function"] == {"name": "submit_answer", "arguments": {"number": 3}}
    assert out["cost_usd"] == pytest.approx(0.00075 + 0.000375)
