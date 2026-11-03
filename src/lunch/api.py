"""앱 API (FastAPI): 화면이 쓰는 모든 읽기·쓰기와 협상 등록. 화면은 DB를 모르고 이 API만 부른다.
협상 실행은 워커(worker.py)가 한다.

  uv run lunch api            (기본 0.0.0.0:8700, docker compose에서는 api 컨테이너)
  협상   POST /negotiations → {job_id}, GET /jobs/{job_id}, GET /negotiations, GET /negotiations/{id},
         GET /negotiations/{id}/detail (화면용 전체), /messages?after=N, /events (SSE)
  사람   GET /users, POST /users, GET·PUT /users/{id}/profile, GET /users/{id}/past-inputs?before=날짜
  하루   GET /days/{날짜} (입력·참여자·결과), PUT /days/{날짜}/inputs/{user}, POST /notes/parse
  식당   GET /restaurants, GET /menus, POST /restaurants/{id}/menus,
         PUT /restaurants/{id}/closed-weekdays, POST /restaurants/{id}/closures (그날 휴무 제보)
  별점   GET /feedback/pending?user=, POST /feedback
"""
import asyncio
import json
import secrets
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from lunch import worker
from lunch.daily import participants, today
from lunch.storage.db import (add_menu_item, closed_on, connect, daily_inputs, init_db, list_negotiations, load_negotiation,
                              load_profile, menus_by_restaurant, negotiation_on, past_inputs, pending_feedback,
                              report_closure, save_daily_input, save_feedback, save_profile, seed,
                              set_closed_weekdays)

FINAL = ("agreed", "decided", "failed")


class NegotiationIn(BaseModel):
    users: list[str] | None = None   # 없으면 그날 참여자 전원
    date: str | None = None          # 없으면 오늘
    force: bool = False              # 그날 이미 결과가 있어도 다시


class ProfileIn(BaseModel):
    name: str
    negotiation_style: str
    hard_constraints: dict
    preferences: dict
    private: dict = {}


class NoteIn(BaseModel):
    note: str


class MenuIn(BaseModel):
    name: str
    price: int | None = None
    user_id: str | None = None


class WeekdaysIn(BaseModel):
    weekdays: list[int]  # 0=월 ~ 6=일


class ClosureIn(BaseModel):
    date: str | None = None  # 없으면 오늘
    user_id: str | None = None


class FeedbackIn(BaseModel):
    negotiation_id: int
    user_id: str
    satisfaction: int
    menu_item_id: int | None = None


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


def detail(conn, nid: int) -> dict:
    """협상 하나를 화면에 그릴 모든 것. 예측 키 (사람, 식당)는 JSON에 못 담아 [사람, 식당, 점수] 목록으로 보낸다."""
    negotiation(conn, nid)  # 없으면 404
    data = load_negotiation(conn, nid)
    return data | {"messages": [dict(r) for r in data["messages"]],
                   "predictions": [[u, r, s] for (u, r), s in data["predictions"].items()]}


def create_app() -> FastAPI:
    app = FastAPI(title="lunch api")
    conn = connect()
    init_db(conn)
    seed(conn)  # 식당이 비어 있으면 data/restaurants.json을 넣는다
    conn.close()

    @contextmanager
    def db():
        conn = connect()  # 요청마다 연다 (연결 하나를 여러 요청 스레드가 같이 쓰지 않게)
        try:
            yield conn
        finally:
            conn.close()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # ---------- 협상 ----------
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

    @app.get("/negotiations")
    def list_all(limit: int = 50):
        with db() as conn:
            return [dict(r) for r in list_negotiations(conn, limit)]

    @app.get("/negotiations/{nid}")
    def get(nid: int):
        with db() as conn:
            return negotiation(conn, nid)

    @app.get("/negotiations/{nid}/detail")
    def get_detail(nid: int):
        with db() as conn:
            return detail(conn, nid)

    @app.get("/negotiations/{nid}/messages")
    def get_messages(nid: int, after: int = 0):
        with db() as conn:
            return {"negotiation": negotiation(conn, nid), "messages": messages(conn, nid, after)}

    @app.get("/negotiations/{nid}/events")
    async def events(nid: int, poll: float = 1.0):
        async def stream():
            sent = 0
            while True:
                with db() as conn:
                    neg, new = negotiation(conn, nid), messages(conn, nid, sent)
                for m in new:
                    yield f"event: message\ndata: {json.dumps(m, ensure_ascii=False)}\n\n"
                sent += len(new)
                if neg["status"] in FINAL:
                    yield f"event: done\ndata: {json.dumps(neg, ensure_ascii=False)}\n\n"
                    return
                await asyncio.sleep(poll)
        return StreamingResponse(stream(), media_type="text/event-stream")

    # ---------- 사람 ----------
    @app.get("/users")
    def users():
        with db() as conn:
            return [dict(r) for r in conn.execute("SELECT id, name FROM users ORDER BY name")]

    @app.post("/users")
    def create_user(p: ProfileIn):
        uid = f"u_{secrets.token_hex(4)}"
        with db() as conn:
            save_profile(conn, uid, p.name, p.negotiation_style, p.hard_constraints, p.preferences, p.private)
        return {"id": uid}

    @app.get("/users/{uid}/profile")
    def get_profile(uid: str):
        with db() as conn:
            if (p := load_profile(conn, uid)) is None:
                raise HTTPException(404, "없는 프로필이에요")
            return p

    @app.put("/users/{uid}/profile")
    def put_profile(uid: str, p: ProfileIn):
        with db() as conn:
            save_profile(conn, uid, p.name, p.negotiation_style, p.hard_constraints, p.preferences, p.private)
        return {"id": uid}

    @app.get("/users/{uid}/past-inputs")
    def get_past_inputs(uid: str, before: str):
        with db() as conn:
            return past_inputs(conn, uid, before)

    # ---------- 하루 ----------
    @app.get("/days/{day}")
    def get_day(day: str):
        with db() as conn:
            done = negotiation_on(conn, day)
            return {"inputs": daily_inputs(conn, day), "participants": participants(conn, day)[0],
                    "negotiation_id": done["id"] if done else None}

    @app.put("/days/{day}/inputs/{uid}")
    def put_input(day: str, uid: str, answers: dict):
        with db() as conn:
            save_daily_input(conn, day, uid, answers)
        return {"saved": True}

    @app.post("/notes/parse")
    def parse(n: NoteIn):
        from lunch.note import parse_note
        try:
            parsed, usage = parse_note(n.note)
        except Exception as e:  # LLM 실패: 화면은 글을 그대로 전달한다고 알린다
            raise HTTPException(502, f"한마디를 해석하지 못했어요: {e}")
        return {"parsed": parsed, "usage": usage}

    # ---------- 식당·메뉴 ----------
    @app.get("/restaurants")
    def restaurants():
        with db() as conn:
            closed = closed_on(conn, today())
            return [dict(r, tags=json.loads(r["tags"]), closed_weekdays=json.loads(r["closed_weekdays"]),
                         closed_today=r["id"] in closed) for r in conn.execute(
                "SELECT id, name, category, walk_min, tags, is_active, closed_weekdays FROM restaurants "
                "ORDER BY walk_min, name")]

    @app.get("/menus")
    def menus():
        with db() as conn:
            return menus_by_restaurant(conn)

    @app.post("/restaurants/{rid}/menus")
    def add_menu(rid: str, m: MenuIn):
        with db() as conn:
            try:
                return {"id": add_menu_item(conn, rid, m.name, m.price, m.user_id)}
            except ValueError as e:
                raise HTTPException(422, str(e))

    @app.put("/restaurants/{rid}/closed-weekdays")
    def put_closed_weekdays(rid: str, w: WeekdaysIn):
        with db() as conn:
            try:
                set_closed_weekdays(conn, rid, w.weekdays)
            except ValueError as e:
                raise HTTPException(422, str(e))
        return {"saved": True}

    @app.post("/restaurants/{rid}/closures")
    def post_closure(rid: str, c: ClosureIn):
        import psycopg
        with db() as conn:
            try:
                report_closure(conn, rid, c.date or today(), c.user_id)
            except ValueError as e:
                raise HTTPException(422, str(e))
            except psycopg.errors.ForeignKeyViolation:
                raise HTTPException(404, "없는 식당이나 사람이에요")
        return {"saved": True}

    # ---------- 별점 ----------
    @app.get("/feedback/pending")
    def get_pending(user: str | None = None):
        with db() as conn:
            return [p for p in pending_feedback(conn) if user is None or user in p["users"]]

    @app.post("/feedback")
    def post_feedback(f: FeedbackIn):
        if not 1 <= f.satisfaction <= 5:
            raise HTTPException(422, "별점은 1~5예요")
        with db() as conn:
            save_feedback(conn, f.negotiation_id, f.user_id, f.satisfaction, menu_item_id=f.menu_item_id)
        return {"saved": True}

    return app
