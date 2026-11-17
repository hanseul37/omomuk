"""앱 API (FastAPI): 화면이 쓰는 모든 읽기·쓰기와 협상 등록. 화면은 DB를 모르고 이 API만 부른다.
협상 실행은 워커(worker.py)가 한다. 로그인은 카카오(auth.py), 데이터는 모두 로그인한 사람의 팀 안에서만 보인다.

  uv run lunch api            (기본 0.0.0.0:8700, docker compose에서는 api 컨테이너)
  로그인  GET /auth/kakao/login?next=, GET /auth/kakao/callback, POST /auth/logout, GET /me
  팀     POST /teams (만들기 + 근처 식당 가져오기), GET·PUT /team, POST /team/invite (새 초대 코드),
         PUT /team/notify (Teams 웹훅), POST /team/notify/test, GET·POST /invites/{코드}[/join]
  협상   POST /negotiations → {job_id}, GET /jobs/{job_id}, GET /negotiations, GET /negotiations/{id},
         GET /negotiations/{id}/detail (화면용 전체), /messages?after=N, /events (SSE),
         POST /negotiations/{id}/whisper (진행 중 내 에이전트에게 귓속말)
  사람   GET /users (우리 팀), GET·PUT /me/profile, GET /me/past-inputs?before=날짜
  하루   GET /days/{날짜} (입력·참여자·결과), PUT /days/{날짜}/inputs/me[?parse=1], POST /notes/parse
  화면   GET /meta (오늘 날짜·협상 시각·취향 질문·캐릭터: 화면이 Python 규칙을 다시 쓰지 않게)
  식당   GET /restaurants, GET /menus, POST /restaurants/{id}/menus,
         PUT /restaurants/{id}/closed-weekdays (정기 휴무 요일)
  별점   GET /feedback/pending, POST /feedback
"""
import asyncio
import json
import os
import secrets
from contextlib import contextmanager
from typing import Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from server import auth, teams, worker
from server.daily import participants, today
from server.kakao import KakaoError
from server.note import DayInput
from server.storage.db import (add_menu_item, add_whisper, closed_on, connect, daily_inputs, init_db, list_negotiations, load_negotiation,
                              load_profile, menus_by_restaurant, negotiation_on, past_inputs, pending_feedback,
                              save_daily_input, save_feedback, save_profile, seed, set_closed_weekdays,
                              team_restaurants)

FINAL = ("agreed", "decided", "failed")


class NegotiationIn(BaseModel):
    users: list[str] | None = None   # 없으면 그날 참여자 전원
    date: str | None = None          # 없으면 오늘
    force: bool = False              # 그날 이미 결과가 있어도 다시 (테스트 협상)


class ProfileIn(BaseModel):
    name: str
    negotiation_style: str
    hard_constraints: dict
    preferences: dict
    private: dict = {}


class TeamIn(BaseModel):
    name: str
    company: str
    address: str
    profile: ProfileIn   # 만드는 사람의 프로필


class TeamEditIn(BaseModel):
    name: str
    company: str
    address: str


class NotifyIn(BaseModel):
    url: str | None = None   # 비우면 알림 끔


class JoinIn(BaseModel):
    profile: ProfileIn  # 초대 링크로 들어오면 늘 새 프로필 (남의 예전 프로필을 가져갈 수 없게)


class DevLoginIn(BaseModel):
    kakao_id: str
    nickname: str = "개발용"


class NoteIn(BaseModel):
    note: str


class MenuIn(BaseModel):
    name: str
    price: int | None = None


class WeekdaysIn(BaseModel):
    weekdays: list[int]  # 0=월 ~ 6=일


class WhisperIn(BaseModel):
    kind: Literal["concede", "hold", "text"]
    text: str | None = Field(None, max_length=100)


class FeedbackIn(BaseModel):
    negotiation_id: int
    satisfaction: int
    menu_item_id: int | None = None


def negotiation(conn, nid: int, team: str) -> dict:
    """협상 요약. 다른 팀 협상은 없는 것처럼 404."""
    row = conn.execute("SELECT n.id, n.status, n.rounds, n.result_restaurant_id, r.name AS restaurant "
                       "FROM negotiations n LEFT JOIN restaurants r ON r.id = n.result_restaurant_id "
                       "WHERE n.id = ? AND n.team_id = ?", (nid, team)).fetchone()
    if row is None:
        raise HTTPException(404, "없는 협상이에요")
    return dict(row)


def messages(conn, nid: int, after: int = 0) -> list[dict]:
    rows = conn.execute("SELECT raw FROM messages WHERE negotiation_id = ? ORDER BY id", (nid,)).fetchall()
    return [json.loads(r["raw"]) for r in rows[after:]]


def detail(conn, nid: int, team: str, me: str | None = None) -> dict:
    """협상 하나를 화면에 그릴 모든 것. 예측 키 (사람, 식당)는 JSON에 못 담아 [사람, 식당, 점수] 목록으로 보낸다.
    귓속말은 누가 어느 라운드에 했는지만 모두에게 보이고, 내용은 보낸 사람에게만 보낸다."""
    negotiation(conn, nid, team)  # 없거나 다른 팀이면 404
    data = load_negotiation(conn, nid)
    whispers = [{"user_id": r["user_id"], "kind": r["kind"], "round": r["used_round"],
                 "text": r["text"] if r["user_id"] == me else None}
                for r in conn.execute("SELECT user_id, kind, text, used_round FROM whispers WHERE negotiation_id = ? "
                                      "ORDER BY id", (nid,))]
    return data | {"messages": [dict(r) for r in data["messages"]],
                   "predictions": [[u, r, s] for (u, r), s in data["predictions"].items()], "whispers": whispers}


def public_team(t: dict, invite: bool = False) -> dict:
    keys = ("id", "name", "company", "address") + (("invite_code",) if invite else ())
    return {k: t[k] for k in keys}


def create_app() -> FastAPI:
    app = FastAPI(title="lunch api")
    conn = connect()
    init_db(conn)
    seed(conn)  # 기본 팀에 식당이 비어 있으면 data/restaurants.json을 넣는다
    conn.close()
    dev_login = os.environ.get("AUTH_DEV") == "1"  # 끝-끝 테스트·로컬 개발: 카카오 없이 로그인 (운영에서 켜지 않는다)
    secure = auth.public_url().startswith("https://")

    @contextmanager
    def db():
        conn = connect()  # 요청마다 연다 (연결 하나를 여러 요청 스레드가 같이 쓰지 않게)
        try:
            yield conn
        finally:
            conn.close()

    def account(request: Request) -> dict:
        """로그인한 카카오 계정. 없으면 401."""
        if (a := auth.unsign(request.cookies.get(auth.SESSION_COOKIE))) is None:
            raise HTTPException(401, "로그인이 필요해요")
        return a

    def member(a: dict = Depends(account)) -> dict:
        """로그인한 사람의 팀원 정보 {id, name, team_id}. 아직 팀이 없으면 403."""
        with db() as conn:
            row = conn.execute("SELECT id, name, team_id FROM users WHERE kakao_id = ?", (a["kakao_id"],)).fetchone()
        if row is None:
            raise HTTPException(403, "아직 팀이 없어요. 팀을 만들거나 초대 링크로 들어와 주세요")
        return dict(row)

    def login(resp, a: dict):
        resp.set_cookie(auth.SESSION_COOKIE, auth.sign({"kakao_id": a["kakao_id"], "nickname": a["nickname"]}),
                        max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=secure, path="/")
        return resp

    def own_restaurant(conn, rid: str, team: str) -> None:
        if not team_restaurants(conn, team, ids=[rid]):
            raise HTTPException(404, "우리 팀 식당 목록에 없는 식당이에요")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/meta")
    def meta():
        from server.daily import RUN_AT
        from server.preferences import (CHARACTER_STYLE, CHARACTERS, DEFAULT_CHARACTER, NOTE_LABEL, POLARIZING,
                                       QUESTIONS)
        return {"today": today(), "run_at": RUN_AT, "questions": QUESTIONS, "note_label": NOTE_LABEL,
                "polarizing": POLARIZING, "default_character": DEFAULT_CHARACTER, "dev_login": dev_login,
                "characters": [{"name": c, "style": CHARACTER_STYLE[c], "desc": d} for c, d in CHARACTERS.items()]}

    # ---------- 로그인 ----------
    @app.get("/auth/kakao/login")
    def kakao_login(next: str = "/"):
        try:
            state = secrets.token_urlsafe(16)
            resp = RedirectResponse(auth.authorize_url(state))
        except auth.AuthError as e:
            raise HTTPException(503, str(e))
        # 콜백에서 같은 브라우저가 시작한 로그인인지 확인한다 (CSRF). 돌아갈 곳도 같이 서명해 둔다
        resp.set_cookie(auth.STATE_COOKIE, auth.sign({"state": state, "next": auth.safe_next(next)}, days=1 / 144),
                        max_age=600, httponly=True, samesite="lax", secure=secure, path="/")
        return resp

    @app.get("/auth/kakao/callback")
    def kakao_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
        saved = auth.unsign(request.cookies.get(auth.STATE_COOKIE))
        if error or not code:
            return RedirectResponse(f"/?login_error={error or 'cancelled'}")
        if not saved or not state or not secrets.compare_digest(saved["state"], state):
            raise HTTPException(400, "로그인 요청이 만료됐거나 맞지 않아요. 다시 시도해 주세요")
        try:
            a = auth.kakao_account(code)
        except auth.AuthError as e:
            raise HTTPException(502, str(e))
        resp = login(RedirectResponse(saved["next"]), a)
        resp.delete_cookie(auth.STATE_COOKIE, path="/")
        return resp

    @app.post("/auth/dev-login")
    def dev(req: DevLoginIn):
        if not dev_login:
            raise HTTPException(404, "Not Found")
        from fastapi.responses import JSONResponse
        return login(JSONResponse({"ok": True}), {"kakao_id": req.kakao_id, "nickname": req.nickname})

    @app.post("/auth/logout")
    def logout():
        from fastapi.responses import JSONResponse
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(auth.SESSION_COOKIE, path="/")
        return resp

    @app.get("/me")
    def me(a: dict = Depends(account)):
        with db() as conn:
            row = conn.execute("SELECT id, name, team_id FROM users WHERE kakao_id = ?", (a["kakao_id"],)).fetchone()
            team = teams.get_team(conn, row["team_id"]) if row else None
        return {"account": {"nickname": a["nickname"]}, "user": dict(row) if row else None,
                "team": public_team(team, invite=True) if team else None}

    # ---------- 팀 ----------
    def new_member(conn, kakao_id: str, team: str, p: ProfileIn) -> str:
        uid = f"u_{secrets.token_hex(4)}"
        save_profile(conn, uid, p.name, p.negotiation_style, p.hard_constraints, p.preferences, p.private,
                     team=team, kakao_id=kakao_id)
        return uid

    def no_team_yet(conn, a: dict) -> None:
        if conn.execute("SELECT 1 FROM users WHERE kakao_id = ?", (a["kakao_id"],)).fetchone():
            raise HTTPException(409, "이미 팀이 있어요")

    @app.post("/teams")
    def create_team(t: TeamIn, a: dict = Depends(account)):
        """팀을 만들고 만든 사람을 첫 팀원으로. 회사 주소로 위치를 찾고, 근처 식당은 워커가 가져온다."""
        try:
            origin = teams.locate(t.address)
        except KakaoError as e:
            raise HTTPException(422, f"회사 주소를 찾지 못했어요: {e}")
        with db() as conn:
            no_team_yet(conn, a)
            try:
                team = teams.create_team(conn, t.name, t.company, t.address, origin)
            except ValueError as e:
                raise HTTPException(422, str(e))
            try:
                uid = new_member(conn, a["kakao_id"], team["id"], t.profile)
            except Exception:  # 두 탭에서 동시에 만들면 카카오 계정이 겹친다: 빈 팀을 남기지 않는다
                with conn:
                    conn.execute("DELETE FROM teams WHERE id = ?", (team["id"],))
                raise HTTPException(409, "이미 팀이 있어요")
        try:
            job = worker.enqueue_import(team["id"])
        except Exception as e:  # 팀은 만들어졌다. 식당은 다음 주 동기화나 다시 시도로 채운다
            raise HTTPException(503, f"팀은 만들었지만 근처 식당 가져오기를 시작하지 못했어요: {e}")
        return {"team": public_team(team, invite=True), "user_id": uid, "job_id": job}

    @app.get("/team")
    def my_team(m: dict = Depends(member)):
        """팀 설정 화면. 알림 웹훅 주소는 돌려주지 않는다 (등록했는지만)."""
        with db() as conn:
            t = teams.get_team(conn, m["team_id"])
            n = conn.execute("SELECT COUNT(*) FROM team_restaurants WHERE team_id = ? AND is_active = 1",
                             (m["team_id"],)).fetchone()[0]
        return public_team(t, invite=True) | {"restaurants": n, "notify": bool(teams.notify_url(m["team_id"]))}

    @app.put("/team")
    def edit_team(t: TeamEditIn, m: dict = Depends(member)):
        """팀 이름·회사·주소. 주소가 바뀌면 위치를 다시 찾고 근처 식당을 다시 가져온다 (job_id)."""
        with db() as conn:
            old = teams.get_team(conn, m["team_id"])
        moved = " ".join(t.address.split()) != old["address"]
        try:
            origin = teams.locate(t.address) if moved else None
        except KakaoError as e:
            raise HTTPException(422, f"회사 주소를 찾지 못했어요: {e}")
        with db() as conn:
            try:
                teams.update_team(conn, m["team_id"], t.name, t.company, t.address, origin)
            except ValueError as e:
                raise HTTPException(422, str(e))
        if not moved:
            return {"job_id": None}
        try:
            return {"job_id": worker.enqueue_import(m["team_id"], relocate=True)}
        except Exception as e:
            raise HTTPException(503, f"주소는 바꿨지만 근처 식당 다시 가져오기를 시작하지 못했어요: {e}")

    @app.post("/team/leave")
    def leave(m: dict = Depends(member)):
        """팀 나가기: 내 카카오 계정 연결을 풀어 다른 팀에 새로 들어갈 수 있게 한다. 지난 기록은 남는다."""
        with db() as conn:
            teams.leave(conn, m["team_id"], m["id"])
        return {"left": True}

    @app.delete("/team/members/{uid}")
    def remove_member(uid: str, m: dict = Depends(member)):
        """팀원 내보내기 (팀원 누구나, 나 자신은 '팀 나가기'로)."""
        if uid == m["id"]:
            raise HTTPException(422, "나는 '팀 나가기'로 나가 주세요")
        with db() as conn:
            if not teams.leave(conn, m["team_id"], uid):
                raise HTTPException(404, "우리 팀 팀원이 아니에요")
            teams.new_invite(conn, m["team_id"])  # 내보낸 사람이 예전 초대 링크로 바로 다시 들어오지 못하게
        return {"removed": True}

    @app.get("/team/stats")
    def get_stats(month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"), m: dict = Depends(member)):
        """팀 기록: 그 달(기본 이번 달)의 배지·자주 간 식당·정한 방식·주별 팀 평균 별점·최근 명대사."""
        from server.stats import team_stats
        with db() as conn:
            return team_stats(conn, m["team_id"], month or today()[:7])

    @app.post("/team/invite")
    def renew_invite(m: dict = Depends(member)):
        with db() as conn:
            return {"invite_code": teams.new_invite(conn, m["team_id"])}

    @app.put("/team/notify")
    def put_notify(n: NotifyIn, m: dict = Depends(member)):
        with db() as conn:
            try:
                teams.set_notify_url(conn, m["team_id"], n.url)
            except ValueError as e:
                raise HTTPException(422, str(e))
        return {"notify": bool(teams.notify_url(m["team_id"]))}  # 기본 팀은 .env 주소가 남아 있으면 계속 켜짐

    @app.post("/team/notify/test")
    def test_notify(m: dict = Depends(member)):
        from server.notify import notify
        with db() as conn:
            name = teams.get_team(conn, m["team_id"])["name"]
        if not notify("team", f"🍱 {name} 알림 시험", [f"{m['name']}님이 팀 설정에서 보낸 시험 알림이에요."], team=m["team_id"]):
            raise HTTPException(502, "알림을 보내지 못했어요. 웹훅 주소와 Teams Workflows 설정을 확인해 주세요")
        return {"sent": True}

    @app.get("/invites/{code}")
    def invite(code: str, a: dict = Depends(account)):
        """초대 링크로 들어온 사람에게 보여 줄 팀 이름·회사·주소."""
        with db() as conn:
            if (t := teams.by_invite(conn, code)) is None:
                raise HTTPException(404, "초대 링크가 맞지 않아요")
        return {"team": public_team(t)}

    @app.post("/invites/{code}/join")
    def join(code: str, j: JoinIn, a: dict = Depends(account)):
        with db() as conn:
            if (t := teams.by_invite(conn, code)) is None:
                raise HTTPException(404, "초대 링크가 맞지 않아요")
            no_team_yet(conn, a)  # 이미 팀이 있는 계정은 로그인만으로 자기 프로필로 들어간다
            try:
                return {"user_id": new_member(conn, a["kakao_id"], t["id"], j.profile)}
            except psycopg.errors.UniqueViolation:  # 두 탭에서 동시에 들어오면 카카오 계정이 겹친다
                raise HTTPException(409, "이미 팀이 있어요")

    # ---------- 협상 ----------
    @app.post("/negotiations")
    def create(req: NegotiationIn, m: dict = Depends(member)):
        if req.users:
            with db() as conn:
                ours = {r[0] for r in conn.execute("SELECT id FROM users WHERE team_id = ? AND left_at IS NULL", (m["team_id"],))}
            if not set(req.users) <= ours:
                raise HTTPException(403, "우리 팀 사람만 협상에 넣을 수 있어요")
        try:
            return {"job_id": worker.enqueue(req.users, req.date, req.force, team=m["team_id"])}
        except Exception as e:  # Redis가 꺼져 있으면 화면에 이유를 보여 준다
            raise HTTPException(503, f"협상 큐에 넣지 못했어요: {e}")

    @app.get("/jobs/{job_id}")
    def job(job_id: str, m: dict = Depends(member)):
        try:
            s = worker.job_status(job_id)
        except Exception as e:
            raise HTTPException(404, f"없는 작업이에요: {e}")
        if s.get("team") != m["team_id"]:  # 다른 팀 작업은 없는 것처럼
            raise HTTPException(404, "없는 작업이에요")
        return s

    @app.get("/negotiations")
    def list_all(limit: int = 50, m: dict = Depends(member)):
        with db() as conn:
            return [dict(r) for r in list_negotiations(conn, m["team_id"], limit)]

    @app.get("/negotiations/{nid}")
    def get(nid: int, m: dict = Depends(member)):
        with db() as conn:
            return negotiation(conn, nid, m["team_id"])

    @app.get("/negotiations/{nid}/detail")
    def get_detail(nid: int, m: dict = Depends(member)):
        with db() as conn:
            return detail(conn, nid, m["team_id"], m["id"])

    @app.post("/negotiations/{nid}/whisper")
    def whisper(nid: int, w: WhisperIn, m: dict = Depends(member)):
        """진행 중인 협상에서 내 에이전트에게 귓속말. 다음 내 차례에 한 번 반영한다 (협상은 기다리지 않는다)."""
        text = (w.text or "").strip() or None
        if w.kind == "text" and not text:
            raise HTTPException(422, "귓속말 내용을 적어 주세요")
        with db() as conn:
            neg = negotiation(conn, nid, m["team_id"])  # 없거나 다른 팀이면 404
            row = conn.execute("SELECT participants FROM negotiations WHERE id = ?", (nid,)).fetchone()
            if m["id"] not in json.loads(row[0]):
                raise HTTPException(403, "내가 참여한 협상에만 귓속말할 수 있어요")
            if neg["status"] != "running":
                raise HTTPException(409, "이미 끝난 협상이에요")
            add_whisper(conn, nid, m["id"], w.kind, text if w.kind == "text" else None)
        return {"saved": True}

    @app.get("/negotiations/{nid}/messages")
    def get_messages(nid: int, after: int = 0, m: dict = Depends(member)):
        with db() as conn:
            return {"negotiation": negotiation(conn, nid, m["team_id"]), "messages": messages(conn, nid, after)}

    @app.get("/negotiations/{nid}/events")
    async def events(nid: int, poll: float = Query(1.0, ge=0.2, le=10), m: dict = Depends(member)):
        def read(sent: int):
            with db() as conn:
                return negotiation(conn, nid, m["team_id"]), messages(conn, nid, sent)

        await asyncio.to_thread(read, 0)  # 다른 팀 협상이면 404

        async def stream():
            sent = 0
            while True:
                neg, new = await asyncio.to_thread(read, sent)  # DB 읽기가 다른 요청을 막지 않게
                for msg in new:
                    yield f"event: message\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n"
                sent += len(new)
                if neg["status"] in FINAL:
                    yield f"event: done\ndata: {json.dumps(neg, ensure_ascii=False)}\n\n"
                    return
                await asyncio.sleep(poll)
        return StreamingResponse(stream(), media_type="text/event-stream")

    # ---------- 사람 ----------
    @app.get("/users")
    def users(m: dict = Depends(member)):
        with db() as conn:
            return [dict(r) for r in conn.execute("SELECT id, name FROM users WHERE team_id = ? AND left_at IS NULL ORDER BY name",
                                                  (m["team_id"],))]

    @app.get("/me/profile")
    def get_profile(m: dict = Depends(member)):
        """내 프로필만 (알레르기·비공개 메모가 들어 있어 다른 사람 것은 볼 수 없다)."""
        with db() as conn:
            if (p := load_profile(conn, m["id"])) is None:
                raise HTTPException(404, "없는 프로필이에요")
            return p

    @app.put("/me/profile")
    def put_profile(p: ProfileIn, m: dict = Depends(member)):
        with db() as conn:
            save_profile(conn, m["id"], p.name, p.negotiation_style, p.hard_constraints, p.preferences, p.private)
        return {"id": m["id"]}

    @app.get("/me/past-inputs")
    def get_past_inputs(before: str, m: dict = Depends(member)):
        with db() as conn:
            return past_inputs(conn, m["id"], before)

    # ---------- 하루 ----------
    @app.get("/days/{day}")
    def get_day(day: str, m: dict = Depends(member)):
        with db() as conn:
            done = negotiation_on(conn, day, m["team_id"])
            people = participants(conn, day, m["team_id"])[0]
            ours = {r[0] for r in conn.execute("SELECT id FROM users WHERE team_id = ? AND left_at IS NULL", (m["team_id"],))}
            running = conn.execute(  # 11시 협상이 도는 중이면 화면이 바로 실시간으로 보여 준다 (귓속말할 수 있게)
                "SELECT id FROM negotiations WHERE team_id = ? AND status = 'running' AND context::jsonb ->> 'date' = ? "
                "AND (context::jsonb ->> 'test') IS DISTINCT FROM 'true' ORDER BY id DESC LIMIT 1", (m["team_id"], day)).fetchone()
            return {"inputs": {u: a for u, a in daily_inputs(conn, day).items() if u in ours}, "participants": people,
                    "negotiation_id": done["id"] if done else None, "running_id": running["id"] if running else None}

    @app.put("/days/{day}/inputs/me")
    def put_input(day: str, body: DayInput, parse: bool = False, m: dict = Depends(member)):
        """parse=1이면 한마디(note)가 바뀌었을 때 LLM으로 해석해 선택에 합친다 (직접 고른 값이 우선).
        해석에 실패해도 저장은 한다: 글은 에이전트에게 그대로 간다."""
        from server.note import merge, parse_note
        from server.preferences import describe
        understood = warning = None
        answers = body.model_dump(exclude_defaults=True)
        uid = m["id"]
        with db() as conn:
            prev = daily_inputs(conn, day).get(uid, {})
            note = (answers.get("note") or "").strip()
            if parse and note and note == prev.get("note"):  # 같은 한마디면 다시 해석하지 않는다 (고친 선택을 지킨다)
                answers |= {k: prev[k] for k in ("note_parsed", "note_usage") if k in prev}
            elif parse and note:
                try:
                    parsed, usage = parse_note(note)
                except Exception as e:
                    warning = f"한마디를 해석하지 못했어요 ({e}). 글은 에이전트에게 그대로 전달돼요."
                else:
                    answers = merge(answers, parsed) | {"note_parsed": parsed, "note_usage": usage}
                    understood = describe(parsed) if parsed else ""
            answers = {k: v for k, v in answers.items() if v not in (None, "", [])}
            save_daily_input(conn, day, uid, answers)
        return {"saved": True, "answers": answers, "understood": understood, "warning": warning}

    @app.post("/notes/parse")
    def parse(n: NoteIn, m: dict = Depends(member)):
        from server.note import parse_note
        try:
            parsed, usage = parse_note(n.note)
        except Exception as e:  # LLM 실패: 화면은 글을 그대로 전달한다고 알린다
            raise HTTPException(502, f"한마디를 해석하지 못했어요: {e}")
        return {"parsed": parsed, "usage": usage}

    # ---------- 식당·메뉴 ----------
    @app.get("/restaurants")
    def restaurants(m: dict = Depends(member)):
        with db() as conn:
            closed = closed_on(conn, today())
            rows = sorted(team_restaurants(conn, m["team_id"]), key=lambda r: (r["walk_min"], r["name"]))
            return [{k: r[k] for k in ("id", "name", "category", "walk_min", "is_active")}
                    | {"tags": json.loads(r["tags"]), "closed_weekdays": json.loads(r["closed_weekdays"]),
                       "closed_today": r["id"] in closed} for r in rows]

    @app.get("/menus")
    def menus(m: dict = Depends(member)):
        with db() as conn:
            ours = {r["id"] for r in team_restaurants(conn, m["team_id"])}
            # 식당을 같이 쓰는 다른 팀이 올린 메뉴도 보이므로, 누가 올렸는지(created_by)는 빼고 보낸다
            return {rid: [{k: v for k, v in x.items() if k != "created_by"} for x in ms]
                    for rid, ms in menus_by_restaurant(conn).items() if rid in ours}

    @app.post("/restaurants/{rid}/menus")
    def add_menu(rid: str, menu: MenuIn, m: dict = Depends(member)):
        with db() as conn:
            own_restaurant(conn, rid, m["team_id"])
            try:
                return {"id": add_menu_item(conn, rid, menu.name, menu.price, m["id"])}
            except ValueError as e:
                raise HTTPException(422, str(e))

    @app.put("/restaurants/{rid}/closed-weekdays")
    def put_closed_weekdays(rid: str, w: WeekdaysIn, m: dict = Depends(member)):
        with db() as conn:
            own_restaurant(conn, rid, m["team_id"])
            try:
                set_closed_weekdays(conn, rid, w.weekdays)
            except ValueError as e:
                raise HTTPException(422, str(e))
        return {"saved": True}

    # ---------- 별점 ----------
    @app.get("/feedback/pending")
    def get_pending(m: dict = Depends(member)):
        with db() as conn:
            return [p for p in pending_feedback(conn, m["team_id"]) if m["id"] in p["users"]]

    @app.post("/feedback")
    def post_feedback(f: FeedbackIn, m: dict = Depends(member)):
        if not 1 <= f.satisfaction <= 5:
            raise HTTPException(422, "별점은 1~5예요")
        with db() as conn:
            row = conn.execute("SELECT participants, context, result_restaurant_id FROM negotiations WHERE id = ? AND team_id = ?",
                               (f.negotiation_id, m["team_id"])).fetchone()
            if row is None or m["id"] not in json.loads(row[0]):
                raise HTTPException(403, "내가 참여한 협상에만 별점을 남길 수 있어요")
            if json.loads(row[1] or "{}").get("test") or not row[2]:  # 테스트 협상 별점이 학습에 섞이지 않게
                raise HTTPException(403, "테스트 협상에는 별점을 남기지 않아요")
            if f.menu_item_id and not conn.execute("SELECT 1 FROM menu_items WHERE id = ? AND restaurant_id = ?",
                                                   (f.menu_item_id, row[2])).fetchone():
                raise HTTPException(422, "이 식당의 메뉴가 아니에요")
            save_feedback(conn, f.negotiation_id, m["id"], f.satisfaction, menu_item_id=f.menu_item_id)
        return {"saved": True}

    return app
