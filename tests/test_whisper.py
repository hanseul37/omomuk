"""협상 중 귓속말: 버튼은 코드가 다음 차례 행동을 정하고, 글은 LLM에게만 간다. 협상은 기다리지 않는다."""
import pytest

from server.negotiation import agents, engine
from server.negotiation.persuasion import Stance
from server.negotiation.protocol import Message, State
from server.storage.db import add_whisper, connect, seed
from tests.test_api import client as api_client, db  # noqa: F401 (db는 fixture)

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    yield conn
    conn.close()


def two_way_state(conn):
    """수아·지훈은 r_001, 민호는 r_003을 더 좋아한다. 2라운드 선두는 r_001."""
    users = engine.load_users(conn, ALL)
    preds = {(u, r): (4.5 if (r == "r_003") == (u == "u_minho") else 2.5) for u in users for r in ("r_001", "r_003")}
    s = State(users, {"r_001": {"name": "A", "tags": [], "category": "한식"}, "r_003": {"name": "B", "tags": [], "category": "한식"}},
              preds, {}, {}, shortlist=["r_001", "r_003"])
    s.history = [Message(agent=u, round=1, action="propose", target_restaurant_id="r_001" if u != "u_minho" else "r_003",
                         reason="좋아요") for u in ALL]
    s.history += [Message(agent=u, round=2, action="support", target_restaurant_id="r_001", reason="좋아요")
                  for u in ("u_jihoon", "u_sua")]
    s.history.append(Message(agent="u_minho", round=2, action="object", target_restaurant_id="r_001", reason="별로예요"))
    return s


def test_hold_keeps_pushing_and_lifts_the_one_objection_limit(conn):
    s = two_way_state(conn)
    assert s.leader(3) == "r_001"
    with pytest.raises(ValueError, match="이미 반대"):  # 평소엔 반대 한 번만
        agents.make_check("u_minho", 3, s)(Message(agent="u_minho", round=3, action="object",
                                                    target_restaurant_id="r_001", reason="그래도 저는 다른 데가 좋아요"))
    held = Stance(hold=True)
    agents.make_check("u_minho", 3, s, held)(Message(agent="u_minho", round=3, action="object",
                                                     target_restaurant_id="r_001", reason="그래도 저는 다른 데가 좋아요"))
    with pytest.raises(ValueError, match="버티라고"):  # 버티라고 했는데 양보하면 다시 쓰게 한다
        agents.make_check("u_minho", 3, s, held)(Message(agent="u_minho", round=3, action="concede",
                                                         target_restaurant_id="r_001", reason="이번엔 맞출게요"))
    rule = agents.rule_message("u_minho", 3, s, held)
    assert (rule.action, rule.target_restaurant_id) == ("counter_propose", "r_003")


def test_buttons_change_the_next_turn_and_text_is_used_in_round_one(conn):
    """1라운드는 제안만 하므로 버튼은 2라운드에, 글은 바로 다음 차례에 반영된다."""
    scores = {("u_jihoon", "r_001"): 5.0, ("u_sua", "r_002"): 5.0, ("u_minho", "r_003"): 5.0}

    class Fake:
        version = "fake"

        def predict(self, user_ids, restaurant_ids, context):
            return {(u, r): scores.get((u, r), 2.0) for u in user_ids for r in restaurant_ids}

    def whisper(nid):
        add_whisper(conn, nid, "u_jihoon", "concede")
        add_whisper(conn, nid, "u_sua", "text", "민호님한테 국물 있다고 말해 줘")

    res = engine.run_negotiation(conn, ALL, predictor=Fake(), on_start=whisper)
    used = dict(conn.execute("SELECT user_id, used_round FROM whispers WHERE negotiation_id = ?", (res["id"],)).fetchall())
    assert used == {"u_jihoon": 2, "u_sua": 1}
    jihoon2 = conn.execute("SELECT action FROM messages WHERE negotiation_id = ? AND agent = 'u_jihoon' AND round = 2",
                           (res["id"],)).fetchone()
    assert jihoon2 and jihoon2[0] in ("concede", "support")  # 양보: 선두를 받아들인다


def test_whisper_api(db):
    conn = connect()
    nid = conn.execute("INSERT INTO negotiations (participants, status, source) VALUES (?, 'running', 'real') RETURNING id",
                       ('["u_sua", "u_minho"]',)).fetchone()[0]
    conn.commit()
    conn.execute("UPDATE negotiations SET context = '{\"date\": \"2026-11-09\"}' WHERE id = ?", (nid,))
    conn.commit()
    sua, jihoon = api_client("u_sua"), api_client("u_jihoon")
    assert sua.get("/days/2026-11-09").json()["running_id"] == nid  # 도는 중이면 화면이 바로 실시간으로
    assert sua.post(f"/negotiations/{nid}/whisper", json={"kind": "text", "text": "국물 얘기 해 줘"}).json()["saved"]
    assert sua.post(f"/negotiations/{nid}/whisper", json={"kind": "text", "text": " "}).status_code == 422
    assert sua.post(f"/negotiations/{nid}/whisper", json={"kind": "veto"}).status_code == 422
    assert jihoon.post(f"/negotiations/{nid}/whisper", json={"kind": "hold"}).status_code == 403  # 참여자가 아님
    mine = sua.get(f"/negotiations/{nid}/detail").json()["whispers"]
    others = api_client("u_minho").get(f"/negotiations/{nid}/detail").json()["whispers"]
    assert mine[0]["text"] == "국물 얘기 해 줘" and others[0]["text"] is None  # 내용은 보낸 사람만
    conn.execute("UPDATE negotiations SET status = 'agreed' WHERE id = ?", (nid,))
    conn.commit()
    assert sua.post(f"/negotiations/{nid}/whisper", json={"kind": "hold"}).status_code == 409
