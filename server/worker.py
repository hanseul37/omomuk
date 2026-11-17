"""협상 워커: Redis 큐(RQ)에서 협상 작업을 꺼내 실행한다. 화면·API·예약은 큐에 넣기만 한다.

협상은 LLM을 20~30번 불러 1~3분 걸린다. 화면 프로세스에서 돌리면 새로고침에 끊기므로 워커가 맡는다.
발언은 엔진이 나올 때마다 DB에 저장하므로, 진행 상황은 DB(API)로 본다.

  uv run lunch worker          (docker compose에서는 worker 컨테이너)
"""
import os
import sys

from server.daily import participants, today
from server.notify import notify
from server.negotiation.engine import run_negotiation
from server.storage.db import DEFAULT_TEAM, connect, init_db, negotiation_on, ts

QUEUE = "negotiations"
JOB_TIMEOUT = 15 * 60  # 협상 한 번이 이보다 오래 걸리면 실패로 본다


def redis_conn():
    from redis import Redis
    from server.storage.db import redis_url
    return Redis.from_url(redis_url())


def enqueue(users: list[str] | None = None, day: str | None = None, force: bool = False,
            team: str = DEFAULT_TEAM) -> str:
    """협상 작업을 큐에 넣고 job id를 돌려준다. users가 없으면 그 팀의 그날 참여자 전원 (11시 예약과 같은 경로)."""
    from rq import Queue
    job = Queue(QUEUE, connection=redis_conn()).enqueue(
        "server.worker.negotiate", users, day, force, team, job_timeout=JOB_TIMEOUT, result_ttl=24 * 3600,
        meta={"team": team})
    return job.id


def enqueue_import(team: str, relocate: bool = False) -> str:
    """팀 회사 근처 식당을 카카오에서 가져오는 작업 (수십 초라 화면 요청에서 하지 않는다)."""
    from rq import Queue
    return Queue(QUEUE, connection=redis_conn()).enqueue(
        "server.teams.import_restaurants", team, relocate, job_timeout=10 * 60, result_ttl=24 * 3600,
        meta={"team": team}).id


def job_status(job_id: str) -> dict:
    """{status: queued|started|finished|failed, negotiation_id, message, team}"""
    from rq.job import Job
    job = Job.fetch(job_id, connection=redis_conn())
    status = job.get_status(refresh=True)
    return {"status": getattr(status, "value", status), "negotiation_id": job.meta.get("negotiation_id"),
            "team": job.meta.get("team"),
            "message": job.meta.get("message") or (str(job.latest_result().exc_string).splitlines()[-1]
                                                   if status == "failed" and job.latest_result() else None)}


START_WAIT = 2 * 60   # 이 안에 아무 워커도 작업을 꺼내지 않으면 워커가 죽은 것으로 본다
FINISH_WAIT = 20 * 60  # 협상이 이보다 오래 끝나지 않으면 멈춘 것으로 본다


def watch(job_id: str, start_wait: float = START_WAIT, finish_wait: float = FINISH_WAIT, poll: float = 10,
          status=None, sleep=None, clock=None) -> dict:
    """작업이 끝날 때까지 지켜본다. 워커가 꺼내지 않거나 협상이 멈추면 RuntimeError (11시 예약을 실패로 남겨 운영 알림).
    협상 자체의 실패는 워커가 이미 알리므로 여기서는 상태만 돌려준다."""
    import time
    status, sleep, clock = status or job_status, sleep or time.sleep, clock or time.monotonic
    begin = clock()
    while True:
        s = status(job_id)
        if s["status"] in ("finished", "failed", "stopped", "canceled"):
            return s
        waited = clock() - begin
        if s["status"] in ("queued", "scheduled", "deferred") and waited >= start_wait:
            raise RuntimeError(f"협상 작업을 {start_wait / 60:.0f}분 동안 아무 워커도 꺼내지 않았어요. "
                               "워커 컨테이너를 확인해 주세요 (docker compose ps worker)")
        if waited >= finish_wait:
            raise RuntimeError(f"협상이 {finish_wait / 60:.0f}분째 끝나지 않았어요 (작업 {job_id}, 상태 {s['status']}). "
                               "docker compose logs worker를 확인해 주세요")
        sleep(poll)


def negotiate(users: list[str] | None, day: str | None, force: bool = False, team: str = DEFAULT_TEAM) -> int | None:
    """큐에서 꺼내 실행되는 협상 하나. 협상 id가 생기는 즉시 job.meta에 남겨 API·화면이 따라올 수 있게 한다."""
    from rq import get_current_job
    job = get_current_job()

    def note(**meta) -> None:
        if job:
            job.meta.update(meta)
            job.save_meta()

    day = day or today()
    conn = connect()
    try:
        init_db(conn)
        # 워커가 죽어서 'running'에 멈춘 협상은 실패로 정리한다 (협상 한 번은 길어야 몇 분)
        with conn:
            conn.execute("UPDATE negotiations SET status = 'failed' WHERE status = 'running' AND created_at < ?",
                         (ts(days=-1 / 24),))
        people, answers = participants(conn, day, team)
        if not users and not force:
            # 팀마다 그날 실제 협상은 하나만: 워커가 여럿이면 둘이 동시에 "아직 안 했네"로 볼 수 있다.
            # 팀·날짜 잠금을 잡고, 기다린 쪽은 앞 협상이 끝난 뒤 아래 확인에서 건너뛴다 (연결이 닫히면 잠금도 풀린다)
            conn.execute("SELECT pg_advisory_lock(hashtext(?))", (f"lunch-day:{team}:{day}",))
        if users:
            people, answers = users, {u: a for u, a in answers.items() if u in users}
        elif not force and negotiation_on(conn, day, team):
            note(message="오늘 협상은 이미 끝났어요.")
            return None
        if len(people) < 2:
            note(message=f"참여하는 사람이 {len(people)}명이라 협상하지 않았어요 (2명 이상 필요).")
            return None
        test = force or bool(users)  # 사람을 골라 돌린 협상도 그날 실제 결과를 덮지 않게 테스트로 남긴다

        def started(nid: int) -> None:
            note(negotiation_id=nid)
            if not test:  # 지금 들어오면 진행 중인 협상을 보며 내 에이전트에게 귓속말할 수 있다
                notify("team", f"🍱 {day} 점심 협상 시작", [f"{len(people)}명 · 1~3분 걸려요. 지금 들어오면 내 에이전트에게 귓속말할 수 있어요."]
                       + ([f"[협상 보러 가기]({url})"] if (url := os.environ.get("LUNCH_UI_URL")) else []), team=team)
        try:
            # 테스트 협상은 표시를 남겨 그날 실제 협상·별점·양보 포인트·최근 간 곳에서 뺀다
            res = run_negotiation(conn, people, answers=answers, context={"date": day} | ({"test": True} if test else {}),
                                  on_start=started)
        except Exception as e:
            notify("ops", "⚠️ 협상 실패", [f"{day} · 참여 {len(people)}명", f"{type(e).__name__}: {e}"[:500]], level="error")
            raise
        from server.monitor import llm_alerts, llm_quality
        if bad := llm_alerts(q := llm_quality(conn, negotiation_id=res["id"])):  # 프롬프트·모델 이상은 운영 채널로
            notify("ops", "⚠️ LLM 발언 품질", [f"협상 #{res['id']} · 발언 {q['turns']}차례", *bad], level="warn")
        if test:  # 테스트 협상은 팀이 아니라 운영 채널로 (결과 카드 모양을 확인할 수 있게)
            notify("ops", f"🧪 테스트 협상 {day}: {res['restaurant']['name']}", result_lines(res, len(people)))
        else:
            notify("team", f"🍱 {day} 점심: {res['restaurant']['name']}", result_lines(res, len(people)), level="good",
                   team=team)
        return res["id"]
    finally:
        conn.close()


def result_lines(res: dict, people: int) -> list[str]:
    r = res["restaurant"]
    how = "모두 합의" if res["status"] == "agreed" else "중재자 판정"
    lines = [f"{r['category']} · 도보 {r['walk_min']}분 · {how} ({res['rounds']}라운드, {people}명)"]
    if res.get("backups"):
        lines.append("다른 후보: " + ", ".join(b["name"] for b in res["backups"]))
    if url := os.environ.get("LUNCH_UI_URL"):
        lines.append(f"[협상 과정 보기]({url})")
    return lines


def run_worker() -> None:
    from rq import SimpleWorker, Worker
    # Windows에는 fork가 없어 작업을 같은 프로세스에서 돌린다. 컨테이너(리눅스)에서는 작업마다 fork.
    cls = SimpleWorker if sys.platform == "win32" else Worker
    cls([QUEUE], connection=redis_conn()).work()
