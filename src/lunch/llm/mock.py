def respond(mock_obj):
    """mock provider: 호출 측이 넘긴 규칙 기반 응답을 그대로 돌려준다."""
    if mock_obj is None:
        raise ValueError("LLM_PROVIDER=mock 에서는 mock 응답이 필요하다")
    return mock_obj, {"tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "model": "mock"}
