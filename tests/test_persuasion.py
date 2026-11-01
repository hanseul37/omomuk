import pytest

from lunch.negotiation import agents
from lunch.negotiation.persuasion import persuasion, verify
from lunch.negotiation.protocol import Argument, Message, State

USERS = {"a": {"name": "지훈", "private": {}, "negotiation_style": "stubborn", "preferences": {}},
         "b": {"name": "수아", "private": {}, "negotiation_style": "stubborn", "preferences": {}}}
REST = {"x": {"name": "가쯔미", "category": "일식", "tags": ["돈까스", "우동", "고기", "면"]},
        "y": {"name": "샐러디", "category": "샐러드", "tags": ["샐러드"]}}


def state(points=None):
    preds = {("a", "x"): 4.8, ("a", "y"): 2.0, ("b", "x"): 3.6, ("b", "y"): 4.5}
    return State(USERS, REST, preds, points or {}, {}, answers={"a": {"kinds": ["고기"]}, "b": {"kinds": ["면"]}},
                 shortlist=["x", "y"])


def say(agent, rnd, action, rid, args=(), reason="이유가 있어요"):
    return Message(agent=agent, round=rnd, action=action, target_restaurant_id=rid, reason=reason, arguments=list(args))


def test_verify_facts():
    s = state()
    assert verify(s, "a", "x", Argument(kind="menu", to="b", menu="우동")) is None       # 우동(면) 있음, 수아는 면
    assert "근거가 없다" in verify(s, "a", "x", Argument(kind="menu", to="b", menu="짜장면"))
    assert "맞지 않는다" in verify(s, "b", "x", Argument(kind="menu", to="a", menu="우동"))  # 지훈은 고기
    assert verify(s, "a", "x", Argument(kind="fairness", to="b")) is not None               # 양보 포인트 없음
    assert verify(state({"a": 1.0}), "a", "x", Argument(kind="fairness", to="b")) is None


def test_verified_argument_persuades():
    s = state()
    s.history = [say("a", 1, "propose", "x"), say("b", 1, "propose", "x")]  # 선두 x
    assert persuasion(s, "b", 2)[0] is False  # 수아: 최선(4.5)보다 0.9 낮음 > 고집형 허용 0.3
    s.history = [say("a", 1, "propose", "x", [Argument(kind="menu", to="b", menu="우동")]), say("b", 1, "propose", "x")]
    ok, reasons, gap, tol = persuasion(s, "b", 2)
    assert not ok and tol == pytest.approx(0.6)  # 메뉴 근거 +0.3, 아직 부족
    s.history = [say("b", 2, "counter_propose", "y"),
                 say("a", 3, "support", "x", [Argument(kind="menu", to="b", menu="우동"), Argument(kind="group")])]
    ok, reasons, _, _ = persuasion(s, "b", 4)  # 라운드가 지나고(+0.3) 지난 라운드 근거 두 개(+0.5)면 설득된다
    assert ok and any("우동" in r for r in reasons)
    s.history.append(say("b", 3, "support", "x"))
    assert persuasion(s, "b", 4)[0] is False  # 이미 x를 밀고 있었으면 설득된 게 아니다
    msg = agents.rule_message("b", 4, s)
    assert msg.persuaded_by is None and msg.action == "support"


def test_persuaded_agent_must_agree_and_false_claim_rejected():
    s = state()
    s.history = [say("a", 3, "support", "x", [Argument(kind="menu", to="b", menu="우동"), Argument(kind="group")])]
    with pytest.raises(ValueError, match="설득됐다"):
        agents.make_check("b", 4, s)(say("b", 4, "counter_propose", "y", reason="저는 샐러디가 좋아요"))
    agents.make_check("b", 4, s)(say("b", 4, "concede", "x", reason="지훈님 말씀대로 우동이 있으면 저도 괜찮아요"))
    with pytest.raises(ValueError, match="사실이 아니다"):
        agents.make_check("a", 4, s)(say("a", 4, "support", "x", [Argument(kind="menu", to="b", menu="짜장면")],
                                         reason="짜장면도 있어서 수아님도 괜찮아요"))


def test_argument_aimed_at_myself_is_dropped_not_rejected():
    s = state()
    m = say("a", 1, "propose", "x", [Argument(kind="menu", to="a", menu="돈까스")], reason="돈까스가 있어서 좋아요")
    agents.make_check("a", 1, s)(m)
    assert m.arguments == []


def test_argument_target_by_name_is_resolved_and_unverifiable_dropped():
    s = state()
    m = say("a", 1, "propose", "x", [Argument(kind="menu", to="수아님", menu="우동"), Argument(kind="group"),
                                     Argument(kind="menu", to="b", menu="돈까스")], reason="우동이 있어 다 같이 좋아요")
    agents.make_check("a", 1, s)(m)  # 수아님 → b, 우동은 수아(면)에게 맞음. x는 전체 1위라 group도 맞다. 돈까스는 수아 취향이 아니라 빠진다
    assert [(a.kind, a.to, a.menu) for a in m.arguments] == [("menu", "b", "우동"), ("group", None, None)]
