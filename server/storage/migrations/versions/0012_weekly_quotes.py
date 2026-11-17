"""이번 주 명대사: 팀마다 한 주의 발언 중 LLM이 고른 하나 (금요일 점심 뒤 예약, 팀 기록 화면에 보인다).

Revision ID: 0012
Revises: 0011
"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE weekly_quotes (
            team_id        TEXT NOT NULL REFERENCES teams(id),
            week           TEXT NOT NULL,
            negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
            agent          TEXT NOT NULL REFERENCES users(id),
            reason         TEXT NOT NULL,
            why            TEXT,
            created_at     TEXT NOT NULL DEFAULT to_char((now() AT TIME ZONE 'UTC'), 'YYYY-MM-DD HH24:MI:SS'),
            PRIMARY KEY (team_id, week)
        )""")


def downgrade() -> None:
    op.execute("DROP TABLE weekly_quotes")
