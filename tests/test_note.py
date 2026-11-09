from types import SimpleNamespace

import pytest

import server.llm.client as llm
from server.note import keyword_parse, merge, parse_note


def test_mock_picks_only_literal_options(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    parsed, usage = parse_note("국물 많이 당기고 5분 안쪽이 좋겠어요")
    assert parsed == {"kinds": ["국물"], "kinds_level": "많이", "tastes_level": "많이", "walk": "5분"}
    assert usage["tokens_in"] == 0
    assert keyword_parse("어제 술 마셨어요").model_dump(exclude_defaults=True) == {}


def test_buttons_win_and_lists_merge():
    answers = {"kinds": ["밥"], "walk": "10분"}
    assert merge(answers, {"kinds": ["국물", "밥"], "walk": "5분", "amount": "가볍게"}) == \
        {"kinds": ["밥", "국물"], "walk": "10분", "amount": "가볍게"}


def test_llm_result_is_validated_against_options(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nvidia")
    monkeypatch.setenv("AGENT_MODEL", "test-model")
    monkeypatch.setenv("LLM_MAX_RPM", "1000000")
    monkeypatch.setattr(llm, "_limiter", None)
    replies = ['{"kinds": ["해장국"]}', '{"kinds": ["국물"], "kinds_level": "많이", "tastes": [], "walk": null}']

    def create(**kw):
        msg = SimpleNamespace(content=replies.pop(0))
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
                               choices=[SimpleNamespace(message=msg)])
    monkeypatch.setattr(llm, "_get_client", lambda: SimpleNamespace(chat=SimpleNamespace(
        completions=SimpleNamespace(create=create))))
    parsed, _ = parse_note("어제 회식해서 해장 진짜 필요해요")
    assert parsed == {"kinds": ["국물"], "kinds_level": "많이"}  # 선택지에 없는 '해장국'은 다시 쓰게 한다


@pytest.mark.nvidia
def test_live_hangover():
    parsed, _ = parse_note("어제 회식해서 술을 너무 많이 마셨어요. 11시 40분에 미팅도 있어요")
    assert "국물" in parsed.get("kinds", []) and parsed.get("walk") == "5분", parsed
