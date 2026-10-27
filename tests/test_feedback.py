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
