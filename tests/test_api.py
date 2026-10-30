import os

import pytest
from fastapi.testclient import TestClient

from lunch import worker
from lunch.storage.db import connect, init_db, save_daily_input, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    path = tmp_path / "api.db"
    monkeypatch.setenv("LUNCH_DB_PATH", str(path))
    conn = connect(path)
    init_db(conn)
    seed(conn)
    conn.close()
    return path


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
        nid = worker.negotiate(users, day, force)
        jobs[str(len(jobs))] = {"status": "finished", "negotiation_id": nid, "message": meta.get("message")}
        return str(len(jobs) - 1)
    monkeypatch.setattr(worker, "enqueue", enqueue)
    monkeypatch.setattr(worker, "job_status", lambda job_id: jobs[job_id])


def client():
    from lunch.api import create_app
    return TestClient(create_app())


def test_negotiation_through_api(db, inline_queue):
    c = client()
    job = c.post("/negotiations", json={"users": ALL, "date": "2026-10-30"}).json()["job_id"]
    status = c.get(f"/jobs/{job}").json()
    nid = status["negotiation_id"]
    assert status["status"] == "finished" and nid
    neg = c.get(f"/negotiations/{nid}").json()
    assert neg["status"] in ("agreed", "decided") and neg["restaurant"]
    msgs = c.get(f"/negotiations/{nid}/messages").json()["messages"]
    assert len(msgs) >= 3 and msgs[0]["round"] == 1
    assert len(c.get(f"/negotiations/{nid}/messages", params={"after": 2}).json()["messages"]) == len(msgs) - 2
    events = c.get(f"/negotiations/{nid}/events").text  # 끝난 협상: 발언을 다 보내고 done
    assert events.count("event: message") == len(msgs) and "event: done" in events
    assert c.get("/negotiations/999999").status_code == 404


def test_today_uses_participants_and_runs_once(db, inline_queue):
    conn = connect(db)
    save_daily_input(conn, "2026-10-30", "u_jihoon", {"skip": True})
    conn.close()
    c = client()
    first = c.get(f"/jobs/{c.post('/negotiations', json={'date': '2026-10-30'}).json()['job_id']}").json()
    assert first["negotiation_id"]
    users = connect(db).execute("SELECT participants FROM negotiations WHERE id = ?",
                                (first["negotiation_id"],)).fetchone()[0]
    assert "u_jihoon" not in users  # 오늘 빠진 사람은 제외
    again = c.get(f"/jobs/{c.post('/negotiations', json={'date': '2026-10-30'}).json()['job_id']}").json()
    assert again["negotiation_id"] is None and "이미" in again["message"]  # 하루 한 번


def test_queue_down_is_503(db, monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")  # 아무도 듣지 않는 포트
    assert client().post("/negotiations", json={}).status_code == 503


@pytest.mark.skipif(not os.environ.get("TEST_REDIS_URL"), reason="TEST_REDIS_URL 없음")
def test_real_redis_queue(db, monkeypatch):
    """실제 Redis + RQ 워커 (burst: 쌓인 작업만 처리하고 끝난다)."""
    from rq import SimpleWorker
    monkeypatch.setenv("REDIS_URL", os.environ["TEST_REDIS_URL"])
    c = client()
    job = c.post("/negotiations", json={"users": ALL, "date": "2026-10-30", "force": True}).json()["job_id"]
    assert c.get(f"/jobs/{job}").json()["status"] == "queued"
    SimpleWorker([worker.QUEUE], connection=worker.redis_conn()).work(burst=True)
    status = c.get(f"/jobs/{job}").json()
    assert status["status"] == "finished" and status["negotiation_id"]
