"""여러 팀: 팀 표, 팀별 식당(도보 시간·사용 여부), 사람·협상·식당 변경 기록의 팀, 카카오 로그인 연결.

식당 자체 정보(이름·분류·태그·메뉴·휴무)는 팀이 같이 쓰고, 회사 위치에 따라 다른 것(도보 시간, 그 동네 목록에 있는지)만
team_restaurants로 옮긴다. 지금까지의 데이터는 기본 팀(t_default) 하나로 옮긴다.

Revision ID: 0007
Revises: 0006
"""
import os
import secrets

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

DEFAULT = "t_default"


def upgrade() -> None:
    op.execute("""
    CREATE TABLE teams (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL,
        company     TEXT NOT NULL DEFAULT '',
        address     TEXT NOT NULL DEFAULT '',
        lng         DOUBLE PRECISION,
        lat         DOUBLE PRECISION,
        radius_m    INTEGER NOT NULL DEFAULT 800,
        invite_code TEXT NOT NULL UNIQUE,
        created_at  TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
    )""")
    op.execute("""
    CREATE TABLE team_restaurants (
        team_id       TEXT NOT NULL REFERENCES teams(id),
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
        walk_min      INTEGER NOT NULL,
        is_active     INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (team_id, restaurant_id)
    )""")
    op.execute(f"INSERT INTO teams (id, name, address, invite_code) VALUES ('{DEFAULT}', '우리 팀', "
               f"'{os.environ.get('COMPANY_ADDRESS', '').replace(chr(39), '')}', '{secrets.token_urlsafe(6)}')")
    op.execute(f"INSERT INTO team_restaurants (team_id, restaurant_id, walk_min, is_active) "
               f"SELECT '{DEFAULT}', id, walk_min, is_active FROM restaurants")
    for table in ("users", "negotiations", "restaurant_changes"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN team_id TEXT REFERENCES teams(id)")
        op.execute(f"UPDATE {table} SET team_id = '{DEFAULT}'")
    # 팀을 적지 않은 행은 예전부터 있던 기본 팀 (시뮬레이션·평가·예전 스크립트가 그대로 돈다)
    for table in ("users", "negotiations"):
        op.execute(f"ALTER TABLE {table} ALTER COLUMN team_id SET DEFAULT '{DEFAULT}'")
        op.execute(f"ALTER TABLE {table} ALTER COLUMN team_id SET NOT NULL")
    op.execute("CREATE INDEX negotiations_team ON negotiations (team_id, id)")
    op.execute("ALTER TABLE users ADD COLUMN kakao_id TEXT UNIQUE")  # 카카오 회원 번호. 비밀번호·이메일은 받지 않는다
    op.execute("ALTER TABLE restaurants DROP COLUMN walk_min")
    op.execute("ALTER TABLE restaurants DROP COLUMN is_active")


def downgrade() -> None:
    op.execute("ALTER TABLE restaurants ADD COLUMN walk_min INTEGER NOT NULL DEFAULT 10")
    op.execute("ALTER TABLE restaurants ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    op.execute(f"UPDATE restaurants r SET walk_min = t.walk_min, is_active = t.is_active FROM team_restaurants t "
               f"WHERE t.restaurant_id = r.id AND t.team_id = '{DEFAULT}'")
    op.execute("ALTER TABLE users DROP COLUMN kakao_id")
    op.execute("DROP INDEX negotiations_team")
    for table in ("users", "negotiations", "restaurant_changes"):
        op.execute(f"ALTER TABLE {table} DROP COLUMN team_id")
    op.execute("DROP TABLE team_restaurants")
    op.execute("DROP TABLE teams")
