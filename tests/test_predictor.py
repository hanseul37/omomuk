import pytest

from lunch.predictor.interface import get_predictor
from lunch.storage.db import connect, init_db, seed


@pytest.fixture
def conn(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_db(conn)
    seed(conn)
    yield conn
    conn.close()


def test_scores_in_range(conn):
    users = ["u_jihoon", "u_sua", "u_minho"]
    rids = [r[0] for r in conn.execute("SELECT id FROM restaurants")]
    scores = get_predictor(conn).predict(users, rids, {})
    assert len(scores) == len(users) * len(rids)
    assert all(1.0 <= s <= 5.0 for s in scores.values())


def test_preference_match_scores_higher(conn):
    p = get_predictor(conn)
    s = p.predict(["u_jihoon", "u_sua"], ["r_001", "r_011"], {})
    assert s[("u_jihoon", "r_001")] > s[("u_jihoon", "r_011")]  # 순댓국 > 샐러드
    assert s[("u_sua", "r_011")] > s[("u_sua", "r_001")]


def test_daily_note_boosts(conn):
    p = get_predictor(conn)
    base = p.predict(["u_minho"], ["r_001"], {})[("u_minho", "r_001")]
    noted = p.predict(["u_minho"], ["r_001"], {"notes": {"u_minho": "해장 필요"}})[("u_minho", "r_001")]
    assert noted == base + 0.5


def test_recent_visit_penalty(conn):
    p = get_predictor(conn)
    base = p.predict(["u_jihoon"], ["r_001"], {"date": "2026-10-28"})[("u_jihoon", "r_001")]
    conn.execute("INSERT INTO negotiations (participants, status, result_restaurant_id, source, created_at) "
                 "VALUES ('[\"u_jihoon\"]', 'agreed', 'r_001', 'real', '2026-10-26 11:00:00')")
    assert p.predict(["u_jihoon"], ["r_001"], {"date": "2026-10-28"})[("u_jihoon", "r_001")] == base - 1.0
    assert p.predict(["u_jihoon"], ["r_001"], {"date": "2026-11-10"})[("u_jihoon", "r_001")] == base  # 5일 지나면 원래대로
    assert p.predict(["u_sua"], ["r_001"], {"date": "2026-10-28"})[("u_sua", "r_001")] == \
        get_predictor(conn).predict(["u_sua"], ["r_001"], {})[("u_sua", "r_001")]  # 같이 안 간 사람은 그대로
