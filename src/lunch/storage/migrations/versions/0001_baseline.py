"""기준선: 2026-10-30 시점 스키마 (Postgres). compose로 이미 만든 DB도 IF NOT EXISTS라 데이터를 건드리지 않는다.

이 파일은 고정이다. 스키마를 바꿀 때는 schema.sql(SQLite·테스트용)과 함께 새 마이그레이션을 추가한다
(uv run lunch db revision -m "설명"). tests/test_postgres.py가 둘이 같은지 확인한다.

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

STATEMENTS = [
    """
CREATE TABLE IF NOT EXISTS users (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    negotiation_style TEXT NOT NULL CHECK (negotiation_style IN ('peacemaker', 'negotiator', 'stubborn')),
    created_at        TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
)
    """,
    """
CREATE TABLE IF NOT EXISTS profiles (
    user_id          TEXT PRIMARY KEY REFERENCES users(id),
    hard_constraints TEXT NOT NULL DEFAULT '{}',
    preferences      TEXT NOT NULL DEFAULT '{}',
    private          TEXT NOT NULL DEFAULT '{}',
    updated_at       TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
)
    """,
    """
CREATE TABLE IF NOT EXISTS restaurants (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    category  TEXT NOT NULL,
    walk_min  INTEGER NOT NULL,
    tags      TEXT NOT NULL DEFAULT '[]',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    address   TEXT,
    place_url TEXT,
    dishes    TEXT NOT NULL DEFAULT '[]'
)
    """,
    """
CREATE TABLE IF NOT EXISTS negotiations (
    id                   SERIAL PRIMARY KEY,
    created_at           TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    participants         TEXT NOT NULL,
    context              TEXT NOT NULL DEFAULT '{}',
    prompt_version       TEXT,
    predictor_version    TEXT,
    llm_models           TEXT,
    status               TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'agreed', 'decided', 'failed')),
    result_restaurant_id TEXT REFERENCES restaurants(id),
    rounds               INTEGER NOT NULL DEFAULT 0,
    total_tokens         INTEGER NOT NULL DEFAULT 0,
    cost_usd             REAL NOT NULL DEFAULT 0,
    source               TEXT NOT NULL CHECK (source IN ('real', 'sim'))
)
    """,
    """
CREATE TABLE IF NOT EXISTS daily_notes (
    negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
    user_id        TEXT NOT NULL REFERENCES users(id),
    note           TEXT NOT NULL,
    PRIMARY KEY (negotiation_id, user_id)
)
    """,
    """
CREATE TABLE IF NOT EXISTS messages (
    id                   SERIAL PRIMARY KEY,
    negotiation_id       INTEGER NOT NULL REFERENCES negotiations(id),
    round                INTEGER NOT NULL,
    agent                TEXT NOT NULL,
    action               TEXT NOT NULL CHECK (action IN ('propose', 'support', 'object', 'counter_propose', 'concede', 'veto', 'decide')),
    target_restaurant_id TEXT REFERENCES restaurants(id),
    score                REAL,
    reason               TEXT,
    concession           TEXT,
    raw                  TEXT,
    tokens_in            INTEGER,
    tokens_out           INTEGER,
    latency_ms           INTEGER,
    created_at           TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
)
    """,
    """
CREATE TABLE IF NOT EXISTS predictions (
    id              SERIAL PRIMARY KEY,
    negotiation_id  INTEGER REFERENCES negotiations(id),
    user_id         TEXT NOT NULL REFERENCES users(id),
    restaurant_id   TEXT NOT NULL REFERENCES restaurants(id),
    predicted_score REAL NOT NULL,
    model_version   TEXT NOT NULL,
    features        TEXT,
    feature_version TEXT,
    role            TEXT NOT NULL DEFAULT 'serve' CHECK (role IN ('serve', 'shadow')),
    created_at      TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
)
    """,
    """
CREATE TABLE IF NOT EXISTS menu_items (
    id            SERIAL PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    name          TEXT NOT NULL,
    price         INTEGER CHECK (price IS NULL OR price >= 0),
    tags          TEXT NOT NULL DEFAULT '[]',
    created_by    TEXT REFERENCES users(id),
    created_at    TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    UNIQUE (restaurant_id, name)
)
    """,
    """
CREATE TABLE IF NOT EXISTS feedback (
    id             SERIAL PRIMARY KEY,
    negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
    user_id        TEXT NOT NULL REFERENCES users(id),
    satisfaction   INTEGER NOT NULL CHECK (satisfaction BETWEEN 1 AND 5),
    menu_item_id   INTEGER REFERENCES menu_items(id),
    source         TEXT NOT NULL CHECK (source IN ('real', 'sim')),
    created_at     TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
)
    """,
    """
CREATE TABLE IF NOT EXISTS daily_inputs (
    date       TEXT NOT NULL,
    user_id    TEXT NOT NULL REFERENCES users(id),
    answers    TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    PRIMARY KEY (date, user_id)
)
    """,
    """
CREATE TABLE IF NOT EXISTS concessions (
    user_id        TEXT NOT NULL REFERENCES users(id),
    negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
    points         REAL NOT NULL,
    created_at     TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
)
    """,
]
TABLES = ['users', 'profiles', 'restaurants', 'negotiations', 'daily_notes', 'messages', 'predictions', 'menu_items', 'feedback', 'daily_inputs', 'concessions']


def upgrade() -> None:
    for sql in STATEMENTS:
        op.execute(sql)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
