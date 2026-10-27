"""하루 한 번 점심 협상: 오늘 취향을 입력한 사람들로 돌린다 (작업 스케줄러·화면 버튼 공용)."""
import os
import sqlite3
from datetime import date

from lunch.negotiation.engine import run_negotiation
from lunch.storage.db import daily_inputs, negotiation_on

RUN_AT = os.environ.get("LUNCH_RUN_AT", "11:00")  # 화면 안내용. 실제 실행 시각은 작업 스케줄러 설정


def today() -> str:
    return date.today().isoformat()


def run_today(conn: sqlite3.Connection, day: str | None = None, force: bool = False,
              on_message=None) -> tuple[dict | None, str]:
    """(결과, 안내 문구). 이미 돌았거나 입력이 2명 미만이면 결과는 None."""
    day = day or today()
    # shortcut: 스케줄러와 버튼이 같은 순간에 돌면 두 번 협상될 수 있다. 동시 실행이 문제되면 락을 건다.
    if not force and negotiation_on(conn, day):
        return None, "오늘 협상은 이미 끝났어요."
    inputs = daily_inputs(conn, day)
    if len(inputs) < 2:
        return None, f"오늘 취향을 입력한 사람이 {len(inputs)}명이라 협상하지 않았어요 (2명 이상 필요)."
    res = run_negotiation(conn, list(inputs), answers=inputs, context={"date": day}, on_message=on_message)
    return res, f"{len(inputs)}명 협상 완료"
