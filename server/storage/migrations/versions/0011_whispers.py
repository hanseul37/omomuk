"""협상 중 귓속말: 참여자가 진행 중인 협상에서 자기 에이전트에게 보내는 짧은 지시.
다음 자기 차례에 한 번 반영하고 반영한 라운드를 남긴다 (개입한 협상과 안 한 협상을 비교할 수 있게).

Revision ID: 0011
Revises: 0010
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE whispers (
            id             SERIAL PRIMARY KEY,
            negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
            user_id        TEXT NOT NULL REFERENCES users(id),
            kind           TEXT NOT NULL CHECK (kind IN ('concede', 'hold', 'text')),
            text           TEXT,
            used_round     INTEGER,
            created_at     TEXT NOT NULL DEFAULT to_char((now() AT TIME ZONE 'UTC'), 'YYYY-MM-DD HH24:MI:SS')
        )""")
    op.execute("CREATE INDEX whispers_negotiation_idx ON whispers (negotiation_id)")


def downgrade() -> None:
    op.execute("DROP TABLE whispers")
