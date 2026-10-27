"""docs/scenarios.md의 시나리오 회귀 테스트 (mock LLM)."""
import pytest

from lunch.negotiation import agents, engine
from lunch.negotiation.protocol import Message, State
from lunch.storage.db import connect, init_db, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect(tmp_path / "test.db")
    init_db(conn)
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
    assert neg["prompt_version"] and neg["predictor_version"] == "rule-v2"
    assert len(messages(conn, res["id"])) >= 3
    assert conn.execute("SELECT COUNT(*) FROM predictions WHERE negotiation_id = ? AND model_version = 'rule-v2'",
                        (res["id"],)).fetchone()[0] == 3 * 6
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


def test_3_and_8_deadlock_ends_with_mediator_decision(conn, monkeypatch):
    def always_object(uid, rnd, s):
        target = s.ranked(uid)[0] if rnd == 1 else s.leader()
        action = "propose" if rnd == 1 else "object"
        return Message(agent=uid, round=rnd, action=action, target_restaurant_id=target, reason="싫어요.")
    monkeypatch.setattr(agents, "rule_message", always_object)
    res = engine.run_negotiation(conn, ALL)
    assert res["status"] == "decided"
    assert res["rounds"] <= engine.MAX_ROUNDS + 1
    last = messages(conn, res["id"])[-1]
    assert last["agent"] == "mediator" and last["action"] == "decide" and "점수" in last["reason"]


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
    assert base["restaurant"]["id"] != "r_003"
    assert base["concessions"].get("u_sua") == 1.0
    conn.execute("INSERT INTO concessions (user_id, negotiation_id, points) VALUES ('u_sua', ?, 2)", (base["id"],))
    conn.commit()
    res = engine.run_negotiation(conn, ALL)
    assert res["restaurant"]["id"] == "r_003"  # 수아 1순위 포메인


def test_7_budget(conn):
    res = engine.run_negotiation(conn, ALL)
    budget = min(r[0] for r in conn.execute("SELECT budget FROM profiles"))
    assert res["restaurant"]["price"] <= budget


def test_failure_marks_negotiation_failed(conn, monkeypatch):
    monkeypatch.setattr(engine, "agent_message", lambda *a: (_ for _ in ()).throw(RuntimeError("LLM 다운")))
    with pytest.raises(RuntimeError):
        engine.run_negotiation(conn, ALL)
    assert conn.execute("SELECT status FROM negotiations").fetchone()[0] == "failed"
