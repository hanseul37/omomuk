import os
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from server.llm import client as llm
from server.llm.rate_limit import RateLimiter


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


def test_violation_kind_comes_from_the_check_not_its_wording(nvidia):
    from server.negotiation.protocol import CheckError

    def check(obj):  # 문장에 '예상 만족도'가 있어도 검사가 붙인 꼬리표(stock)로 센다
        if obj.x == 1:
            raise CheckError("stock", "'예상 만족도' 같은 상투적인 말 대신 내 캐릭터 말투로 새롭게 말해라")
    fake = FakeClient(["말만 함", '{"x": 1}', '{"x": 2}'])
    _, usage = llm.chat_json("agent", [], Out, check=check, client=fake)
    assert usage["violations"] == ["format", "stock"] and usage["attempts"] == 3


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


def test_rate_limit_falls_back_to_process_without_redis(monkeypatch):
    from server.llm.rate_limit import SharedRateLimiter, make_limiter
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # 아무도 듣지 않는 포트
    assert type(make_limiter(60)) is RateLimiter

    class Broken:  # 처음엔 붙었다가 끊긴 Redis
        def register_script(self, _):
            def run(**_):
                raise ConnectionError("끊김")
            return run
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    shared = SharedRateLimiter(60, Broken())
    shared.wait()
    shared.wait()
    assert len(sleeps) == 1 and 0.9 < sleeps[0] <= 1.0  # 이 프로세스만 세며 계속 돈다


@pytest.mark.skipif(not os.environ.get("TEST_REDIS_URL"), reason="TEST_REDIS_URL 없음")
def test_rate_limit_is_shared_across_processes(monkeypatch):
    """두 프로세스(인스턴스)가 같은 Redis를 쓰면 합쳐서 간격을 지킨다."""
    from redis import Redis

    from server.llm.rate_limit import SharedRateLimiter
    r = Redis.from_url(os.environ["TEST_REDIS_URL"])
    key = f"test:llm:{os.getpid()}"
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    a, b = SharedRateLimiter(60, r, key), SharedRateLimiter(60, r, key)
    a.wait()
    b.wait()  # 다른 인스턴스지만 a가 예약한 칸 다음으로 밀린다
    assert sleeps[0] < 0.1 and 0.9 < sleeps[1] <= 1.0
    r.delete(key)
