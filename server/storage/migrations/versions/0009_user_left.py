"""팀 나가기·내보내기: 사람을 지우지 않고 나간 시각만 남긴다 (지난 협상·별점은 학습 데이터로 남음).
나간 사람은 팀원 목록·11시 협상에서 빠지고, 카카오 연결이 풀려 다른 팀에 새로 들어갈 수 있다.

Revision ID: 0009
Revises: 0008
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN left_at TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN left_at")
