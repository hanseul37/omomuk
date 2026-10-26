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
