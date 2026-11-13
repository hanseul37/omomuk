"""DB 백업: pg_dump로 떠서 MinIO(S3) backups 버킷에 올리고, 받은 파일을 임시 DB에 복원해 행 수를 맞춰 본다.
복원해 보지 않은 백업은 백업이 아니다. 오래된 백업(KEEP_DAYS)은 지운다.

  uv run lunch db backup      (예약: 매일 03:00, scheduler 컨테이너. pg_dump·pg_restore가 있어야 한다)
되살리기: docs/operations.md '백업과 복원'
"""
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from server.storage.db import connect, db_name, db_url

BUCKET = "backups"
EXTRA = ("mlflow",)  # 모델 레지스트리. prefect·langfuse는 다시 만들 수 있는 실행 기록
APP = "lunch"  # 운영 DB: 데모 모드(LUNCH_DB=lunch_demo)인 동안에도 백업한다
KEEP_DAYS = 14
CHECK_DB = "lunch_restore_check"


def s3():
    import boto3
    return boto3.client("s3", endpoint_url=os.environ.get("BACKUP_S3_ENDPOINT", "http://127.0.0.1:9000"),
                        aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID", "minio"),
                        aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY", "lunch-minio"))


def expired(keys: list[str], now: datetime, days: int = KEEP_DAYS) -> list[str]:
    """'{db}/YYYYmmdd-HHMMSS.dump' 중 days일보다 오래된 것. 이름에 시각을 넣어 목록만으로 정한다."""
    cut = (now - timedelta(days=days)).strftime("%Y%m%d-%H%M%S")
    return [k for k in keys if k.rsplit("/", 1)[-1].removesuffix(".dump") < cut]


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} 실패: {r.stderr.strip()[-500:]}")


def counts(target) -> dict[str, int]:
    conn = connect(target)
    try:
        tables = [r["table_name"] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")]
        return {t: conn.execute(f'SELECT COUNT(*) AS n FROM "{t}"').fetchone()["n"] for t in sorted(tables)}
    finally:
        conn.close()


def restore_check(dump: Path, live: dict[str, int]) -> None:
    """dump를 빈 임시 DB에 되살려 표마다 행 수가 백업 직전과 같은지 본다. 다르면 예외."""
    from server.storage.db import drop_database, recreate_database
    url = recreate_database(CHECK_DB, template="template0")  # 빈 DB (스키마는 dump에서 온다)
    try:
        run(["pg_restore", "--no-owner", "--exit-on-error", "-d", url, str(dump)])
        got = counts(url)
        if got != live:
            diff = {t: (live.get(t), got.get(t)) for t in live.keys() | got.keys() if live.get(t) != got.get(t)}
            raise RuntimeError(f"복원한 행 수가 달라요 (원본, 복원): {diff}")
    finally:
        drop_database(CHECK_DB)


def backup(databases=None, client=None, now: datetime | None = None) -> dict:
    """{uploaded: [key], deleted: [key], rows: {표: 행 수}}. 실패하면 예외 (예약 실행은 운영 알림)."""
    databases = databases or list(dict.fromkeys((APP, db_name(), *EXTRA)))
    client = client or s3()
    now = now or datetime.now(timezone.utc)
    try:
        client.head_bucket(Bucket=BUCKET)
    except client.exceptions.ClientError:
        client.create_bucket(Bucket=BUCKET)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    uploaded, rows = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        for name in databases:
            dump = Path(tmp) / f"{name}.dump"
            live = counts(name) if name in (APP, db_name()) else None
            run(["pg_dump", "-Fc", "--no-owner", "-f", str(dump), db_url(name)])
            if live is not None:  # 앱 DB는 올리기 전에 되살려 본다
                restore_check(dump, live)
                rows = live if name == db_name() else rows
            key = f"{name}/{stamp}.dump"
            client.upload_file(str(dump), BUCKET, key)
            uploaded.append(key)
            if copy_dir := os.environ.get("BACKUP_COPY_DIR"):  # 마지막 백업 하나는 WSL 디스크 밖(Windows 폴더)에도
                shutil.copy(dump, Path(copy_dir) / f"{name}.dump")
    keys = [o["Key"] for page in client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET)
            for o in page.get("Contents", [])]
    deleted = expired(keys, now)
    for k in deleted:
        client.delete_object(Bucket=BUCKET, Key=k)
    return {"uploaded": uploaded, "deleted": deleted, "rows": rows}
