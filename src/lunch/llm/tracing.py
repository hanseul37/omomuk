"""LLM 호출 추적 (Langfuse). LANGFUSE_ENABLED=true이고 키가 있을 때만 켜진다. 꺼져 있으면 아무것도 하지 않는다.

협상 하나 = trace 하나, 에이전트 차례 = span, LLM 호출 시도 = generation (재시도는 걸린 검사와 함께 WARNING).
Langfuse 서버가 없거나 죽어도 협상은 그대로 돈다 (보내기는 SDK가 백그라운드로 한다).
"""
import contextlib
import os
import sys

_client = None


def client():
    global _client
    if _client is None:
        enabled = os.environ.get("LANGFUSE_ENABLED", "").lower() in ("1", "true", "yes")
        if not (enabled and os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
            _client = False
        else:
            try:
                from langfuse import Langfuse
                _client = Langfuse(base_url=os.environ.get("LANGFUSE_HOST") or os.environ.get("LANGFUSE_BASE_URL"))
            except Exception as e:
                print(f"Langfuse를 켜지 못해 추적 없이 진행해요: {e}", file=sys.stderr)
                _client = False
    return _client or None


@contextlib.contextmanager
def observe(name: str, as_type: str = "span", **fields):
    """with observe(...) as obs: 꺼져 있으면 obs는 None."""
    lf = client()
    if not lf:
        yield None
        return
    with lf.start_as_current_observation(name=name, as_type=as_type, **fields) as obs:
        yield obs


def update(obs, **fields) -> None:
    if obs is not None:
        obs.update(**fields)


def flush() -> None:
    """작업이 끝날 때 보낸다 (워커는 협상마다 프로세스가 끝나서 기다려 줘야 한다)."""
    if lf := client():
        lf.flush()
