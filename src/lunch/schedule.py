"""예약 실행 (Prefect): 평일 11:00 오늘 협상, 매일 02:00 재학습. 둘 다 한국 시간.

Windows 작업 스케줄러 대신 이 프로세스 하나가 두 예약을 띄워 둔다. 실행 기록·다음 실행 시각은 Prefect 화면.
  uv run lunch schedule      (docker compose에서는 scheduler 컨테이너)
"""
import os

from prefect import flow, serve
from prefect.schedules import Cron

from lunch.pipeline import retrain

TZ = "Asia/Seoul"


@flow(name="lunch-today", log_prints=True)
def today_negotiation() -> str:
    """오늘 참여자로 협상을 큐에 넣는다. 실행은 워커가 한다 (화면 버튼과 같은 경로)."""
    from lunch.worker import enqueue
    job = enqueue()
    print(f"오늘 협상을 큐에 넣었어요 (job {job})")
    return job


def run(today_cron: str = "0 11 * * 1-5", retrain_cron: str = "0 2 * * *") -> None:
    db = os.environ.get("DATABASE_URL") or "data/lunch.db"
    serve(
        today_negotiation.to_deployment(name="today", schedules=[Cron(today_cron, timezone=TZ)]),
        retrain.to_deployment(name="retrain-real", schedules=[Cron(retrain_cron, timezone=TZ)],
                              parameters={"db": db, "source": "real"}),
    )
