import os

import pytest

from server.llm.client import chat_json
from server.negotiation.protocol import Message

pytestmark = pytest.mark.nvidia


@pytest.mark.skipif(not os.environ.get("NVIDIA_API_KEY"), reason="NVIDIA_API_KEY 없음")
def test_chat_json_live(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nvidia")
    msgs = [{"role": "user", "content":
             '점심 협상 발언을 JSON으로만 출력해: {"agent": "u_test", "round": 1, "action": "propose", '
             '"target_restaurant_id": "r_001", "score": 8, "reason": "<한 문장>", "concession": null}'}]
    obj, usage = chat_json("agent", msgs, Message)
    assert obj.reason
    assert usage["tokens_in"] > 0 and usage["latency_ms"] > 0
