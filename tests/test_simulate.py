import json
from datetime import date, timedelta

from lunch.simulate import simulate
from lunch.storage.db import connect


def labels(path):
    conn = connect(path)
    rows = conn.execute("SELECT negotiation_id, user_id, satisfaction, source, created_at FROM feedback "
                        "ORDER BY id").fetchall()
    conn.close()
    return [tuple(r) for r in rows]


def test_simulate_makes_dated_sim_labels(tmp_path):
    s = simulate(tmp_path / "sim.db", days=20, team_size=4, seed_=1)
    assert s["labels"] >= 20 * 3 - 4 * s["skipped"]
    rows = labels(tmp_path / "sim.db")
    assert all(1 <= r[2] <= 5 and r[3] == "sim" for r in rows)
    assert max(r[4] for r in rows) < date.today().isoformat()  # 과거 평일 날짜로 기록된다
    assert json.loads((tmp_path / "sim.truth.json").read_text(encoding="utf-8"))["seed"] == 1

    conn = connect(tmp_path / "sim.db")
    assert conn.execute("SELECT COUNT(*) FROM negotiations WHERE source != 'sim'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM daily_inputs").fetchone()[0] > 0
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE created_at >= ?", (date.today().isoformat(),)).fetchone()[0] == 0


def test_same_seed_same_data(tmp_path):
    simulate(tmp_path / "a.db", days=10, team_size=4, seed_=7)
    simulate(tmp_path / "b.db", days=10, team_size=4, seed_=7)
    assert labels(tmp_path / "a.db") == labels(tmp_path / "b.db")


def test_recent_points_uses_negotiation_date(tmp_path):
    from lunch.negotiation.engine import recent_points
    simulate(tmp_path / "sim.db", days=30, team_size=4, seed_=3)
    conn = connect(tmp_path / "sim.db")
    last = conn.execute("SELECT MAX(created_at) FROM concessions").fetchone()[0][:10]
    users = [r[0] for r in conn.execute("SELECT id FROM users")]
    later = (date.fromisoformat(last) + timedelta(days=20)).isoformat()
    assert recent_points(conn, users, last)            # 그날 기준이면 최근 14일 포인트가 보인다
    assert recent_points(conn, users, later) == {}     # 20일 뒤 기준이면 다 지났다
