import pytest

from server.negotiation.engine import run_negotiation
from server.storage.db import connect, init_db, pending_feedback, save_feedback, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    yield conn
    conn.close()


def test_save_feedback_overwrites(conn):
    nid = run_negotiation(conn, ALL)["id"]
    save_feedback(conn, nid, "u_sua", 2)
    save_feedback(conn, nid, "u_sua", 4)
    rows = conn.execute("SELECT satisfaction, source FROM feedback WHERE negotiation_id = ?", (nid,)).fetchall()
    assert [tuple(r) for r in rows] == [(4, "real")]


def test_pending_feedback_lists_only_missing_users(conn):
    nid = run_negotiation(conn, ALL)["id"]
    save_feedback(conn, nid, "u_jihoon", 5)
    pending = pending_feedback(conn)
    assert pending[0]["id"] == nid and pending[0]["users"] == ["u_sua", "u_minho"]
    for u in ["u_sua", "u_minho"]:
        save_feedback(conn, nid, u, 3)
    assert pending_feedback(conn) == []


def test_personal_ratings_change_scores_and_reach_agents(conn):
    from server.negotiation.agents import candidate_lines
    from server.negotiation.protocol import State
    from server.predictor.rule_based import RuleBasedPredictor
    from server.storage.db import past_ratings
    nid = conn.execute("INSERT INTO negotiations (participants, status, result_restaurant_id, source, created_at) "
                       "VALUES ('[\"u_jihoon\", \"u_sua\"]', 'agreed', 'r_003', 'real', '2026-10-20 11:00:00') RETURNING id").fetchone()[0]
    conn.commit()
    before = RuleBasedPredictor(conn).predict(["u_jihoon", "u_sua"], ["r_003"], {"date": "2026-10-28"})
    save_feedback(conn, nid, "u_jihoon", 5)
    save_feedback(conn, nid, "u_sua", 1)
    after = RuleBasedPredictor(conn).predict(["u_jihoon", "u_sua"], ["r_003"], {"date": "2026-10-28"})
    assert after[("u_jihoon", "r_003")] > before[("u_jihoon", "r_003")]   # 좋게 평가한 사람은 오르고
    assert after[("u_sua", "r_003")] < before[("u_sua", "r_003")]         # 나쁘게 평가한 사람은 내려간다
    assert after[("u_sua", "r_003")] < 2.5                                 # 별 1개 준 곳은 오늘 취향과 상관없이 낮다
    assert past_ratings(conn, "2026-10-19") == {}                           # 그 날짜 이전 기록만


def test_ratings_are_private_in_speech():
    import pytest
    from server.negotiation import agents
    from server.negotiation.protocol import Message, State
    users = {"a": {"name": "수아", "private": {}, "negotiation_style": "negotiator"}}
    st = State(users, {"x": {"name": "X"}}, {("a", "x"): 3.0}, {}, {}, shortlist=["x"])
    say = lambda reason: Message(agent="a", round=1, action="propose", target_restaurant_id="x", reason=reason)
    for bad in ("X는 지난번에 별 한 개만 드린 곳이라 싫어요.", "제 별점이 낮은 곳이에요.", "거기 평가를 안 좋게 했어요.",
                "X는 가 봤는데 별로였어요."):
        with pytest.raises(ValueError):
            agents.make_check("a", 1, st)(say(bad))
    agents.make_check("a", 1, st)(say("오늘은 X보다는 다른 곳이 어떨까요? 국물이 있는 곳이 좋겠어요."))



def test_agent_sees_own_rating_and_menu(conn):
    from server.negotiation.agents import candidate_lines
    from server.negotiation.protocol import State
    from server.storage.db import add_menu_item, rating_details
    nid = conn.execute("INSERT INTO negotiations (participants, status, result_restaurant_id, source, created_at) "
                       "VALUES ('[\"u_sua\"]', 'agreed', 'r_003', 'real', '2026-10-20 11:00:00') RETURNING id").fetchone()[0]
    conn.commit()
    save_feedback(conn, nid, "u_sua", 2, menu_item_id=add_menu_item(conn, "r_003", "쌀국수"))
    s = State({"u_sua": {"name": "수아"}}, {"r_003": {"name": "포메인", "category": "베트남", "walk_min": 6,
                                                   "tags": ["국물"]}}, {("u_sua", "r_003"): 2.0}, {}, {},
              ratings=rating_details(conn, "2026-10-28"))
    assert "내 지난 평가(비공개) ★2.0 (1번, 먹은 메뉴: 쌀국수)" in candidate_lines(s, ["r_003"], "u_sua")
    assert "지난 평가" not in candidate_lines(s, ["r_003"], None)  # 남에게 보이는 목록에는 없다
