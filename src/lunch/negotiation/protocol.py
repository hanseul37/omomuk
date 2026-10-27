from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

Action = Literal["propose", "support", "object", "counter_propose", "concede", "veto", "decide"]


class Message(BaseModel):
    """에이전트·중재자가 주고받는 유일한 메시지 형식 (docs/negotiation_protocol.md)."""

    agent: str
    round: int
    action: Action
    target_restaurant_id: str
    score: float | None = Field(default=None, ge=1, le=10)
    reason: str = Field(min_length=1)
    concession: str | None = None


@dataclass
class State:
    users: dict[str, dict]                   # user_id -> 프로필
    candidates: dict[str, dict]              # restaurant_id -> 식당, 그룹 점수 순
    preds: dict[tuple[str, str], float]      # 예상 만족도 1~5
    points: dict[str, float]                 # 최근 2주 양보 포인트
    notes: dict[str, str]
    answers: dict[str, dict] = field(default_factory=dict)   # 오늘의 취향 답변
    shortlist: list[str] = field(default_factory=list)
    history: list[Message] = field(default_factory=list)

    def ranked(self, uid: str) -> list[str]:
        # sorted는 안정 정렬이라 동점이면 후보 순서를 따른다.
        return sorted(self.candidates, key=lambda r: self.preds[(uid, r)], reverse=True)

    def group_score(self, rid: str) -> float:
        # 양보 포인트가 높은 사람의 선호에 가중치를 준다.
        return sum((1 + 0.5 * self.points.get(u, 0)) * self.preds[(u, rid)] for u in self.users)

    def leader(self) -> str:
        counters = [m for m in self.history if m.action == "counter_propose"]
        return counters[-1].target_restaurant_id if counters else self.shortlist[0]
