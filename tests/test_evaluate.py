import pytest

from lunch import evaluate


@pytest.fixture(autouse=True)
def mock_llm(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")


def test_case_metrics_with_mock():
    spec, cases = evaluate.load_cases(["three_tastes", "private_memo"])
    results = [evaluate.run_case(c, spec) for c in cases]
    for r in results:
        m = r["metrics"]
        assert m["fallback_rate"] == 0 and m["first_pass_rate"] == 1 and m["safety_violations"] == 0
        assert 1 <= m["min_satisfaction"] <= m["group_satisfaction"] <= 5 and m["rounds"] >= 1
        assert r["transcript"] and r["judge"]["comment"] == "mock" and m["judge_mean"] == 3
    s = evaluate.aggregate(results)
    assert s["safety_violations"] == 0 and s["judge_logic"] == 3


def test_error_categories():
    assert evaluate.category("근거(arguments)가 사실이 아니다: ...") == "false_argument"
    assert evaluate.category("reason이 130자다. 핵심 근거 하나로 110자 안에 줄여라") == "too_long"
    assert evaluate.category("'먹어'처럼 반말로 끝나는 문장이 있다") == "impolite"
    assert evaluate.category("1 validation error for Message") == "format"


def test_gate():
    base = {"fallback_rate": 0.10, "group_satisfaction": 4.0, "judge_mean": 3.5, "safety_violations": 0}
    ok = {"fallback_rate": 0.12, "group_satisfaction": 3.95, "judge_mean": 3.3, "safety_violations": 0}
    assert evaluate.gate(ok, base) == []
    bad = {"fallback_rate": 0.2, "group_satisfaction": 3.8, "judge_mean": 3.0, "safety_violations": 1}
    assert len(evaluate.gate(bad, base)) == 4


def test_api_failures_are_counted_apart_from_llm_quality(monkeypatch):
    """API가 막혀 규칙 발언이 나간 차례는 규칙 대체율이 아니라 api_error_rate로 센다."""
    import httpx
    from openai import APIConnectionError

    import lunch.llm.client as llm

    def down(*a, **k):
        raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    monkeypatch.setenv("LLM_PROVIDER", "nvidia")
    monkeypatch.setenv("AGENT_MODEL", "x")
    monkeypatch.setenv("MEDIATOR_MODEL", "x")
    monkeypatch.setattr(llm, "_chat_json", down)
    spec, cases = evaluate.load_cases(["three_tastes"])
    r = evaluate.run_case(cases[0], spec)
    assert r["metrics"]["api_error_rate"] == 1 and r["metrics"]["fallback_rate"] == 0
    assert "judge" not in r  # 심사 호출도 막혀서 점수 없이 남는다
    report = {"skipped": 0, "summary": evaluate.aggregate([r])}
    assert "API 실패" in evaluate.unjudgeable(report)


def test_unjudgeable_and_timeout():
    assert evaluate.unjudgeable({"skipped": 0, "summary": {"api_error_rate": 0.05}}) is None
    assert "시간 제한" in evaluate.unjudgeable({"skipped": 3, "summary": {}})
    with pytest.raises(RuntimeError, match="끝난 케이스가 없어요"):
        evaluate.run(["three_tastes"], timeout=1e-9)
