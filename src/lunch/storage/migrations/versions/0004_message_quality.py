"""발언 품질 기록: LLM 시도 횟수와 규칙 발언 대체 이유. 운영 협상의 LLM 품질을 날마다 본다 (monitor.llm_quality).

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS attempts INTEGER")
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS fallback TEXT CHECK (fallback IN ('format', 'api'))")


def downgrade() -> None:
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS fallback")
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS attempts")
