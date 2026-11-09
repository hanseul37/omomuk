"""그날 휴무 제보 표를 없앤다. 협상은 하루 한 번이라 그날 남은 시간에 후보에서 빼도 쓸 데가 없었다 (정기 휴무 요일만 남김).

Revision ID: 0005
Revises: 0004
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS restaurant_closures")


def downgrade() -> None:
    op.execute("""
CREATE TABLE IF NOT EXISTS restaurant_closures (
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    date          TEXT NOT NULL,
    reported_by   TEXT REFERENCES users(id),
    created_at    TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    PRIMARY KEY (restaurant_id, date)
)
    """)
