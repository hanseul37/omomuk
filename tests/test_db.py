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
