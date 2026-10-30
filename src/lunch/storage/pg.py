"""Postgres 연결을 sqlite3.Connection처럼 쓰게 하는 얇은 어댑터 (docker compose·AWS용).

코드 전체가 `conn.execute(sql, params)`, `with conn:`, `row["col"]`/`row[0]` 방식이라 이 모양만 맞춘다.
SQL은 SQLite와 Postgres 양쪽에서 도는 문법만 쓴다 (날짜 계산은 파이썬에서 해서 파라미터로 넘긴다).
"""
import re

import psycopg
from psycopg.types.numeric import FloatLoader

SCHEMA_REWRITES = [  # schema.sql(SQLite)을 Postgres용으로
    ("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY"),
    ("DEFAULT CURRENT_TIMESTAMP", "DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))"),
]


class Row(tuple):
    """sqlite3.Row처럼 번호(row[0])와 이름(row["id"]) 둘 다로 읽힌다. dict(row)도 된다."""

    def __new__(cls, values, index: dict[str, int]):
        row = super().__new__(cls, values)
        row._index = index
        return row

    def __getitem__(self, key):
        return super().__getitem__(self._index[key] if isinstance(key, str) else key)

    def keys(self):
        return list(self._index)


def row_factory(cursor):
    index = {d.name: i for i, d in enumerate(cursor.description or [])}
    return lambda values: Row(values, index)


def placeholders(sql: str) -> str:
    """SQLite의 ? 자리표시를 psycopg의 %s로. SQL 안의 %는 %%로 막는다."""
    return sql.replace("%", "%%").replace("?", "%s")


class PgConnection:
    dialect = "postgres"

    def __init__(self, url: str):
        self.raw = psycopg.connect(url, autocommit=True, row_factory=row_factory)
        self.raw.adapters.register_loader("numeric", FloatLoader)  # AVG 결과가 Decimal로 오지 않게
        self._tx = []

    def execute(self, sql: str, params=()):
        cur = self.raw.cursor()
        cur.execute(placeholders(sql), tuple(params))
        return cur

    def executemany(self, sql: str, seq):
        cur = self.raw.cursor()
        rows = [tuple(p) for p in seq]
        if rows:
            cur.executemany(placeholders(sql), rows)
        return cur

    def executescript(self, script: str) -> None:
        for old, new in SCHEMA_REWRITES:
            script = script.replace(old, new)
        script = re.sub(r"--[^\n]*", "", script)  # 주석 안의 ; 로 문장이 쪼개지지 않게
        for stmt in filter(str.strip, script.split(";")):
            self.raw.execute(stmt)

    def columns(self, table: str) -> set[str]:
        return {r[0] for r in self.raw.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))}

    def commit(self) -> None:  # autocommit이라 할 일이 없다. 묶어야 하는 쓰기는 with conn: 안에서 한다
        pass

    def close(self) -> None:
        self.raw.close()

    def __enter__(self):
        tx = self.raw.transaction()
        tx.__enter__()
        self._tx.append(tx)
        return self

    def __exit__(self, *exc):
        return self._tx.pop().__exit__(*exc)
