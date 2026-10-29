from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from lunch.llm import client as llm
from lunch.llm.rate_limit import RateLimiter


class Out(BaseModel):
    x: int


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        msg = SimpleNamespace(content=self.replies.pop(0))
        return SimpleNamespace(usage=usage, choices=[SimpleNamespace(message=msg)])


@pytest.fixture
def nvidia(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nvidia")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("LLM_MAX_RPM", "1000000")
    monkeypatch.setattr(llm, "_limiter", None)


def test_mock_returns_given_object(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    obj, usage = llm.chat_json("agent", [], Out, mock_obj=Out(x=1))
    assert obj.x == 1 and usage["tokens_in"] == 0


def test_retries_format_errors_then_succeeds(nvidia):
    fake = FakeClient(["말만 함", '<think>{"y":1}</think>```json\n{"x": "아님"}\n```', '{"x": 3}'])
    obj, usage = llm.chat_json("agent", [{"role": "user", "content": "hi"}], Out, client=fake)
    assert obj.x == 3
    assert len(fake.calls) == 3 and usage["tokens_in"] == 30
    assert fake.calls[0]["extra_body"]["guided_json"]["properties"]["x"]["type"] == "integer"
    assert "형식 오류" in fake.calls[2]["messages"][-1]["content"]


def test_check_failure_counts_as_format_error(nvidia):
    def check(obj):
        if obj.x < 0:
            raise ValueError("음수 금지")
    fake = FakeClient(['{"x": -1}', '{"x": 2}'])
    obj, _ = llm.chat_json("agent", [], Out, check=check, client=fake)
    assert obj.x == 2


def test_gives_up_after_all_attempts(nvidia):
    fake = FakeClient(["bad"] * (llm.FORMAT_RETRIES + 1))
    with pytest.raises(llm.LLMFormatError):
        llm.chat_json("agent", [], Out, client=fake)
    assert len(fake.calls) == llm.FORMAT_RETRIES + 1


def test_rate_limiter_spaces_calls(monkeypatch):
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    limiter = RateLimiter(rpm=60)
    limiter.wait()
    limiter.wait()
    assert len(sleeps) == 1 and 0.9 < sleeps[0] <= 1.0
