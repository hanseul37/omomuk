"""하루 한 번 점심 협상 (작업 스케줄러·화면 버튼 공용).
기본은 팀 전체가 참여한다. 입력을 안 한 사람은 프로필로, '오늘 빠져요'를 누른 사람만 빠진다."""
import os

from server.ml.features import today  # noqa: F401 (화면·API·워커가 여기서 가져간다)
from server.negotiation.engine import run_negotiation
from server.storage.db import DEFAULT_TEAM, daily_inputs, negotiation_on
from server.storage.pg import PgConnection as Connection

RUN_AT = os.environ.get("LUNCH_RUN_AT", "11:00")  # 화면 안내용. 실제 실행 시각은 작업 스케줄러 설정


def participants(conn: Connection, day: str, team: str = DEFAULT_TEAM) -> tuple[list[str], dict[str, dict]]:
    """(오늘 참여자, 그들의 입력). 그 팀에서 프로필이 있는 사람 중 '오늘 빠져요'를 누르지 않은 사람."""
    inputs = daily_inputs(conn, day)
    people = [r[0] for r in conn.execute("SELECT p.user_id FROM profiles p JOIN users u ON u.id = p.user_id "
                                         "WHERE u.team_id = ? AND u.left_at IS NULL ORDER BY p.user_id", (team,))
              if not inputs.get(r[0], {}).get("skip")]
    return people, {u: inputs[u] for u in people if u in inputs}


def run_today(conn: Connection, day: str | None = None, force: bool = False,
              on_message=None, team: str = DEFAULT_TEAM) -> tuple[dict | None, str]:
    """(결과, 안내 문구). 이미 돌았거나 참여자가 2명 미만이면 결과는 None. CLI용 (예약·화면은 worker.negotiate)."""
    day = day or today()
    if not force and negotiation_on(conn, day, team):
        return None, "오늘 협상은 이미 끝났어요."
    people, answers = participants(conn, day, team)
    if len(people) < 2:
        return None, f"오늘 참여하는 사람이 {len(people)}명이라 협상하지 않았어요 (2명 이상 필요)."
    # 다시 돈 협상은 화면의 강제 실행과 같이 테스트로 남긴다 (그날 결과·별점·양보 포인트에 안 들어간다)
    res = run_negotiation(conn, people, answers=answers, context={"date": day} | ({"test": True} if force else {}),
                          on_message=on_message)
    return res, f"{len(people)}명 협상 완료 (입력 {len(answers)}명)"
