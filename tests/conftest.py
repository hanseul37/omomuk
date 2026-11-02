"""모든 테스트는 Postgres에서 돈다. TEST_DATABASE_URL이 있으면 그 서버(CI), 없으면 Docker로 임시 서버를 띄운다.
테스트마다 마이그레이션이 끝난 템플릿을 복사한 새 데이터베이스를 DATABASE_URL로 준다."""
import os
import socket
import subprocess
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from lunch.storage.db import drop_database, recreate_database


@pytest.fixture(autouse=True)
def sample_data(monkeypatch):
    # 실제 data/restaurants.json(카카오 가져오기 결과) 대신 고정 샘플로 테스트한다.
    monkeypatch.setenv("LUNCH_DATA_DIR", str(Path(__file__).parent / "data"))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def pg_server():
    url, container = os.environ.get("TEST_DATABASE_URL"), None
    if not url:
        port, container = free_port(), f"lunch-pytest-{uuid.uuid4().hex[:8]}"
        # 테스트용이라 메모리 디스크에 디스크 동기화도 끈다 (빠르게)
        subprocess.run(["docker", "run", "-d", "--rm", "--name", container, "-e", "POSTGRES_PASSWORD=test",
                        "-e", "POSTGRES_DB=lunch", "-p", f"127.0.0.1:{port}:5432", "--tmpfs", "/var/lib/postgresql/data",
                        "postgres:17-alpine", "-c", "fsync=off", "-c", "synchronous_commit=off",
                        "-c", "full_page_writes=off"], check=True, capture_output=True)
        url = f"postgresql://postgres:test@127.0.0.1:{port}/lunch"
        for _ in range(60):
            try:
                psycopg.connect(url).close()
                break
            except psycopg.OperationalError:
                time.sleep(0.5)
    os.environ["DATABASE_URL"] = url
    recreate_database("lunch_template")  # Alembic으로 한 번 올려 두고 테스트마다 복사한다
    yield url
    if container:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True)


@pytest.fixture(autouse=True)
def database(pg_server, monkeypatch):
    """테스트마다 빈(스키마만 있는) 새 데이터베이스. connect()가 이걸 쓴다."""
    monkeypatch.setenv("DATABASE_URL", pg_server)
    name = f"t_{uuid.uuid4().hex[:12]}"
    url = recreate_database(name, template="lunch_template")
    monkeypatch.setenv("DATABASE_URL", url)
    yield url
    monkeypatch.setenv("DATABASE_URL", pg_server)
    drop_database(name)


@pytest.fixture
def mlflow_db(monkeypatch, pg_server):
    """MLflow 실험·레지스트리도 테스트마다 새 Postgres 데이터베이스에."""
    name = f"mlflow_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(pg_server.rsplit("/", 1)[0] + "/postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    uri = pg_server.rsplit("/", 1)[0].replace("postgresql://", "postgresql+psycopg://", 1) + f"/{name}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    yield uri


def sim_name() -> str:
    """시뮬레이션용 데이터베이스 이름 (테스트끼리 겹치지 않게)."""
    return f"sim_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def inline_queue(monkeypatch):
    """Redis 없이: 큐에 넣는 순간 바로 실행하고 결과를 기억한다."""
    jobs = {}

    def enqueue(users=None, day=None, force=False):
        meta = {}

        class Job:  # negotiate()가 get_current_job()으로 meta를 남기는 자리
            def __init__(self):
                self.meta = meta

            def save_meta(self):
                pass
        monkeypatch.setattr("rq.get_current_job", lambda: Job())
        from lunch import worker as w
        nid = w.negotiate(users, day, force)
        jobs[str(len(jobs))] = {"status": "finished", "negotiation_id": nid, "message": meta.get("message")}
        return str(len(jobs) - 1)
    monkeypatch.setattr("lunch.worker.enqueue", enqueue)
    monkeypatch.setattr("lunch.worker.job_status", lambda job_id: jobs[job_id])


@pytest.fixture
def api_app(inline_queue, monkeypatch):
    """화면 테스트용: 화면의 API 호출이 실제 HTTP 대신 같은 프로세스의 FastAPI 앱으로 간다 (큐는 바로 실행)."""
    from fastapi.testclient import TestClient

    from lunch.api import create_app
    from lunch.ui import api_client
    monkeypatch.setattr(api_client, "_client", TestClient(create_app()))
