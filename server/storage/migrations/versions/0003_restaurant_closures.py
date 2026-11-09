"""휴무: 식당의 정기 휴무 요일과, 팀원이 제보한 그날 휴무. 카카오 API가 영업시간을 주지 않아 팀원이 쌓는다.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS closed_weekdays TEXT NOT NULL DEFAULT '[]'")
    op.execute("""
CREATE TABLE IF NOT EXISTS restaurant_closures (
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    date          TEXT NOT NULL,
    reported_by   TEXT REFERENCES users(id),
    created_at    TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    PRIMARY KEY (restaurant_id, date)
)
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS restaurant_closures")
    op.execute("ALTER TABLE restaurants DROP COLUMN IF EXISTS closed_weekdays")
