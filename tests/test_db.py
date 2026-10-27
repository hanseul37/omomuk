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
        conn.execute("INSERT INTO profiles (user_id) VALUES ('nobody')")


def test_check_constraint_enforced(conn):
    seed(conn)
    conn.execute("INSERT INTO negotiations (participants, source) VALUES ('[]', 'real')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source) VALUES (1, 'u_minho', 6, 'real')")


def test_migrates_old_profiles_columns(tmp_path):
    conn = connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, name TEXT NOT NULL, negotiation_style TEXT NOT NULL, "
                 "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    conn.execute("CREATE TABLE profiles (user_id TEXT PRIMARY KEY REFERENCES users(id), "
                 "hard_constraints TEXT NOT NULL DEFAULT '{}', preferences TEXT NOT NULL DEFAULT '{}', "
                 "private TEXT NOT NULL DEFAULT '{}', budget INTEGER NOT NULL, max_walk_min INTEGER NOT NULL, "
                 "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    conn.execute("INSERT INTO users (id, name, negotiation_style) VALUES ('u_a', 'A', 'stubborn')")
    conn.execute("INSERT INTO profiles (user_id, budget, max_walk_min) VALUES ('u_a', 10000, 10)")
    conn.commit()
    init_db(conn)
    seed(conn)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(profiles)")}
    assert "budget" not in cols and "max_walk_min" not in cols
    assert count(conn, "profiles") == 4  # 기존 1명 + 샘플 3명
