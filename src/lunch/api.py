"""앱 API (FastAPI): 협상을 큐에 넣고, 진행 상황과 발언을 돌려준다. 실행은 워커(worker.py)가 한다.

  uv run lunch api            (기본 0.0.0.0:8700, docker compose에서는 api 컨테이너)
  POST /negotiations                     협상 등록 → {job_id}
  GET  /jobs/{job_id}                    대기·실행·완료·실패, 협상 id
  GET  /negotiations/{id}                상태·결과
  GET  /negotiations/{id}/messages?after=N   N번째 이후 발언
  GET  /negotiations/{id}/events         SSE: 발언이 나올 때마다 한 줄씩, 끝나면 done
"""
import asyncio
import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from lunch import worker
from lunch.storage.db import connect, init_db

FINAL = ("agreed", "decided", "failed")


class NegotiationIn(BaseModel):
    users: list[str] | None = None   # 없으면 그날 참여자 전원
    date: str | None = None          # 없으면 오늘
    force: bool = False              # 그날 이미 결과가 있어도 다시


def negotiation(conn, nid: int) -> dict:
    row = conn.execute("SELECT n.id, n.status, n.rounds, n.result_restaurant_id, r.name AS restaurant "
                       "FROM negotiations n LEFT JOIN restaurants r ON r.id = n.result_restaurant_id WHERE n.id = ?",
                       (nid,)).fetchone()
    if row is None:
        raise HTTPException(404, "없는 협상이에요")
    return dict(row)


def messages(conn, nid: int, after: int = 0) -> list[dict]:
    rows = conn.execute("SELECT raw FROM messages WHERE negotiation_id = ? ORDER BY id", (nid,)).fetchall()
    return [json.loads(r["raw"]) for r in rows[after:]]


def create_app() -> FastAPI:
    app = FastAPI(title="lunch api")
    conn = connect()
    init_db(conn)
    conn.close()

    def db():
        return connect()  # 요청마다 연다 (연결 하나를 여러 요청 스레드가 같이 쓰지 않게)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/negotiations")
    def create(req: NegotiationIn):
        try:
            return {"job_id": worker.enqueue(req.users, req.date, req.force)}
        except Exception as e:  # Redis가 꺼져 있으면 화면에 이유를 보여 준다
            raise HTTPException(503, f"협상 큐에 넣지 못했어요: {e}")

    @app.get("/jobs/{job_id}")
    def job(job_id: str):
        try:
            return worker.job_status(job_id)
        except Exception as e:
            raise HTTPException(404, f"없는 작업이에요: {e}")

    @app.get("/negotiations/{nid}")
    def get(nid: int):
        conn = db()
        try:
            return negotiation(conn, nid)
        finally:
            conn.close()

    @app.get("/negotiations/{nid}/messages")
    def get_messages(nid: int, after: int = 0):
        conn = db()
        try:
            return {"negotiation": negotiation(conn, nid), "messages": messages(conn, nid, after)}
        finally:
            conn.close()

    @app.get("/negotiations/{nid}/events")
    async def events(nid: int, poll: float = 1.0):
        async def stream():
            sent = 0
            while True:
                conn = db()
                try:
                    neg, new = negotiation(conn, nid), messages(conn, nid, sent)
                finally:
                    conn.close()
                for m in new:
                    yield f"event: message\ndata: {json.dumps(m, ensure_ascii=False)}\n\n"
                sent += len(new)
                if neg["status"] in FINAL:
                    yield f"event: done\ndata: {json.dumps(neg, ensure_ascii=False)}\n\n"
                    return
                await asyncio.sleep(poll)
        return StreamingResponse(stream(), media_type="text/event-stream")

    return app
