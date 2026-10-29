import pytest

from lunch.negotiation.engine import run_negotiation
from lunch.storage.db import connect, init_db, pending_feedback, save_feedback, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect(tmp_path / "test.db")
    init_db(conn)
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
    from lunch.negotiation.agents import candidate_lines
    from lunch.negotiation.protocol import State
    from lunch.predictor.rule_based import RuleBasedPredictor
    from lunch.storage.db import past_ratings
    nid = conn.execute("INSERT INTO negotiations (participants, status, result_restaurant_id, source, created_at) "
                       "VALUES ('[\"u_jihoon\", \"u_sua\"]', 'agreed', 'r_003', 'real', '2026-10-20 11:00:00')").lastrowid
    conn.commit()
    before = RuleBasedPredictor(conn).predict(["u_jihoon", "u_sua"], ["r_003"], {"date": "2026-10-28"})
    save_feedback(conn, nid, "u_jihoon", 5)
    save_feedback(conn, nid, "u_sua", 1)
    after = RuleBasedPredictor(conn).predict(["u_jihoon", "u_sua"], ["r_003"], {"date": "2026-10-28"})
    assert after[("u_jihoon", "r_003")] > before[("u_jihoon", "r_003")]   # 좋게 평가한 사람은 오르고
    assert after[("u_sua", "r_003")] < before[("u_sua", "r_003")]         # 나쁘게 평가한 사람은 내려간다
    ratings = past_ratings(conn, "2026-10-28")
    assert past_ratings(conn, "2026-10-19") == {}                           # 그 날짜 이전 기록만
    s = State({"u_sua": {"name": "수아"}}, {"r_003": {"name": "포메인", "category": "베트남", "walk_min": 6,
                                                   "tags": ["국물"]}}, {("u_sua", "r_003"): 2.0}, {}, {}, ratings=ratings)
    assert "내 지난 평가 ★1.0 (1번 감)" in candidate_lines(s, ["r_003"], "u_sua")
