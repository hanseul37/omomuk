import psycopg
import pytest

from server.storage.db import TABLES, connect, init_db, seed


@pytest.fixture
def conn():
    conn = connect()
    init_db(conn)  # 스키마가 있으면 그냥 지나간다
    yield conn
    conn.close()


def count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_tables_created(conn):
    names = {r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert set(TABLES) <= names


def test_seed_is_idempotent(conn):
    seed(conn)
    seed(conn)
    assert (count(conn, "users"), count(conn, "profiles"), count(conn, "restaurants")) == (3, 3, 16)


def test_foreign_key_enforced(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("INSERT INTO profiles (user_id) VALUES ('nobody')")


def test_check_constraint_enforced(conn):
    seed(conn)
    nid = conn.execute("INSERT INTO negotiations (participants, source) VALUES ('[]', 'real') RETURNING id").fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source) VALUES (?, 'u_minho', 6, 'real')",
                     (nid,))


def test_simulation_db_takes_restaurants_from_app_db_without_file(conn, tmp_path):
    """식당 파일이 없는 곳(Docker 이미지·새로 받은 저장소)에서도 시뮬레이션 DB가 앱 DB의 기본 팀 식당으로 채워진다."""
    from conftest import sim_name
    from server.storage.db import drop_database, recreate_database, team_restaurants
    seed(conn)  # 앱 DB: tests/data 식당
    db = sim_name()
    try:
        sim = connect(recreate_database(db))
        seed(sim, data_dir_=tmp_path)  # 빈 폴더: restaurants.json 없음
        want = {(r["id"], r["walk_min"]) for r in team_restaurants(conn, "t_default")}
        assert want and {(r["id"], r["walk_min"]) for r in team_restaurants(sim, "t_default")} == want
        sim.close()
    finally:
        drop_database(db)
    seed(conn, data_dir_=tmp_path)  # 앱 DB 자신은 자기에게서 복사하지 않는다 (이미 있으면 그대로)


def test_operational_databases_are_never_recreated():
    """데모 모드에서 `lunch simulate --db lunch`처럼 잘못 줘도 운영·서비스 DB는 지우지 않는다."""
    import pytest
    from server.storage.db import recreate_database
    for name in ("lunch", "mlflow", "prefect"):
        with pytest.raises(ValueError):
            recreate_database(name)


def test_feedback_saved_twice_keeps_one_row(conn):
    """저장 버튼을 두 번 눌러도 별점은 협상·사람마다 한 행 (학습에서 두 번 세지 않게)."""
    from server.storage.db import save_feedback
    seed(conn)
    nid = conn.execute("INSERT INTO negotiations (participants, status, source) VALUES ('[]', 'agreed', 'real') "
                       "RETURNING id").fetchone()[0]
    save_feedback(conn, nid, "u_minho", 3)
    save_feedback(conn, nid, "u_minho", 5)
    assert conn.execute("SELECT satisfaction FROM feedback WHERE negotiation_id = ?", (nid,)).fetchall() == [(5,)]
