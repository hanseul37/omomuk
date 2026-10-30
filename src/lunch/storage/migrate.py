"""Postgres 스키마 마이그레이션 (Alembic). SQLite(테스트·로컬·시뮬레이션)는 init_db가 schema.sql로 만든다.

  uv run lunch db upgrade              최신으로 (docker compose에서는 migrate 컨테이너가 한 번 실행)
  uv run lunch db current              지금 버전
  uv run lunch db revision -m "설명"   새 마이그레이션 파일 (SQL은 op.execute로 직접 쓴다)
"""
import os
from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS = Path(__file__).with_name("migrations")


def config(url: str | None = None) -> Config:
    url = url or os.environ.get("DATABASE_URL", "")
    if not url.startswith(("postgresql://", "postgres://")):
        raise ValueError("마이그레이션은 Postgres(DATABASE_URL=postgresql://...)에만 적용한다")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    # psycopg 3 드라이버로 (psycopg2는 설치하지 않는다)
    cfg.set_main_option("sqlalchemy.url", url.replace("postgres://", "postgresql://", 1)
                        .replace("postgresql://", "postgresql+psycopg://", 1))
    return cfg


def upgrade(url: str | None = None, revision: str = "head") -> None:
    command.upgrade(config(url), revision)


def downgrade(url: str | None = None, revision: str = "base") -> None:
    command.downgrade(config(url), revision)


def current(url: str | None = None) -> None:
    command.current(config(url), verbose=True)


def revision(message: str, url: str | None = None) -> None:
    command.revision(config(url), message=message)
