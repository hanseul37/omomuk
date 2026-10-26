"""LLM 호출은 이 모듈에서만 한다. 협상 코드는 provider를 모른다."""
import os
import re
import time

from openai import OpenAI
from pydantic import BaseModel

from lunch.llm import mock
from lunch.llm.rate_limit import RateLimiter

FORMAT_RETRIES = 2
OLLAMA_BASE_URL = "http://localhost:11434/v1"

_client = None
_limiter = None


class LLMFormatError(RuntimeError):
    pass


def provider() -> str:
    return os.environ.get("LLM_PROVIDER", "mock")


def model_name(role: str) -> str:
    if provider() == "mock":
        return "mock"
    key = "AGENT_MODEL" if role == "agent" else "MEDIATOR_MODEL"
    name = os.environ.get(key)
    if not name:
        raise RuntimeError(f"{key} 환경 변수가 비어 있다")
    return name


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        if provider() == "nvidia":
            key = os.environ.get("NVIDIA_API_KEY")
            if not key:
                raise RuntimeError("NVIDIA_API_KEY 환경 변수가 비어 있다")
            base_url = os.environ.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
        else:
            key, base_url = "ollama", os.environ.get("OLLAMA_BASE_URL", OLLAMA_BASE_URL)
        # SDK가 429/5xx/연결 오류를 지수 백오프로 재시도한다.
        _client = OpenAI(base_url=base_url, api_key=key, max_retries=5, timeout=60)
    return _client


def _wait_rate_limit() -> None:
    global _limiter
    if provider() != "nvidia":
        return
    if _limiter is None:
        _limiter = RateLimiter(float(os.environ.get("LLM_RPM", "35")))
    _limiter.wait()


def _schema_kwargs(schema: dict) -> dict:
    if provider() == "nvidia":
        # NIM 권장 방식. json_object 모드는 빈 객체도 허용해서 쓰지 않는다.
        return {"extra_body": {"guided_json": schema}}
    return {"response_format": {"type": "json_schema", "json_schema": {"name": "message", "schema": schema}}}


def _extract_json(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # 추론 모델의 생각 블록 제거
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("응답에 JSON 객체가 없다")
    return text[start:end + 1]


def chat_json(role, messages, model_cls: type[BaseModel], mock_obj=None, check=None, client=None):
    """messages를 보내고 model_cls로 검증된 객체와 사용량을 돌려준다.

    check(obj)가 ValueError를 던지면 형식 오류와 똑같이 재시도한다 (최대 FORMAT_RETRIES회).
    """
    if provider() == "mock":
        return mock.respond(mock_obj)
    client = client or _get_client()
    model = model_name(role)
    kwargs = _schema_kwargs(model_cls.model_json_schema())
    messages = list(messages)
    usage = {"tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "model": model}
    error = None
    for _ in range(FORMAT_RETRIES + 1):
        _wait_rate_limit()
        start = time.perf_counter()
        resp = client.chat.completions.create(model=model, messages=messages, temperature=0.7, **kwargs)
        usage["latency_ms"] += int((time.perf_counter() - start) * 1000)
        if resp.usage:
            usage["tokens_in"] += resp.usage.prompt_tokens
            usage["tokens_out"] += resp.usage.completion_tokens
        text = resp.choices[0].message.content or ""
        try:
            obj = model_cls.model_validate_json(_extract_json(text))
            if check:
                check(obj)
            return obj, usage
        except ValueError as e:  # pydantic ValidationError도 ValueError다
            error = e
            messages += [{"role": "assistant", "content": text},
                         {"role": "user", "content": f"형식 오류: {e}\n스키마에 맞는 JSON 객체 하나만 다시 출력해."}]
    raise LLMFormatError(f"{FORMAT_RETRIES + 1}회 시도 후에도 형식 오류: {error}")
