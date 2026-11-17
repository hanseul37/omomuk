"""예약 실행 (Prefect): 평일 11:00 오늘 협상, 매일 02:00 재학습, 03:00 DB 백업, 월요일 06:00 식당 동기화,
매일 09:00 예약 점검, 일요일 05:00 정리.
모두 한국 시간. 실행 기록·다음 실행 시각은 Prefect 화면. 실패하면 운영 알림(notify.py)이 간다.
  uv run lunch schedule      (docker compose에서는 scheduler 컨테이너)
"""
from prefect import flow, serve
from prefect.schedules import Cron

from server.notify import flow_failed, notify
from server.pipeline import retrain
from server.storage.db import db_url

TZ = "Asia/Seoul"
TUNE_TRIALS = 30  # 매일 재학습의 Optuna 시도 횟수. 별점 수백 건이면 몇 초
ON_FAIL = {"on_failure": [flow_failed], "on_crashed": [flow_failed]}


def active_teams(conn) -> list[str]:
    """팀원이 있는 팀. 빈 팀(새 설치의 기본 팀 등)은 협상도 식당 동기화도 하지 않는다 (주소가 없어 매주 실패 알림이 가지 않게)."""
    return [r[0] for r in conn.execute("SELECT t.id FROM teams t WHERE EXISTS "
                                       "(SELECT 1 FROM users u WHERE u.team_id = t.id AND u.left_at IS NULL) ORDER BY t.id")]


@flow(name="lunch-today", log_prints=True, **ON_FAIL)
def today_negotiation() -> str:
    """팀마다 오늘 참여자로 협상을 큐에 넣고 끝날 때까지 지켜본다. 실행은 워커가 한다 (화면 버튼과 같은 경로).
    넣기만 하고 끝내면, 워커가 죽어 있을 때 아무도 모른 채 점심 결과가 오지 않는다."""
    from server.storage.db import connect
    from server.worker import enqueue, watch
    conn = connect()
    try:
        teams = active_teams(conn)
    finally:
        conn.close()
    jobs = {t: enqueue(team=t) for t in teams}  # 팀마다 큐에 먼저 다 넣고 (워커가 여럿이면 같이 돈다)
    for t, job in jobs.items():
        s = watch(job)
        print(f"{t}: 협상 작업 {s['status']}, 협상 #{s.get('negotiation_id')} {s.get('message') or ''}")
    return ",".join(jobs.values())


@flow(name="restaurants-sync", log_prints=True, **ON_FAIL)
def restaurants_sync() -> dict:
    """팀마다 회사 근처 음식점을 카카오에서 다시 가져와 DB와 맞춘다. 한 팀이라도 실패하면(너무 많이 사라짐 등) 실패로 남긴다."""
    from server.storage.db import connect
    from server.teams import sync_team
    conn = connect()
    try:
        teams = active_teams(conn)
    finally:
        conn.close()
    out, failed = {}, []
    for t in teams:
        try:
            counts = out[t] = sync_team(t)
        except Exception as e:  # 한 팀 실패가 다른 팀 동기화를 막지 않게
            failed.append(f"{t}: {type(e).__name__}: {e}")
            continue
        print(f"{t} 식당 동기화: 새로 {counts['added']}, 문 닫음 {counts['closed']}, 다시 엶 {counts['reopened']}, "
              f"바뀜 {counts['updated']} (가져온 {counts['total']}곳)")
        if counts["added"] or counts["closed"]:  # 새 가게의 자동 태그(알레르기)는 사람이 확인해야 한다
            notify("ops", f"🏪 식당 변화 ({t})", [f"새로 {counts['added']} · 문 닫음 {counts['closed']} · "
                                               f"다시 엶 {counts['reopened']}",
                                               "새 가게의 알레르기 관련 태그를 확인해 주세요 (restaurant_changes)"])
    if failed:
        raise RuntimeError("식당 동기화 실패 — " + "; ".join(failed))
    return out


@flow(name="db-backup", log_prints=True, **ON_FAIL)
def db_backup() -> dict:
    """pg_dump → MinIO, 임시 DB에 되살려 행 수 확인, 14일 지난 백업 삭제. 실패하면 운영 알림."""
    from server.backup import backup
    r = backup()
    print(f"백업: {', '.join(r['uploaded'])} (복원 확인 표 {len(r['rows'])}개), 지운 백업 {len(r['deleted'])}개")
    return r


@flow(name="weekly-quote", log_prints=True, **ON_FAIL)
def weekly_quote() -> dict:
    """팀마다 이번 주 발언 중 명대사 하나를 LLM으로 골라 둔다 (팀 기록 화면). 발언이 없는 팀은 건너뛴다."""
    from server.daily import today
    from server.stats import pick_quote, week_of
    from server.storage.db import connect
    conn = connect()
    try:
        week, out = week_of(today()), {}
        for t in active_teams(conn):
            if q := pick_quote(conn, t, week):
                out[t] = q
                print(f"{t} 명대사: {q['name']} \"{q['reason']}\"")
        return out
    finally:
        conn.close()


@flow(name="cleanup", log_prints=True, **ON_FAIL)
def cleanup_flow() -> dict:
    """30일 지난 드리프트 리포트와 남은 임시 데이터베이스를 지운다."""
    from server.cleanup import cleanup
    r = cleanup()
    print(f"정리: 리포트 {r['reports']}개, 임시 DB {', '.join(r['databases']) or '없음'}")
    return r


@flow(name="schedule-check", log_prints=True, **ON_FAIL)
def schedule_check() -> list[str]:
    """예약마다 앞으로 잡힌 실행이 있는지 본다. 예약이 '활성'이어도 스케줄러가 조용히 실패하면 실행이 안 생긴다
    (docs/troubleshooting.md 17번). 없으면 운영 알림."""
    import httpx
    from datetime import datetime, timezone
    from prefect.settings import PREFECT_API_URL
    api = PREFECT_API_URL.value().rstrip("/")
    now = datetime.now(timezone.utc).isoformat()
    missing = []
    with httpx.Client(timeout=10) as c:
        for d in c.post(f"{api}/deployments/filter", json={}).raise_for_status().json():
            if d.get("paused") or not d.get("schedules"):
                continue
            n = c.post(f"{api}/flow_runs/count", json={
                "deployments": {"id": {"any_": [d["id"]]}},
                "flow_runs": {"state": {"type": {"any_": ["SCHEDULED"]}}, "expected_start_time": {"after_": now}},
            }).raise_for_status().json()
            if not n:
                missing.append(d["name"])
    if missing:
        notify("ops", "⚠️ 예정된 실행이 없는 예약", [", ".join(missing), "Prefect 서버 로그를 확인해 주세요"], level="error")
    print(f"예약 점검: {'이상 없음' if not missing else '실행 없음 ' + ', '.join(missing)}")
    return missing


def run(today_cron: str = "0 11 * * 1-5", retrain_cron: str = "0 2 * * *", sync_cron: str = "0 6 * * 1",
        check_cron: str = "0 9 * * *", backup_cron: str = "0 3 * * *", cleanup_cron: str = "0 5 * * 0",
        quote_cron: str = "0 14 * * 5") -> None:
    db = db_url()
    serve(
        today_negotiation.to_deployment(name="today", schedules=[Cron(today_cron, timezone=TZ)]),
        retrain.with_options(**ON_FAIL).to_deployment(name="retrain-real", schedules=[Cron(retrain_cron, timezone=TZ)],
                              parameters={"db": db, "source": "real", "tune": TUNE_TRIALS}),
        db_backup.to_deployment(name="nightly", schedules=[Cron(backup_cron, timezone=TZ)]),
        restaurants_sync.to_deployment(name="weekly", schedules=[Cron(sync_cron, timezone=TZ)]),
        schedule_check.to_deployment(name="daily", schedules=[Cron(check_cron, timezone=TZ)]),
        cleanup_flow.to_deployment(name="weekly", schedules=[Cron(cleanup_cron, timezone=TZ)]),
        weekly_quote.to_deployment(name="friday", schedules=[Cron(quote_cron, timezone=TZ)]),
    )
