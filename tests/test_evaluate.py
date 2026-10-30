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
