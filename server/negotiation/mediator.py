import sys

from openai import APIError

from server.llm.client import LLMFormatError, chat_json
from server.negotiation.agents import check_text, history_lines, render
from server.negotiation.protocol import Message, State


def decide(s: State, rnd: int) -> tuple[Message, dict]:
    """합의 실패 시 판정. 결정은 코드가 하고 LLM은 이유만 쓴다."""
    winner = max(s.shortlist, key=s.group_score)
    name = s.candidates[winner]["name"]
    rule = Message(agent="mediator", round=rnd, action="decide", target_restaurant_id=winner,
                   reason=f"합의가 안 돼서 양보 포인트를 반영한 그룹 점수로 정했어요. "
                          f"{name}이(가) {s.group_score(winner):.1f}점으로 가장 높아요.")
    names = {u: p["name"] for u, p in s.users.items()}
    prompt = render(
        "mediator.md", round=rnd, winner_id=winner, winner=name,
        scores="\n".join(f"- {r} {s.candidates[r]['name']}: {s.group_score(r):.1f}" for r in s.shortlist),
        points="\n".join(f"- {names[u]}: {s.points.get(u, 0)}" for u in s.users),
        history=history_lines(s))
    msgs = [{"role": "system", "content": prompt},
            {"role": "user", "content": "판정 메시지를 JSON 하나로 출력해."}]
    try:
        obj, usage = chat_json("mediator", msgs, Message, mock_obj=rule, check=lambda m: check_text(m.reason),
                               name="중재자 판정")
    except LLMFormatError as e:
        obj, usage = rule, e.usage | {"fallback": "format", "violation": (e.usage.get("violations") or [None])[-1]}
    except APIError as e:  # 판정은 코드가 이미 정했다. 이유 문장만 규칙으로 쓰고 협상은 끝낸다
        obj, usage = rule, {"tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "model": "api-error", "attempts": 0,
                            "fallback": "api"}
        print(f"[규칙 대체] 중재자: API 실패 {e}", file=sys.stderr)
    # LLM이 다른 식당을 골라도 코드 판정으로 덮어쓴다.
    return obj.model_copy(update={"agent": "mediator", "round": rnd, "action": "decide",
                                  "target_restaurant_id": winner}), usage
