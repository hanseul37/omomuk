"""팀마다 Teams 알림 웹훅 (팀 설정 화면에서 등록). 비어 있으면 기본 팀만 .env의 LUNCH_NOTIFY_TEAM_URL을 쓴다.

Revision ID: 0008
Revises: 0007
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE teams ADD COLUMN notify_url TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE teams DROP COLUMN notify_url")
