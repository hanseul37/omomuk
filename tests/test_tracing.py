import contextlib
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

import server.llm.client as llm
from server.llm import tracing


class Out(BaseModel):
    x: int


class FakeLangfuse:
    def __init__(self):
        self.obs = []

    @contextlib.contextmanager
    def start_as_current_observation(self, name, as_type="span", **fields):
        o = SimpleNamespace(name=name, as_type=as_type, fields=dict(fields), updates={})
        o.update = lambda **kw: o.updates.update(kw)
        self.obs.append(o)
        yield o

    def flush(self):
        pass


def fake_openai(replies):
    def create(**kw):
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2),
                               choices=[SimpleNamespace(message=SimpleNamespace(content=replies.pop(0)))])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


@pytest.fixture
def lf(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nvidia")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("LLM_MAX_RPM", "1000000")
    monkeypatch.setattr(llm, "_limiter", None)
    fake = FakeLangfuse()
    monkeypatch.setattr(tracing, "_client", fake)
    return fake


def test_retry_shows_as_warning_generation(lf):
    obj, _ = llm.chat_json("agent", [], Out, client=fake_openai(['{"x": "아님"}', '{"x": 1}']), name="수아 R2")
    turn, first, second = lf.obs
    assert obj.x == 1 and turn.name == "수아 R2" and turn.updates["output"] == {"x": 1}
    assert first.as_type == second.as_type == "generation" and first.fields["model"] == "test-model"
    assert first.updates["level"] == "WARNING" and "x" in first.updates["status_message"]
    assert "level" not in second.updates and second.updates["usage_details"] == {"input": 3, "output": 2}


def test_final_failure_marks_turn_error(lf):
    with pytest.raises(llm.LLMFormatError):
        llm.chat_json("agent", [], Out, client=fake_openai(["x"] * (llm.FORMAT_RETRIES + 1)))
    assert lf.obs[0].updates["level"] == "ERROR" and len(lf.obs) == llm.FORMAT_RETRIES + 2


def test_off_without_keys(monkeypatch):
    monkeypatch.setattr(tracing, "_client", None)
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert tracing.client() is None
    with tracing.observe("x") as o:
        assert o is None
