"""별점은 협상·사람마다 하나 (저장 버튼을 빠르게 두 번 누르면 두 행이 생겨 학습에서 두 번 세던 것),
협상 번호로 자주 찾는 표에 인덱스 (Postgres는 외래 키에 인덱스를 자동으로 만들지 않는다).

Revision ID: 0010
Revises: 0009
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

INDEXED = ("messages", "predictions", "concessions")


def upgrade() -> None:
    op.execute("DELETE FROM feedback f USING feedback g WHERE f.negotiation_id = g.negotiation_id "
               "AND f.user_id = g.user_id AND f.id < g.id")  # 이미 겹친 행은 마지막 것만 남긴다
    op.execute("ALTER TABLE feedback ADD CONSTRAINT feedback_once UNIQUE (negotiation_id, user_id)")
    for t in INDEXED:
        op.execute(f"CREATE INDEX {t}_negotiation_idx ON {t} (negotiation_id)")


def downgrade() -> None:
    for t in INDEXED:
        op.execute(f"DROP INDEX {t}_negotiation_idx")
    op.execute("ALTER TABLE feedback DROP CONSTRAINT feedback_once")
