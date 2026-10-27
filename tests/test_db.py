import sqlite3

import pytest

from lunch.storage.db import TABLES, connect, init_db, seed


@pytest.fixture
def conn(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_db(conn)
    yield conn
    conn.close()


def count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_tables_created(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert set(TABLES) <= names


def test_seed_is_idempotent(conn):
    seed(conn)
    init_db(conn)
    seed(conn)
    assert (count(conn, "users"), count(conn, "profiles"), count(conn, "restaurants")) == (3, 3, 16)


def test_foreign_key_enforced(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO profiles (user_id, budget, max_walk_min) VALUES ('nobody', 10000, 10)")


def test_check_constraint_enforced(conn):
    seed(conn)
    conn.execute("INSERT INTO negotiations (participants, source) VALUES ('[]', 'real')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source) VALUES (1, 'u_minho', 6, 'real')")
