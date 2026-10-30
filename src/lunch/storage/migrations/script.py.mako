"""${message}

스키마를 바꿨다면 schema.sql(SQLite·테스트용)도 같이 고친다. tests/test_postgres.py가 둘이 같은지 확인한다.

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
"""
from alembic import op

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = None
depends_on = None


def upgrade() -> None:
    ${upgrades if upgrades else 'pass'}


def downgrade() -> None:
    ${downgrades if downgrades else 'pass'}
