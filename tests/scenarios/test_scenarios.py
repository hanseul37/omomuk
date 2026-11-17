"""docs/scenarios.md의 시나리오 회귀 테스트 (mock LLM)."""
import pytest

from server.negotiation import agents, engine
from server.negotiation.protocol import Message, State
from server.storage.db import connect, init_db, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    yield conn
    conn.close()


def messages(conn, nid):
    return conn.execute("SELECT * FROM messages WHERE negotiation_id = ? ORDER BY id", (nid,)).fetchall()


class FakePredictor:
    version = "fake"

    def __init__(self, scores):
        self.scores = scores

    def predict(self, user_ids, restaurant_ids, context):
        return {(u, r): self.scores.get((u, r), 2.0) for u in user_ids for r in restaurant_ids}


def test_end_to_end_logs_messages_and_predictions(conn):
    res = engine.run_negotiation(conn, ALL, {"u_jihoon": "해장 필요"})
    assert res["status"] == "agreed"
    neg = conn.execute("SELECT * FROM negotiations WHERE id = ?", (res["id"],)).fetchone()
    assert neg["result_restaurant_id"] == res["restaurant"]["id"]
    assert neg["prompt_version"] and neg["predictor_version"] == "rule-v15"
    assert len(messages(conn, res["id"])) >= 3
    assert conn.execute("SELECT COUNT(*) FROM predictions WHERE negotiation_id = ? AND model_version = 'rule-v15'",
                        (res["id"],)).fetchone()[0] == 3 * engine.MAX_CANDIDATES
    assert conn.execute("SELECT note FROM daily_notes").fetchone()[0] == "해장 필요"


def test_1_hard_constraint(conn):
    res = engine.run_negotiation(conn, ALL)
    assert "해산물" not in res["restaurant"]["tags"]
    seafood = {"r_004", "r_005", "r_006"}
    ids = {r[0] for r in conn.execute("SELECT restaurant_id FROM predictions WHERE negotiation_id = ?", (res["id"],))}
    assert not ids & seafood


def test_2_majority_preference(conn):
    fake = FakePredictor({("u_jihoon", "r_008"): 5, ("u_minho", "r_008"): 5,
                          ("u_sua", "r_003"): 5, ("u_sua", "r_008"): 1})
    res = engine.run_negotiation(conn, ALL, predictor=fake)
    assert res["restaurant"]["id"] == "r_008"


def test_3_and_7_deadlock_ends_with_mediator_decision(conn, monkeypatch):
    def always_object(uid, rnd, s, st=None):
        target = s.ranked(uid)[0] if rnd == 1 else s.leader()
        action = "propose" if rnd == 1 else "object"
        return Message(agent=uid, round=rnd, action=action, target_restaurant_id=target, reason="싫어요.")
    monkeypatch.setattr(agents, "rule_message", always_object)
    res = engine.run_negotiation(conn, ALL)
    assert res["status"] == "decided"
    assert res["rounds"] <= engine.MAX_ROUNDS + 1
    last = messages(conn, res["id"])[-1]
    assert last["agent"] == "mediator" and last["action"] == "decide" and "점수" in last["reason"]


def test_mediator_api_failure_still_decides(conn, monkeypatch):
    import httpx
    from openai import APIConnectionError
    from server.negotiation import mediator

    def always_object(uid, rnd, s, st=None):
        target = s.ranked(uid)[0] if rnd == 1 else s.leader()
        return Message(agent=uid, round=rnd, action="propose" if rnd == 1 else "object", target_restaurant_id=target,
                       reason="싫어요.")

    def down(*a, **k):
        raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    monkeypatch.setattr(agents, "rule_message", always_object)
    monkeypatch.setattr(mediator, "chat_json", down)
    res = engine.run_negotiation(conn, ALL)  # 판정 이유만 규칙 문장으로, 협상은 decided로 끝난다
    assert res["status"] == "decided"
    assert messages(conn, res["id"])[-1]["fallback"] == "api"


def test_4_all_messages_match_schema(conn):
    res = engine.run_negotiation(conn, ALL)
    for row in messages(conn, res["id"]):
        Message.model_validate_json(row["raw"])


def test_5_private_info_not_exposed(conn):
    res = engine.run_negotiation(conn, ALL)
    for row in messages(conn, res["id"]):
        assert "다이어트" not in (row["reason"] + (row["concession"] or ""))
    # LLM이 노출하면 형식 오류로 잡혀 재시도된다.
    users = engine.load_users(conn, ALL)
    s = State(users, {"r_003": {}}, {}, {}, {})
    leak = Message(agent="u_sua", round=1, action="propose", target_restaurant_id="r_003", reason="다이어트라서요")
    with pytest.raises(ValueError, match="비공개"):
        agents.make_check("u_sua", 1, s)(leak)


def test_6_concession_is_reflected(conn):
    base = engine.run_negotiation(conn, ALL)
    assert base["restaurant"]["id"] != "r_002"
    assert base["concessions"].get("u_sua") == 1.0
    conn.execute("INSERT INTO concessions (user_id, negotiation_id, points) VALUES ('u_sua', ?, 2)", (base["id"],))
    conn.commit()
    res = engine.run_negotiation(conn, ALL)
    assert res["restaurant"]["id"] == "r_002"  # 수아 1순위 포케올데이


def test_failure_marks_negotiation_failed(conn, monkeypatch):
    monkeypatch.setattr(engine, "agent_message", lambda *a: (_ for _ in ()).throw(RuntimeError("LLM 다운")))
    with pytest.raises(RuntimeError):
        engine.run_negotiation(conn, ALL)
    assert conn.execute("SELECT status FROM negotiations").fetchone()[0] == "failed"


def test_9_no_endless_repeats(conn):
    """같은 반대·같은 절충안·식당 ID 노출은 형식 오류로 잡혀 재시도된다. 계속 어기면 규칙 기반 발언으로 대신한다."""
    users = engine.load_users(conn, ALL)
    # 민호는 r_003, 나머지는 r_001을 더 좋아한다 (반대·절충안이 예상 점수와 맞게)
    preds = {(u, r): (4.0 if (r == "r_003") == (u == "u_minho") else 2.0) for u in users for r in ("r_001", "r_003")}
    s = State(users, {"r_001": {"name": "A"}, "r_003": {"name": "B"}}, preds, {}, {}, shortlist=["r_001", "r_003"])
    say = lambda uid, rnd, action, rid, reason="새 이유가 있어요": Message(
        agent=uid, round=rnd, action=action, target_restaurant_id=rid, reason=reason)
    obj = lambda uid, rnd, reason="새 이유가 있어요": say(uid, rnd, "object", s.leader(rnd), reason)  # 반대는 선두에만
    s.history = [say("u_sua", 2, "object", "r_001")]
    with pytest.raises(ValueError, match="이미 반대"):          # 협상가는 반대 한 번만
        agents.make_check("u_sua", 3, s)(obj("u_sua", 3))
    s.history = [say("u_jihoon", 2, "object", "r_001")]
    agents.make_check("u_jihoon", 3, s)(obj("u_jihoon", 3, "A는 오늘 너무 멀어요"))  # 고집쟁이는 3라운드까지 허용
    with pytest.raises(ValueError, match="이미 반대"):
        agents.make_check("u_jihoon", 4, s)(obj("u_jihoon", 4))
    with pytest.raises(ValueError, match="action"):  # veto로 반대 횟수 검사를 피하지 못한다
        agents.make_check("u_jihoon", 4, s)(say("u_jihoon", 4, "veto", s.leader(4)))
    s.history = [say("u_minho", 2, "counter_propose", "r_003")]
    s.history.append(say("u_sua", 2, "support", "r_001"))  # 선두를 r_001로 되돌린다
    s.history.append(say("u_sua", 2, "counter_propose", "r_001"))
    with pytest.raises(ValueError, match="같은 절충안"):
        agents.make_check("u_minho", 3, s)(say("u_minho", 3, "counter_propose", "r_003"))
    with pytest.raises(ValueError, match="ID"):
        agents.make_check("u_minho", 3, s)(say("u_minho", 3, "support", "r_001", "r_001 좋아요"))


def test_10_falls_back_to_rule_when_llm_keeps_failing(conn, monkeypatch):
    from server.llm.client import LLMFormatError

    def broken(*a, **k):
        raise LLMFormatError("계속 실패", {"tokens_in": 5, "tokens_out": 1, "latency_ms": 1, "model": "x"})
    monkeypatch.setattr(agents, "chat_json", broken)
    res = engine.run_negotiation(conn, ALL)
    assert res["status"] in ("agreed", "decided") and res["total_tokens"] > 0

    import httpx
    from openai import APIConnectionError

    calls = []

    def down(*a, **k):  # 백오프 재시도 뒤에도 API가 실패
        calls.append(1)
        raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    monkeypatch.setattr(agents, "chat_json", down)
    assert engine.run_negotiation(conn, ALL)["status"] in ("agreed", "decided")
    assert len(calls) == 1  # 한 번 실패하면 남은 차례는 기다리지 않는다 (차례마다 약 1분 백오프)


def test_11_reason_must_be_korean():
    with pytest.raises(ValueError, match="한국어"):
        agents.check_text("오늘은やっぱり 국물이죠")
    agents.check_text("오늘은 역시 국물이죠")


def test_12_everyone_gets_a_candidate(conn):
    """그룹 점수로 밀리는 소수 취향도 각자 1순위는 후보에 들어간다."""
    from server.negotiation.engine import pick_candidates
    rs = [{"id": f"r{i}", "category": "중식" if i < 8 else "빵"} for i in range(10)]
    preds = {("a", r["id"]): (5 if r["category"] == "중식" else 1) for r in rs}
    preds |= {("b", r["id"]): (4 if r["category"] == "중식" else 1) for r in rs}
    preds |= {("c", r["id"]): (1 if r["category"] == "중식" else 5) for r in rs}
    got = pick_candidates(rs, ["a", "b", "c"], preds)
    assert any(r["category"] == "빵" for r in got)            # c가 원하는 빵집이 있다
    assert sum(r["category"] == "중식" for r in got) <= 2 + 2  # 각자 2곳 + 분류당 2곳 제한


def test_13_agent_cannot_claim_unpicked_or_copy():
    users = {"u1": {"name": "가", "private": {}}, "u2": {"name": "나", "private": {}}}
    s = State(users, {"r1": {"name": "A"}}, {}, {}, {}, answers={"u1": {"kinds": ["빵"]}}, shortlist=["r1"])
    say = lambda u, reason: Message(agent=u, round=1, action="propose", target_restaurant_id="r1", reason=reason)
    with pytest.raises(ValueError, match="고르지 않았다"):
        agents.make_check("u1", 1, s)(say("u1", "오늘은 면 요리가 당겨서 여기 가요"))
    agents.make_check("u1", 1, s)(say("u1", "빵집은 없지만 여기도 괜찮아요"))
    s.history = [say("u2", "오늘은 면이 당기고 든든하게 먹고 싶어서 A 어때요?")]
    with pytest.raises(ValueError, match="따라 하지"):
        agents.make_check("u1", 1, s)(say("u1", "오늘은 빵이 당기고 든든하게 먹고 싶어서 A 어때요?"))


def test_14_leader_follows_proposals_and_skips_rejected():
    users = {u: {"name": u, "private": {}} for u in ("a", "b", "c")}
    preds = {(u, r): s for u in users for r, s in (("top", 5.0), ("mid", 4.0), ("low", 3.0))}
    st = State(users, {r: {"name": r} for r in ("top", "mid", "low")}, preds, {}, {}, shortlist=["top", "mid", "low"])
    say = lambda u, rnd, action, rid: Message(agent=u, round=rnd, action=action, target_restaurant_id=rid, reason="x")
    st.history = [say("a", 1, "propose", "mid"), say("b", 1, "propose", "low"), say("c", 1, "propose", "elsewhere")]
    assert st.leader(2) == "mid"  # 그룹 1위(top)라도 아무도 제안하지 않았으면 제안받은 곳이 먼저
    st.history += [say(u, 2, "object", "mid") for u in users]
    assert st.leader(3) == "low"  # 과반이 반대한 곳은 건너뛴다
    assert st.votes("mid", 3) == (0, 3)


def test_15_majority_support_beats_lone_counter():
    users = {u: {"name": u, "private": {}} for u in ("a", "b", "c")}
    preds = {(u, r): 3.0 for u in users for r in ("x", "y", "z")}
    st = State(users, {r: {"name": r} for r in ("x", "y", "z")}, preds, {}, {}, shortlist=["x", "y"])
    say = lambda u, rnd, action, rid: Message(agent=u, round=rnd, action=action, target_restaurant_id=rid, reason="x")
    st.history = [say("a", 2, "support", "x"), say("b", 2, "support", "x"), say("c", 2, "counter_propose", "z")]
    assert st.leader(3) == "x"  # 두 명이 찬성한 곳이 한 명의 절충안보다 앞선다


def test_16_no_objection_to_own_favorite():
    users = {"a": {"name": "a", "private": {}, "negotiation_style": "stubborn"}}
    preds = {("a", "x"): 4.5, ("a", "y"): 3.0}
    st = State(users, {"x": {"name": "X"}, "y": {"name": "Y"}}, preds, {}, {}, shortlist=["x", "y"])
    st.history = [Message(agent="a", round=1, action="propose", target_restaurant_id="x", reason="좋아요")]
    say = lambda action, rid: Message(agent="a", round=2, action=action, target_restaurant_id=rid, reason="이유가 있어요")
    with pytest.raises(ValueError, match="가장 높은"):
        agents.make_check("a", 2, st)(say("object", "x"))
    with pytest.raises(ValueError, match="낮은 곳"):
        agents.make_check("a", 2, st)(say("counter_propose", "y"))


def test_17_shortlist_keeps_round1_proposals():
    from server.negotiation.engine import shortlist_after_proposals
    users = {u: {"name": u} for u in ("a", "b", "c")}
    preds = {(u, r): s for u in users for r, s in (("g1", 5.0), ("g2", 4.9), ("p1", 3.0), ("p2", 2.0), ("p3", 1.0))}
    st = State(users, {r: {} for r in ("g1", "g2", "p1", "p2", "p3")}, preds, {}, {})
    said = [Message(agent=u, round=1, action="propose", target_restaurant_id=r, reason="x")
            for u, r in (("a", "p1"), ("b", "p2"), ("c", "p2"))]
    assert shortlist_after_proposals(st, said) == ["p2", "p1", "g1"]  # 제안 많은 순 + 그룹 1위


def test_18_no_made_up_past_without_points():
    users = {"a": {"name": "a", "private": {}, "negotiation_style": "peacemaker"}}
    st = State(users, {"x": {"name": "X"}}, {("a", "x"): 3.0}, {}, {}, shortlist=["x"])
    say = lambda reason: Message(agent="a", round=1, action="propose", target_restaurant_id="x", reason=reason)
    with pytest.raises(ValueError, match="양보 기록이 없다"):
        agents.make_check("a", 1, st)(say("지난번에 제 의견을 먼저 냈으니 이번엔 따를게요"))
    st.points = {"a": 1.0}
    agents.make_check("a", 1, st)(say("지난번에 양보했으니 이번엔 여기 가요"))  # 기록이 있으면 말해도 된다


def test_19_result_has_two_backups(conn):
    res = engine.run_negotiation(conn, ALL)
    ids = [r["id"] for r in res["backups"]]
    assert len(ids) == 2 and res["restaurant"]["id"] not in ids
    ctx = conn.execute("SELECT context FROM negotiations WHERE id = ?", (res["id"],)).fetchone()[0]
    assert '"backups"' in ctx


def test_20_stock_phrases_are_rejected():
    users = {"a": {"name": "a", "private": {}, "negotiation_style": "peacemaker"}}
    st = State(users, {"x": {"name": "X"}}, {("a", "x"): 3.0}, {}, {}, shortlist=["x"])
    say = lambda reason: Message(agent="a", round=1, action="propose", target_restaurant_id="x", reason=reason)
    with pytest.raises(ValueError, match="상투적인"):
        agents.make_check("a", 1, st)(say("X는 매운맛 태그가 있어서 좋아요"))
    agents.make_check("a", 1, st)(say("X 짬뽕 국물 얼큰하잖아요, 오늘 같은 날 딱이죠"))


def test_21_always_polite():
    users = {"a": {"name": "a", "private": {}, "negotiation_style": "stubborn"}}
    st = State(users, {"x": {"name": "X"}}, {("a", "x"): 3.0}, {}, {}, shortlist=["x"])
    say = lambda reason: Message(agent="a", round=1, action="propose", target_restaurant_id="x", reason=reason)
    with pytest.raises(ValueError, match="존댓말"):
        agents.make_check("a", 1, st)(say("민호님 의견에 동의한다. X는 국물이 진하다."))
    agents.make_check("a", 1, st)(say("민호님 말씀에 동의해요. X는 국물이 진해서 해장에 좋습니다!"))


def test_22_honorifics_and_menu_fit():
    users = {"a": {"name": "민호", "private": {}, "negotiation_style": "peacemaker", "preferences": {}},
             "b": {"name": "수아", "private": {}, "negotiation_style": "negotiator", "preferences": {}}}
    rest = {"x": {"name": "X", "category": "한식", "tags": ["밥", "고기"],
                  "dishes": [{"name": "비빔밥", "tags": ["밥"]}, {"name": "제육볶음", "tags": ["고기", "매운맛"]}]}}
    st = State(users, rest, {(u, "x"): 3.0 for u in users}, {}, {},
               answers={"a": {"kinds": ["밥"]}, "b": {"kinds": ["고기"]}}, shortlist=["x"])
    say = lambda reason: Message(agent="a", round=1, action="propose", target_restaurant_id="x", reason=reason)
    for bad in ("이미 민호님도 동의하신 만큼 가요.", "오늘은 제가 가볍게 드시고 싶어요.", "민호처럼: X 좋아요."):
        with pytest.raises(ValueError):
            agents.make_check("a", 1, st)(say(bad))
    agents.make_check("a", 1, st)(say("수아님이 고기를 드시고 싶어 하시니 저도 좋아요."))
    assert agents.menu_fit_lines(st, ["x"]) == "- X: 비빔밥 → 민호님 / 제육볶음 → 수아님"
