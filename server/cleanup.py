"""정리: 날마다 쌓이는 드리프트 리포트 파일과, 작업이 중간에 죽어 남은 임시 데이터베이스를 지운다.
협상·예측·별점 행은 지우지 않는다 (하루 수십 행이라 작고, 재학습·드리프트 감시가 전 기록을 쓴다).

  예약: 일요일 05:00 (scheduler 컨테이너)
"""
import time
from pathlib import Path

from server.storage.db import ROOT, connect, drop_database

REPORT_DAYS = 30
# 관문(pipeline.system_gate)·복원 확인(backup.restore_check)이 쓰고 지우는 데이터베이스. 정상이면 남지 않는다.
TEMP_DB = ("lunch_gate_%", "lunch_restore_check")


def old_reports(report_dir: Path, days: int = REPORT_DAYS, now: float | None = None) -> list[Path]:
    cut = (now or time.time()) - days * 86400
    return [p for p in report_dir.glob("drift-*.html") if p.stat().st_mtime < cut]


def cleanup(report_dir: Path | None = None) -> dict:
    """{reports: 지운 파일 수, databases: [지운 DB]}"""
    reports = old_reports(Path(report_dir or ROOT / "data" / "reports"))
    for p in reports:
        p.unlink()
    conn = connect()
    try:
        dbs = [r["datname"] for r in conn.execute(
            "SELECT datname FROM pg_database WHERE datname LIKE ? OR datname = ?", TEMP_DB)]
    finally:
        conn.close()
    for name in dbs:
        drop_database(name)
    return {"reports": len(reports), "databases": dbs}
