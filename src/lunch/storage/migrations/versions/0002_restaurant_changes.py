"""식당 변경 기록: 주기 동기화(카카오)에서 생기고·문 닫고·다시 열고·바뀐 가게를 남긴다.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE IF NOT EXISTS restaurant_changes (
    id            SERIAL PRIMARY KEY,
    synced_at     TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    change        TEXT NOT NULL CHECK (change IN ('added', 'closed', 'reopened', 'updated')),
    before        TEXT,
    after         TEXT
)
    """)
    op.execute("CREATE INDEX IF NOT EXISTS restaurant_changes_restaurant ON restaurant_changes (restaurant_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS restaurant_changes")
