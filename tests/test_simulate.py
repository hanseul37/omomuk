import json
from datetime import date, timedelta

from server.simulate import simulate
from conftest import sim_name
from server.storage.db import connect


def labels(path):
    conn = connect(path)
    rows = conn.execute("SELECT negotiation_id, user_id, satisfaction, source, created_at FROM feedback "
                        "ORDER BY id").fetchall()
    conn.close()
    return [tuple(r) for r in rows]


def test_simulate_makes_dated_sim_labels(tmp_path):
    db = sim_name()
    s = simulate(db, days=20, team_size=4, seed_=1, truth_path=tmp_path / "sim.truth.json")
    assert s["labels"] >= 20 * 3 - 4 * s["skipped"]
    rows = labels(db)
    assert all(1 <= r[2] <= 5 and r[3] == "sim" for r in rows)
    assert max(r[4] for r in rows) < date.today().isoformat()  # 과거 평일 날짜로 기록된다
    assert json.loads((tmp_path / "sim.truth.json").read_text(encoding="utf-8"))["seed"] == 1

    conn = connect(db)
    assert conn.execute("SELECT COUNT(*) FROM negotiations WHERE source != 'sim'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM daily_inputs").fetchone()[0] > 0
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE created_at >= ?", (date.today().isoformat(),)).fetchone()[0] == 0


def test_same_seed_same_data():
    a, b = sim_name(), sim_name()
    simulate(a, days=10, team_size=4, seed_=7)
    simulate(b, days=10, team_size=4, seed_=7)
    assert labels(a) == labels(b)


def test_recent_points_uses_negotiation_date(tmp_path):
    from server.negotiation.engine import recent_points
    db = sim_name()
    simulate(db, days=30, team_size=4, seed_=3)
    conn = connect(db)
    last = conn.execute("SELECT MAX(created_at) FROM concessions").fetchone()[0][:10]
    users = [r[0] for r in conn.execute("SELECT id FROM users")]
    later = (date.fromisoformat(last) + timedelta(days=20)).isoformat()
    assert recent_points(conn, users, last)            # 그날 기준이면 최근 14일 포인트가 보인다
    assert recent_points(conn, users, later) == {}     # 20일 뒤 기준이면 다 지났다


def test_demo_uses_existing_team_and_records_as_real(database):
    from conftest import sim_name
    from server.simulate import simulate
    from server.storage.db import connect, drop_database, seed
    conn = connect()
    seed(conn)  # 샘플 팀원 3명과 프로필
    conn.close()
    db = sim_name()
    try:
        s = simulate(db, days=15, team_from_db=database, source="real")
        demo = connect(db)
        ids = {r[0] for r in demo.execute("SELECT DISTINCT user_id FROM feedback")}
        sources = {r[0] for r in demo.execute("SELECT DISTINCT source FROM feedback")}
        demo.close()
        assert ids <= {"u_jihoon", "u_sua", "u_minho"} and sources == {"real"} and s["labels"] > 0
    finally:
        drop_database(db)
