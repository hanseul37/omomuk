"""LLM 호출은 이 모듈에서만 한다. 협상 코드는 provider를 모른다."""
import os
import re
import time

from openai import APIError, OpenAI
from pydantic import BaseModel

from server.llm import mock, tracing
from server.llm.rate_limit import make_limiter

FORMAT_RETRIES = 4  # 규칙 기반 발언 대체를 줄이려고 늘림 (총 5번 시도)
PROVIDERS = ("mock", "nvidia")

_client = None
_limiter = None
CALLS: list[dict] | None = None  # 평가(lunch eval)가 켜면 호출마다 {name, role, attempts, errors, violations, failed}를 모은다


class LLMFormatError(RuntimeError):
    def __init__(self, msg: str, usage: dict | None = None):
        super().__init__(msg)
        self.usage = usage  # 실패한 시도도 토큰은 썼으므로 기록용으로 넘긴다


def provider() -> str:
    name = os.environ.get("LLM_PROVIDER", "mock")
    if name not in PROVIDERS:
        raise RuntimeError(f"LLM_PROVIDER는 {PROVIDERS} 중 하나여야 한다: {name}")
    return name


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
        key = os.environ.get("NVIDIA_API_KEY")
        if not key:
            raise RuntimeError("NVIDIA_API_KEY 환경 변수가 비어 있다")
        base_url = os.environ.get("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
        # SDK가 429/5xx/연결 오류를 지수 백오프로 재시도한다. 대기는 최대 8초씩이라 10회면 약 1분,
        # 분당 한도를 다른 프로세스와 나눠 쓸 때도 한도가 풀릴 때까지 기다린다.
        _client = OpenAI(base_url=base_url, api_key=key, max_retries=10, timeout=60)
    return _client


def _wait_rate_limit() -> None:
    global _limiter
    if _limiter is None:
        _limiter = make_limiter(float(os.environ.get("LLM_MAX_RPM", "35")))
    _limiter.wait()


def _extract_json(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # 추론 모델의 생각 블록 제거
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("응답에 JSON 객체가 없다")
    return text[start:end + 1]


def chat_json(role, messages, model_cls: type[BaseModel], mock_obj=None, check=None, client=None, name=None):
    """messages를 보내고 model_cls로 검증된 객체와 사용량을 돌려준다.

    check(obj)가 ValueError를 던지면 형식 오류와 똑같이 재시도한다 (최대 FORMAT_RETRIES회).
    name: 추적(Langfuse)에 보일 이름 (예: '수아 R2'). 시도마다 generation이 남는다.
    """
    if provider() == "mock":
        if CALLS is not None:
            CALLS.append({"name": name, "role": role, "attempts": 1, "errors": [], "violations": [], "failed": False})
        return mock.respond(mock_obj)
    with tracing.observe(name or role, metadata={"role": role}) as turn:
        try:
            obj, usage = _chat_json(role, messages, model_cls, check, client)
        except LLMFormatError as e:  # 끝내 실패: 호출 측이 규칙 발언으로 대신한다
            tracing.update(turn, level="ERROR", status_message=str(e))
            if CALLS is not None:
                CALLS.append({"name": name, "role": role, "attempts": FORMAT_RETRIES + 1,
                              "errors": e.usage.get("errors", []), "violations": e.usage.get("violations", []),
                              "failed": True})
            raise
        except APIError as e:  # 백오프 재시도 뒤에도 API 실패 (한도·장애): LLM 품질과 따로 센다
            tracing.update(turn, level="ERROR", status_message=f"API 실패: {e}")
            if CALLS is not None:
                CALLS.append({"name": name, "role": role, "attempts": 0, "errors": [], "violations": [], "failed": False,
                              "api_error": True})
            raise
        if CALLS is not None:
            CALLS.append({"name": name, "role": role, "attempts": len(usage["errors"]) + 1, "errors": usage["errors"],
                          "violations": usage["violations"], "failed": False})
        tracing.update(turn, output=obj.model_dump(mode="json"), metadata={"role": role, **usage})
        return obj, usage


def _chat_json(role, messages, model_cls, check, client):
    client = client or _get_client()
    model = model_name(role)
    # NIM 권장 방식. json_object 모드는 빈 객체도 허용해서 쓰지 않는다.
    # 생각(thinking)은 끈다: 짧은 발언엔 필요 없고 응답만 느려진다. 모르는 모델은 이 값을 무시한다.
    kwargs = {"extra_body": {"guided_json": model_cls.model_json_schema(),
                             "chat_template_kwargs": {"enable_thinking": False}}}
    messages = list(messages)
    usage = {"tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "model": model, "errors": [], "violations": []}
    error = None
    temperature = 0.9 if role == "agent" else 0.7  # 에이전트 발언은 말투가 다양하도록 조금 더 높게
    for attempt in range(1, FORMAT_RETRIES + 2):
        _wait_rate_limit()
        with tracing.observe(f"시도 {attempt}", as_type="generation", model=model, input=list(messages),
                             model_parameters={"temperature": temperature}) as gen:
            start = time.perf_counter()
            resp = client.chat.completions.create(model=model, messages=messages, temperature=temperature, **kwargs)
            usage["latency_ms"] += int((time.perf_counter() - start) * 1000)
            if resp.usage:
                usage["tokens_in"] += resp.usage.prompt_tokens
                usage["tokens_out"] += resp.usage.completion_tokens
            msg = resp.choices[0].message
            # 추론 모델은 guided_json 결과를 본문 대신 reasoning_content에 담기도 한다.
            text = msg.content or (getattr(msg, "model_extra", None) or {}).get("reasoning_content") or ""
            tokens = {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens} if resp.usage else None
            try:
                obj = model_cls.model_validate_json(_extract_json(text))
                if check:
                    check(obj)
                tracing.update(gen, output=text, usage_details=tokens)
                usage["attempts"] = attempt
                return obj, usage
            except ValueError as e:  # pydantic ValidationError도 ValueError다
                error = e
                usage["errors"].append(str(e))
                # 위반 종류는 검사가 붙여 보낸 꼬리표(CheckError.kind). JSON·스키마 오류처럼 꼬리표가 없으면 format
                usage["violations"].append(getattr(e, "kind", "format"))
                # 어떤 검사에 걸려 다시 쓰게 했는지 남긴다 (프롬프트를 고칠 때 가장 많이 보는 정보)
                tracing.update(gen, output=text, usage_details=tokens, level="WARNING", status_message=str(e)[:500])
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": f"형식 오류: {e}\n스키마에 맞는 JSON 객체 하나만 다시 출력해."}]
    usage["attempts"] = FORMAT_RETRIES + 1
    raise LLMFormatError(f"{FORMAT_RETRIES + 1}회 시도 후에도 형식 오류: {error}", usage)
