"""Postgres에서도 같은 코드가 도는지. TEST_DATABASE_URL이 있을 때만 (CI의 postgres 서비스, 로컬은 docker).

  docker run -d -e POSTGRES_PASSWORD=test -e POSTGRES_DB=lunch -p 55432:5432 postgres:17-alpine
  TEST_DATABASE_URL=postgresql://postgres:test@localhost:55432/lunch uv run python -m pytest tests/test_postgres.py
"""
import os

import pytest

from lunch.negotiation.engine import run_negotiation
from lunch.storage.db import (TABLES, connect, daily_inputs, init_db, load_negotiation, negotiation_on,
                              past_ratings, pending_feedback, save_daily_input, save_feedback, seed)

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL 없음")
ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect(URL)
    for t in reversed(TABLES):
        conn.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    init_db(conn)
    init_db(conn)  # 두 번 불러도 된다
    seed(conn)
    yield conn
    conn.close()


def test_negotiation_round_trip(conn):
    day = "2026-10-30"
    save_daily_input(conn, day, "u_sua", {"kinds": ["면"]})
    assert daily_inputs(conn, day)["u_sua"] == {"kinds": ["면"]}
    res = run_negotiation(conn, ALL, answers=daily_inputs(conn, day), context={"date": day})
    assert res["status"] in ("agreed", "decided") and isinstance(res["id"], int)
    data = load_negotiation(conn, res["id"])
    assert data["messages"] and data["predictions"] and data["negotiation"]["created_at"][:4] == "20" + day[2:4]
    assert negotiation_on(conn, day)["id"] == res["id"]
    feats = conn.execute("SELECT features, role FROM predictions WHERE negotiation_id = ?", (res["id"],)).fetchall()
    assert feats and all(r["features"] and r["role"] == "serve" for r in feats)

    assert {p["id"] for p in pending_feedback(conn)} == {res["id"]}
    save_feedback(conn, res["id"], "u_sua", 4)
    rating = past_ratings(conn, "2099-01-01")[("u_sua", res["restaurant"]["id"])]
    assert rating == (4.0, 1) and isinstance(rating[0], float)  # AVG가 Decimal이 아니라 float


def test_failed_write_rolls_back(conn):
    before = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    with pytest.raises(Exception):
        with conn:
            conn.execute("INSERT INTO users (id, name, negotiation_style) VALUES ('u_x', 'x', 'negotiator')")
            conn.execute("INSERT INTO users (id, name, negotiation_style) VALUES ('u_y', 'y', 'nope')")  # CHECK 위반
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == before


def test_other_queries_run(conn):
    from lunch.ml.train import build_dataset
    from lunch.monitor import feature_skew, window_frame
    from lunch.storage.db import (add_menu_item, list_negotiations, load_profile, menus_by_restaurant, past_inputs,
                                  rating_details, save_profile)
    save_profile(conn, "u_new", "새사람", "negotiator", {"allergies": [], "never": []}, {"character": "실속파"}, {})
    save_profile(conn, "u_new", "새사람2", "peacemaker", {"allergies": [], "never": []}, {}, {})  # ON CONFLICT 갱신
    assert load_profile(conn, "u_new")["name"] == "새사람2"
    res = run_negotiation(conn, ALL, context={"date": "2026-10-29"})
    rid = res["restaurant"]["id"]
    menu_id = add_menu_item(conn, rid, "제육볶음", 9000, "u_sua")
    save_feedback(conn, res["id"], "u_sua", 5, menu_item_id=menu_id)
    assert menus_by_restaurant(conn)[rid][0]["name"] == "제육볶음"
    assert rating_details(conn, "2099-01-01")[("u_sua", rid)]["menus"] == ["제육볶음"]
    assert list_negotiations(conn)[0]["id"] == res["id"] and past_inputs(conn, "u_sua", "2099-01-01") == []
    assert len(window_frame(conn, "real")) == 1 and feature_skew(conn, "real")["checked"] == len(ALL)
    X, y, _, share = build_dataset(conn, "real")
    assert y == [5] and share == 1.0
