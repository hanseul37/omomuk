import pytest

from lunch.cli import main
from lunch.daily import run_today
from lunch.storage.db import connect, init_db, save_daily_input, seed

DAY = "2026-10-27"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LUNCH_DB_PATH", str(tmp_path / "test.db"))
    conn = connect()
    init_db(conn)
    seed(conn)
    yield conn
    conn.close()


def test_skips_when_fewer_than_two_join(conn):
    save_daily_input(conn, DAY, "u_sua", {"skip": True})
    save_daily_input(conn, DAY, "u_minho", {"skip": True})
    res, info = run_today(conn, DAY)
    assert res is None and "1명" in info
    assert conn.execute("SELECT COUNT(*) FROM negotiations").fetchone()[0] == 0


def test_everyone_joins_without_input(conn):
    res, info = run_today(conn, DAY)  # 아무도 입력하지 않아도 프로필로 모두 참여한다
    assert res and "3명" in info


def test_runs_once_per_day(conn):
    save_daily_input(conn, DAY, "u_jihoon", {"skip": True})
    save_daily_input(conn, DAY, "u_sua", {"kinds": ["면"]})
    save_daily_input(conn, DAY, "u_minho", {"kinds": ["면"], "note": "국물 땡겨요"})
    res, _ = run_today(conn, DAY)
    assert res["restaurant"]["id"] == "r_003"  # 둘 다 면 → 포메인
    again, info = run_today(conn, DAY)
    assert again is None and "이미" in info
    forced, _ = run_today(conn, DAY, force=True)
    assert forced["id"] != res["id"]


def test_cli_run_today(conn, capsys, monkeypatch):
    monkeypatch.setattr("lunch.daily.today", lambda: DAY)
    for u in ["u_jihoon", "u_sua"]:
        save_daily_input(conn, DAY, u, {"skip": True})
    main(["run-today"])
    assert "1명" in capsys.readouterr().out
    for u in ["u_jihoon", "u_sua"]:
        save_daily_input(conn, DAY, u, {})
    main(["run-today"])
    assert "결과" in capsys.readouterr().out
