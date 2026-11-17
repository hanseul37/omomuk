from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

Action = Literal["propose", "support", "object", "counter_propose", "concede", "veto", "decide"]


class CheckError(ValueError):
    """LLM 발언이 검사에 걸림: 위반 종류(kind)와 다시 쓰게 할 지시문. 평가·운영 기록은 kind로 센다."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class Argument(BaseModel):
    """다른 사람을 설득하는 근거. 코드가 사실인지 확인한다 (negotiation/persuasion.py)."""

    kind: Literal["menu", "fairness", "group"]  # 메뉴(그 사람도 먹을 메뉴가 있음) / 공정성(내가 양보를 더 함) / 다 같이 무난함
    to: str | None = None                       # 설득 대상 user_id (menu는 필수)
    menu: str | None = None                     # menu일 때 메뉴 이름


class Message(BaseModel):
    """에이전트·중재자가 주고받는 유일한 메시지 형식 (docs/negotiation_protocol.md)."""

    agent: str
    round: int
    action: Action
    target_restaurant_id: str
    score: float | None = Field(default=None, ge=1, le=10)  # 저장 시 코드가 예상 만족도(1~5)로 채운다
    reason: str = Field(min_length=1)
    concession: str | None = None
    arguments: list[Argument] = Field(default_factory=list, max_length=3)
    persuaded_by: str | None = None  # 코드가 채운다: 이 발언이 어떤 근거에 설득된 결과인지


@dataclass
class State:
    users: dict[str, dict]                   # user_id -> 프로필
    candidates: dict[str, dict]              # restaurant_id -> 식당, 그룹 점수 순
    preds: dict[tuple[str, str], float]      # 예상 만족도 1~5
    points: dict[str, float]                 # 최근 2주 양보 포인트
    notes: dict[str, str]
    answers: dict[str, dict] = field(default_factory=dict)   # 오늘의 취향 답변
    ratings: dict[tuple[str, str], dict] = field(default_factory=dict)  # (사람, 식당) → 내 지난 평가 (판단용, 비공개)
    shortlist: list[str] = field(default_factory=list)
    history: list[Message] = field(default_factory=list)
    whispers: dict[str, dict] = field(default_factory=dict)  # 이번 차례에 반영할 주인의 귓속말 {kind, text} (엔진이 차례마다 채움)
    api_down: bool = False  # API가 한 번 실패하면 남은 차례는 기다리지 않고 규칙 발언으로 (협상 시간 제한 안에 끝나게)

    def ranked(self, uid: str) -> list[str]:
        # sorted는 안정 정렬이라 동점이면 후보 순서를 따른다.
        return sorted(self.candidates, key=lambda r: self.preds[(uid, r)], reverse=True)

    def group_score(self, rid: str) -> float:
        # 양보 포인트가 높은 사람의 선호에 가중치를 준다.
        return sum((1 + 0.5 * self.points.get(u, 0)) * self.preds[(u, rid)] for u in self.users)

    def leader(self, rnd: int | None = None) -> str:
        """지금 선두 후보. rnd를 주면 그 전 라운드까지(끝난 라운드)의 발언만 본다.
        직전 라운드 지지(제안·찬성·양보·절충안 +1, 반대 -1)가 가장 많은 곳. 동점이면 1라운드 제안 수, 그다음 그룹 점수.
        마지막 절충안을 무조건 선두로 삼으면 다수가 찬성한 곳이 한 사람의 절충안에 밀린다."""
        done = [m for m in self.history if rnd is None or m.round < rnd]
        last = max((m.round for m in done), default=0)
        pool = list(dict.fromkeys(self.shortlist + [m.target_restaurant_id for m in done
                                                    if m.action == "counter_propose"]))
        stance = {r: 0 for r in pool}
        for m in done:
            if m.round == last and m.target_restaurant_id in stance:
                stance[m.target_restaurant_id] += -1 if m.action == "object" else 1
        proposed = {r: sum(m.round == 1 and m.action == "propose" and m.target_restaurant_id == r for m in done)
                    for r in pool}
        return max(pool, key=lambda r: (stance[r], proposed[r], self.group_score(r)))

    def votes(self, rid: str, rnd: int) -> tuple[int, int]:
        """직전 라운드에서 rid에 대한 (찬성·양보, 반대) 수. 에이전트가 '다수가 원한다'를 지어내지 않게 사실로 알려 준다."""
        prev = [m for m in self.history if m.round == rnd - 1 and m.target_restaurant_id == rid]
        return (sum(m.action in ("support", "concede", "propose", "counter_propose") for m in prev),
                sum(m.action == "object" for m in prev))
