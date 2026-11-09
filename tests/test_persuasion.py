import pytest

from server.negotiation import agents
from server.negotiation.persuasion import compromise, objectors, persuasion, stance, swayed, verify
from server.negotiation.protocol import Argument, Message, State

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


def test_generic_menu_word_and_copied_history_tail_are_dropped_not_rejected():
    s = state()
    # '면'은 메뉴가 아니라 성격 단어: 거짓 메뉴로 다시 쓰게 하지 않고 근거만 뺀다
    m = say("a", 1, "propose", "x", [Argument(kind="menu", to="b", menu="면")],
            reason="면 요리도 있어서 수아님도 드실 수 있어요. [근거: menu→b 면, group]")
    agents.make_check("a", 1, s)(m)
    assert m.arguments == [] and m.reason == "면 요리도 있어서 수아님도 드실 수 있어요."  # 기록 꼬리는 떼어 낸다


def test_group_counts_once_and_not_for_objector_and_attrition_is_not_persuasion():
    s = state()
    s.history = [say("a", 1, "propose", "x"), say("b", 1, "propose", "y"),
                 say("a", 2, "support", "x", [Argument(kind="group")]), say("b", 2, "object", "x"),
                 say("a", 3, "support", "x", [Argument(kind="group")])]
    users = dict(USERS, c={"name": "민호", "private": {}, "negotiation_style": "stubborn", "preferences": {}})
    s3 = State(users, REST, {**state().preds, ("c", "x"): 4.0, ("c", "y"): 4.5}, {}, {},
               shortlist=["x", "y"], history=[say("a", 1, "propose", "x"), say("b", 1, "propose", "x"),
                                              say("c", 1, "propose", "y"),
                                              say("a", 2, "support", "x", [Argument(kind="group")]),
                                              say("b", 2, "support", "x", [Argument(kind="group")])])
    assert persuasion(s3, "c", 3)[3] == pytest.approx(0.3 + 0.15 + 0.2)  # 두 사람이 말해도 '무난함'은 한 번
    ok, reasons, gap, tol = persuasion(s, "b", 4)  # 수아는 x에 반대했으니 '무난함'은 답이 아니다
    assert not ok and reasons == [] and tol == pytest.approx(0.6)
    ok, reasons, _, _ = persuasion(s, "b", 8)  # 라운드가 길어져 받아들이는 건 설득이 아니라 양보
    assert ok and reasons == []
    assert agents.rule_message("b", 8, s).persuaded_by is None


def test_objection_brings_compromise_and_echoing_a_supporter_is_rejected():
    s = state()
    s.history = [say("a", 1, "propose", "x"), say("b", 1, "propose", "x"), say("a", 2, "support", "x"), say("b", 2, "object", "x")]
    assert [m.agent for m in objectors(s, 3)] == ["b"]
    assert compromise(s) == "x"  # 가장 덜 만족하는 사람 기준: x는 3.6, y는 2.0
    s.history = [say("a", 1, "propose", "x"), say("b", 1, "support", "x", reason="찬성해요")]
    with pytest.raises(ValueError, match="찬성했을 뿐"):
        agents.make_check("a", 2, s)(say("a", 2, "support", "x", reason="수아님 말씀처럼 가쯔미는 돈까스가 좋아요"))


def test_fairer_counter_proposal_wins_over_sticky_leader():
    """선두가 끝까지 가지 않는다: 모두에게 고른 절충안이 나오면 손해가 작은 사람은 옮겨 간다."""
    users = dict(USERS, c={"name": "민호", "private": {}, "negotiation_style": "peacemaker", "preferences": {}})
    preds = {("a", "x"): 4.7, ("a", "y"): 3.6, ("b", "x"): 4.4, ("b", "y"): 4.6, ("c", "x"): 4.5, ("c", "y"): 4.4}
    s = State(users, REST, preds, {}, {}, answers={"b": {"kinds": ["면"]}}, shortlist=["x", "y"],
              history=[say("a", 1, "propose", "x"), say("b", 1, "propose", "y"), say("c", 1, "propose", "y"),
                       say("a", 2, "counter_propose", "x", [Argument(kind="menu", to="b", menu="우동")]),
                       say("b", 2, "support", "y"), say("c", 2, "support", "y")])
    assert s.leader(3) == "y"
    alt, why = swayed(s, "b", 3)
    assert alt == "x" and any("우동" in w for w in why) and "3.6 → 4.4" in why[-1]
    assert agents.rule_message("b", 3, s).target_restaurant_id == "x"
    with pytest.raises(ValueError, match="절충안"):  # 선두를 계속 미는 발언은 다시 쓰게 한다
        agents.make_check("b", 3, s)(say("b", 3, "support", "y", reason="저는 샐러디가 좋아요"))
    agents.make_check("b", 3, s)(say("b", 3, "support", "x", reason="지훈님 말대로 우동이 있으면 저도 괜찮아요"))
    assert swayed(s, "a", 3) == (None, [])  # 자기 절충안을 미는 사람은 옮겨 갈 곳이 없다
    st = stance(s, "b", 3)  # 옮겨 가는 게 받아들이는 것보다 앞선다: 기록되는 설득 근거도 절충안 쪽
    assert st.move_to == "x" and not st.accepts
    assert "우동" in st.persuaded_by("x") and st.persuaded_by("y") is None


def test_near_repeat_rejected_and_overused_phrases_listed():
    s = state()
    s.history = [say("a", 1, "propose", "x", reason="오늘은 밥이 간절하거든요. 가쯔미는 돈까스에 밥이 잘 어울려요."),
                 say("b", 1, "propose", "y", reason="샐러디는 가벼워서 다 같이 가요."),
                 say("b", 2, "support", "y", reason="다 같이 가요, 샐러디 좋아요."),
                 say("a", 2, "support", "x", reason="다 같이 가요. 돈까스 좋아요.")]
    with pytest.raises(ValueError, match="그대로 반복"):
        agents.make_check("a", 3, s)(say("a", 3, "support", "x", reason="오늘은 밥이 정말 간절하거든요. 가쯔미는 돈까스에 밥이 잘 어울려요."))
    agents.make_check("a", 3, s)(say("a", 3, "support", "x", reason="수아님, 샐러드도 좋지만 든든하게 돈까스 어때요?"))
    assert agents.overused(s) == "'다 같이', '같이 가요'"
    # 같은 식당 이름이 들어가 비슷해 보일 뿐인 다른 말은 반복이 아니다
    s.history = [say("a", 2, "support", "x", reason="가쯔미 돈까스가 바삭해서 좋아요.")]
    agents.make_check("a", 3, s)(say("a", 3, "support", "x", reason="가쯔미면 저도 우동 때문에 좋아요."))


def test_argument_target_by_name_is_resolved_and_unverifiable_dropped():
    s = state()
    m = say("a", 1, "propose", "x", [Argument(kind="menu", to="수아님", menu="우동"), Argument(kind="group"),
                                     Argument(kind="menu", to="b", menu="돈까스")], reason="우동이 있어 다 같이 좋아요")
    agents.make_check("a", 1, s)(m)  # 수아님 → b, 우동은 수아(면)에게 맞음. x는 전체 1위라 group도 맞다. 돈까스는 수아 취향이 아니라 빠진다
    assert [(a.kind, a.to, a.menu) for a in m.arguments] == [("menu", "b", "우동"), ("group", None, None)]
