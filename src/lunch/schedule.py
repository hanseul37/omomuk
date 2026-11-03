"""예약 실행 (Prefect): 평일 11:00 오늘 협상, 매일 02:00 재학습, 월요일 06:00 식당 동기화. 모두 한국 시간.

Windows 작업 스케줄러 대신 이 프로세스 하나가 두 예약을 띄워 둔다. 실행 기록·다음 실행 시각은 Prefect 화면.
  uv run lunch schedule      (docker compose에서는 scheduler 컨테이너)
"""
from prefect import flow, serve
from prefect.schedules import Cron

from lunch.pipeline import retrain
from lunch.storage.db import db_url

TZ = "Asia/Seoul"


@flow(name="lunch-today", log_prints=True)
def today_negotiation() -> str:
    """오늘 참여자로 협상을 큐에 넣는다. 실행은 워커가 한다 (화면 버튼과 같은 경로)."""
    from lunch.worker import enqueue
    job = enqueue()
    print(f"오늘 협상을 큐에 넣었어요 (job {job})")
    return job


@flow(name="restaurants-sync", log_prints=True)
def restaurants_sync() -> dict:
    """카카오에서 회사 근처 음식점을 다시 가져와 DB와 맞춘다. 한 번에 너무 많이 사라지면 실패로 남긴다."""
    from lunch.kakao import fetch_restaurants, settings, sync
    from lunch.storage.db import connect
    restaurants = fetch_restaurants(**settings())
    conn = connect()
    try:
        counts = sync(conn, restaurants)
    finally:
        conn.close()
    print(f"식당 동기화: 새로 {counts['added']}, 문 닫음 {counts['closed']}, 다시 엶 {counts['reopened']}, "
          f"바뀜 {counts['updated']} (가져온 {counts['total']}곳)")
    return counts


def run(today_cron: str = "0 11 * * 1-5", retrain_cron: str = "0 2 * * *", sync_cron: str = "0 6 * * 1") -> None:
    db = db_url()
    serve(
        today_negotiation.to_deployment(name="today", schedules=[Cron(today_cron, timezone=TZ)]),
        retrain.to_deployment(name="retrain-real", schedules=[Cron(retrain_cron, timezone=TZ)],
                              parameters={"db": db, "source": "real"}),
        restaurants_sync.to_deployment(name="weekly", schedules=[Cron(sync_cron, timezone=TZ)]),
    )
