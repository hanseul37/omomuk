import os

import pytest
from fastapi.testclient import TestClient

from server import worker
from server.storage.db import connect, save_daily_input, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]
PROFILE = {"name": "하늘", "negotiation_style": "negotiator", "hard_constraints": {}, "preferences": {"character": "모험가"}}


@pytest.fixture
def db(database, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("AUTH_DEV", "1")  # 카카오 없이 로그인 (/auth/dev-login)
    conn = connect()
    seed(conn)
    conn.close()
    return database


def client(as_user: str | None = "u_sua", kakao_id: str | None = None) -> TestClient:
    """as_user로 로그인한 화면. 샘플 팀원은 카카오와 연결돼 있지 않아 테스트용 회원 번호를 붙인다."""
    from server.api import create_app
    c = TestClient(create_app())
    if as_user:
        kakao_id = kakao_id or f"dev:{as_user}"
        conn = connect()
        with conn:
            conn.execute("UPDATE users SET kakao_id = ? WHERE id = ?", (kakao_id, as_user))
        conn.close()
    if kakao_id:
        assert c.post("/auth/dev-login", json={"kakao_id": kakao_id}).json()["ok"]
    return c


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
    assert c.get(f"/negotiations/{nid}/events", params={"poll": 0}).status_code == 422  # 쉬지 않고 DB를 읽지 않게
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


def test_screen_endpoints(db, inline_queue):
    """화면이 쓰는 읽기·쓰기가 모두 API로 된다 (화면은 DB를 모른다)."""
    c = client()
    assert {"u_sua", "u_minho"} <= {u["id"] for u in c.get("/users").json()}
    me = c.get("/me").json()
    assert me["user"]["id"] == "u_sua" and me["team"]["invite_code"]
    assert c.get("/me/profile").json()["name"] == "수아"

    assert c.put("/days/2026-10-30/inputs/me", json={"kinds": ["면"]}).json()["saved"]
    day = c.get("/days/2026-10-30").json()
    assert day["inputs"]["u_sua"] == {"kinds": ["면"]} and "u_sua" in day["participants"] and not day["negotiation_id"]
    for bad in ({"avoid": ["피자"]}, {"kinds_level": "x"}, {"walk": ["5분"]}, {"note": 123}):  # 협상에서 KeyError를 내던 값
        assert c.put("/days/2026-10-30/inputs/me", json=bad).status_code == 422, bad
    assert c.get("/days/2026-10-30").json()["inputs"]["u_sua"] == {"kinds": ["면"]}
    assert c.get("/me/past-inputs", params={"before": "2026-10-31"}).json() == [{"kinds": ["면"]}]
    assert c.post("/notes/parse", json={"note": "국물 땡겨요"}).json()["parsed"] == {"kinds": ["국물"]}

    rid = c.get("/restaurants").json()[0]["id"]
    mid = c.post(f"/restaurants/{rid}/menus", json={"name": "우동", "price": 9000}).json()["id"]
    assert any(m["id"] == mid and "created_by" not in m for m in c.get("/menus").json()[rid])  # 올린 사람은 안 보냄
    assert connect().execute("SELECT created_by FROM menu_items WHERE id = ?", (mid,)).fetchone()[0] == "u_sua"
    assert c.post(f"/restaurants/{rid}/menus", json={"name": " "}).status_code == 422

    nid = c.get(f"/jobs/{c.post('/negotiations', json={'date': '2026-10-30'}).json()['job_id']}").json()[
        "negotiation_id"]
    full = c.get(f"/negotiations/{nid}/detail").json()
    assert full["messages"][0]["raw"] and full["candidates"] and len(full["predictions"][0]) == 3
    assert c.get("/negotiations").json()[0]["id"] == nid
    assert c.post("/feedback", json={"negotiation_id": nid, "satisfaction": 6}).status_code == 422
    other = next(r["id"] for r in c.get("/restaurants").json() if r["id"] != full["negotiation"]["result_restaurant_id"])
    other_menu = c.post(f"/restaurants/{other}/menus", json={"name": "다른 집 메뉴"}).json()["id"]
    assert c.post("/feedback", json={"negotiation_id": nid, "satisfaction": 4, "menu_item_id": other_menu}).status_code == 422
    assert c.post("/feedback", json={"negotiation_id": nid, "satisfaction": 4}).json()["saved"]


def test_login_required_and_private_data_is_mine_only(db):
    anon = client(as_user=None)
    assert anon.get("/me").status_code == 401 and anon.get("/users").status_code == 401
    assert anon.get("/meta").status_code == 200  # 질문 목록은 로그인 전에도 (로그인 화면)
    c = client()
    assert c.put("/me/profile", json=PROFILE | {"name": "수아", "private": {"note": "다이어트 중"}}).json()["id"] == "u_sua"
    other = client("u_minho")
    assert other.get("/me/profile").json()["name"] == "민호"  # 내 프로필만 볼 수 있다 (남의 비공개 메모 X)
    assert c.post("/auth/logout").json()["ok"] and c.get("/me").status_code == 401
    forged = TestClient(c.app)
    forged.cookies.set("lunch_session", "eyJrYWthb19pZCI6ImRldjp1X3N1YSJ9.0000")  # 서명이 틀린 쿠키
    assert forged.get("/me").status_code == 401


def test_team_creation_and_invite(db, monkeypatch):
    """새 팀: 회사 주소로 위치를 찾고 근처 식당 가져오기를 시작. 초대 링크로 새 사람·예전 프로필이 들어온다."""
    from server import teams
    monkeypatch.setattr(teams, "locate", lambda address: (127.12, 37.48))
    imported = []
    monkeypatch.setattr(worker, "enqueue_import", lambda team: imported.append(team) or "job-1")
    boss = client(as_user=None, kakao_id="kakao:1")
    assert boss.get("/me").json()["user"] is None and boss.get("/users").status_code == 403  # 아직 팀 없음
    made = boss.post("/teams", json={"name": "판교팀", "company": "어느회사", "address": "판교역로 1",
                                     "profile": PROFILE | {"name": "팀장"}}).json()
    team, code = made["team"]["id"], made["team"]["invite_code"]
    assert imported == [team] and made["job_id"] == "job-1"
    assert boss.post("/teams", json={"name": "또", "company": "또", "address": "또", "profile": PROFILE}).status_code == 409
    assert [u["name"] for u in boss.get("/users").json()] == ["팀장"]  # 기본 팀 사람은 안 보인다
    assert boss.get("/negotiations").json() == [] and boss.get("/restaurants").json() == []

    new = client(as_user=None, kakao_id="kakao:2")
    info = new.get(f"/invites/{code}").json()
    assert info == {"team": {k: info["team"][k] for k in ("id", "name", "company", "address")}}  # 팀원 목록·초대 코드는 안 보임
    assert info["team"]["name"] == "판교팀"
    assert new.post(f"/invites/{code}/join", json={"profile": PROFILE | {"name": "새팀원"}}).json()["user_id"]
    assert {u["name"] for u in boss.get("/users").json()} == {"팀장", "새팀원"}
    assert new.get("/invites/nope").status_code == 404

    # 초대 링크로는 늘 새 프로필: 아직 카카오와 연결되지 않은 예전 프로필(u_minho)을 가져갈 수 없다
    old = client(as_user=None, kakao_id="kakao:3")
    default_code = connect().execute("SELECT invite_code FROM teams WHERE id = 't_default'").fetchone()[0]
    assert old.post(f"/invites/{default_code}/join", json={"claim": "u_minho"}).status_code == 422
    uid = old.post(f"/invites/{default_code}/join", json={"profile": PROFILE | {"name": "민호"}}).json()["user_id"]
    assert uid != "u_minho" and old.get("/me/profile").json()["name"] == "민호"
    assert old.post(f"/invites/{default_code}/join", json={"profile": PROFILE}).status_code == 409  # 이미 팀이 있음


def test_team_settings(db, monkeypatch):
    """팀 이름·주소 고치기(주소가 바뀌면 식당 다시 가져오기), 초대 코드 새로 만들기, 팀 알림 웹훅."""
    from server import notify as notify_mod, teams
    monkeypatch.setattr(teams, "locate", lambda address: (127.0, 37.5))
    imported = []
    monkeypatch.setattr(worker, "enqueue_import", lambda team, relocate=False: imported.append((team, relocate)) or "job-2")
    c = client()
    before = c.get("/team").json()
    assert before["name"] == "우리 팀" and before["restaurants"] > 0 and before["notify"] is False
    assert c.put("/team", json={"name": "플랫폼팀", "company": "플래티어", "address": "판교역로 1"}).json()["job_id"] == "job-2"
    assert imported == [("t_default", True)] and c.get("/team").json()["name"] == "플랫폼팀"  # 주소가 바뀌면 식당 다시
    assert c.put("/team", json={"name": "플랫폼개발팀", "company": "플래티어", "address": "판교역로 1"}).json() == {"job_id": None}
    assert len(imported) == 1  # 주소가 그대로면 식당을 다시 가져오지 않는다
    assert c.put("/team", json={"name": " ", "company": "x", "address": "판교역로 1"}).status_code == 422

    old = before["invite_code"]
    new = c.post("/team/invite").json()["invite_code"]
    assert new != old and client(as_user=None, kakao_id="kakao:9").get(f"/invites/{old}").status_code == 404

    assert c.put("/team/notify", json={"url": "http://10.0.0.1/hook"}).status_code == 422  # Teams 웹훅만
    url = "https://prod-01.westus.logic.azure.com/workflows/abc"
    assert c.put("/team/notify", json={"url": url}).json()["notify"] is True
    team_info = c.get("/team").json()
    assert team_info["notify"] is True and url not in str(team_info)  # 주소는 다시 내보내지 않는다
    sent = []
    monkeypatch.setattr(notify_mod.httpx, "post", lambda u, json, timeout: sent.append(u) or type(
        "R", (), {"raise_for_status": lambda self: None})())
    assert c.post("/team/notify/test").json()["sent"] and sent == [url]
    assert c.put("/team/notify", json={"url": ""}).json()["notify"] is False


def test_leave_and_remove_member(db, inline_queue):
    """나가면 팀원 목록·오늘 참여자에서 빠지고 기록은 남는다. 그 카카오 계정은 다른 팀에 새로 들어갈 수 있다."""
    from tests.test_notify import add_team
    sua, minho = client(), client("u_minho")
    nid = sua.get(f"/jobs/{sua.post('/negotiations', json={'date': '2026-10-30'}).json()['job_id']}").json()["negotiation_id"]
    assert sua.delete("/team/members/u_sua").status_code == 422  # 나는 '팀 나가기'로
    code = sua.get("/team").json()["invite_code"]
    assert minho.delete("/team/members/u_jihoon").json()["removed"]  # 팀원 누구나 내보낼 수 있다
    assert sua.get("/team").json()["invite_code"] != code  # 내보낸 사람이 예전 링크로 다시 못 들어온다
    assert "u_jihoon" not in {u["id"] for u in sua.get("/users").json()}
    assert "u_jihoon" not in sua.get("/days/2026-11-02").json()["participants"]
    assert sua.post("/negotiations", json={"users": ["u_sua", "u_jihoon"]}).status_code == 403
    assert minho.delete("/team/members/u_jihoon").status_code == 404  # 이미 나감

    assert sua.post("/team/leave").json()["left"]
    assert sua.get("/me").json()["user"] is None and sua.get("/users").status_code == 403  # 이제 팀이 없다
    assert {u["id"] for u in minho.get("/users").json()} == {"u_minho"}
    conn = connect()
    assert conn.execute("SELECT 1 FROM negotiations WHERE id = ?", (nid,)).fetchone()  # 지난 협상 기록은 그대로
    assert conn.execute("SELECT left_at FROM users WHERE id = 'u_sua'").fetchone()[0]  # 지우지 않고 나간 시각만
    add_team(conn, "t_b")
    code = conn.execute("SELECT invite_code FROM teams WHERE id = 't_b'").fetchone()[0]
    conn.close()
    assert sua.post(f"/invites/{code}/join", json={"profile": PROFILE | {"name": "수아"}}).json()["user_id"]
    assert sua.get("/me").json()["team"]["id"] == "t_b"  # 나간 계정은 다른 팀에 들어갈 수 있다


def test_other_team_cannot_see_or_touch(db, inline_queue):
    from tests.test_notify import add_team
    conn = connect()
    add_team(conn, "t_b")
    conn.close()
    a = client()
    nid = a.get(f"/jobs/{a.post('/negotiations', json={'date': '2026-10-30'}).json()['job_id']}").json()["negotiation_id"]
    b = client("u_sua_t_b")
    assert b.get(f"/negotiations/{nid}").status_code == 404 and b.get(f"/negotiations/{nid}/detail").status_code == 404
    assert b.get(f"/negotiations/{nid}/events").status_code == 404 and b.get("/negotiations").json() == []
    assert b.post("/negotiations", json={"users": ["u_sua", "u_minho"]}).status_code == 403
    assert b.post("/feedback", json={"negotiation_id": nid, "satisfaction": 5}).status_code == 403
    assert not set(b.get("/days/2026-10-30").json()["inputs"]) & set(ALL)
    assert b.post("/restaurants/nope/menus", json={"name": "우동"}).status_code == 404
    assert b.get("/jobs/0").status_code == 404  # 다른 팀의 협상 작업 상태는 볼 수 없다


def test_kakao_callback_logs_in(db, monkeypatch):
    from server import auth
    monkeypatch.setenv("KAKAO_REST_API_KEY", "test-key")
    monkeypatch.setattr(auth, "kakao_account", lambda code: {"kakao_id": "kakao:42", "nickname": "맛집탐험가"})
    c = client(as_user=None)
    go = c.get("/auth/kakao/login", params={"next": "/?join=abc"}, follow_redirects=False)
    assert go.status_code == 307 and "kauth.kakao.com" in go.headers["location"]
    state = go.headers["location"].split("state=")[1]
    assert c.get("/auth/kakao/callback", params={"code": "x", "state": "wrong"}, follow_redirects=False).status_code == 400
    back = c.get("/auth/kakao/callback", params={"code": "x", "state": state}, follow_redirects=False)
    assert back.headers["location"] == "/?join=abc"  # 초대 링크로 돌아간다
    assert c.get("/me").json()["account"]["nickname"] == "맛집탐험가"
    assert auth.safe_next("https://evil.example") == "/" and auth.safe_next("//evil") == "/"  # 다른 사이트로 보내지 않는다


def test_regular_closed_day_is_not_a_candidate(db, inline_queue):
    from server.storage.db import closed_on
    c = client()
    first = c.get(f"/jobs/{c.post('/negotiations', json={'users': ALL, 'date': '2026-11-02'}).json()['job_id']}").json()
    rid = c.get(f"/negotiations/{first['negotiation_id']}/detail").json()["negotiation"]["result_restaurant_id"]
    assert c.put(f"/restaurants/{rid}/closed-weekdays", json={"weekdays": [1]}).json()["saved"]  # 매주 화요일
    conn = connect()
    assert closed_on(conn, "2026-11-03") == {rid} and closed_on(conn, "2026-11-04") == set()
    second = c.get(f"/jobs/{c.post('/negotiations', json={'users': ALL, 'date': '2026-11-03'}).json()['job_id']}").json()
    candidates = {r["restaurant_id"] for r in conn.execute(
        "SELECT restaurant_id FROM predictions WHERE negotiation_id = ?", (second["negotiation_id"],))}
    conn.close()
    assert candidates and rid not in candidates
    assert next(r for r in c.get("/restaurants").json() if r["id"] == rid)["closed_weekdays"] == [1]
    assert c.put(f"/restaurants/{rid}/closed-weekdays", json={"weekdays": [9]}).status_code == 422
    assert c.put("/restaurants/nope/closed-weekdays", json={"weekdays": [1]}).status_code == 404


def test_meta_and_note_parsed_on_save(db):
    c = client()
    m = c.get("/meta").json()
    assert m["run_at"] and any(q["id"] == "kinds" for q in m["questions"]) and m["characters"][0]["desc"]
    r = c.put("/days/2026-11-09/inputs/me", params={"parse": 1}, json={"note": "국물 땡겨요", "tastes": []}).json()
    # mock은 선택지 단어만 골라낸다: 한마디가 '국물' 선택으로 들어가고, 이해한 내용을 돌려준다
    assert r["answers"]["kinds"] == ["국물"] and r["understood"] and r["warning"] is None
    assert "tastes" not in r["answers"]  # 빈 선택은 저장하지 않는다
    r = c.put("/days/2026-11-09/inputs/me", params={"parse": 1}, json={"note": "국물 땡겨요"}).json()
    assert r["understood"] is None and r["answers"]["note_parsed"] == {"kinds": ["국물"]}  # 같은 한마디는 다시 해석 안 함


def test_test_negotiation_is_kept_out_of_the_real_day(db, monkeypatch):
    import json
    from server.storage.db import negotiation_on, pending_feedback
    monkeypatch.setattr("rq.get_current_job", lambda: None)
    monkeypatch.setattr(worker, "notify", lambda *a, **k: None)
    nid = worker.negotiate(ALL, "2026-11-09", force=True)  # 화면의 테스트 협상
    conn = connect()
    ctx = json.loads(conn.execute("SELECT context FROM negotiations WHERE id = ?", (nid,)).fetchone()["context"])
    assert ctx["test"] is True and ctx["weekday"] == "Mon"  # 요일은 협상 날짜 기준
    assert negotiation_on(conn, "2026-11-09") is None  # 11시 협상을 막지 않는다
    assert all(p["id"] != nid for p in pending_feedback(conn))  # 별점을 묻지 않는다
    assert client().post("/feedback", json={"negotiation_id": nid, "satisfaction": 5}).status_code == 403  # 보내도 안 받는다
    assert not conn.execute("SELECT 1 FROM concessions WHERE negotiation_id = ?", (nid,)).fetchall()  # 양보 포인트 없음
    real = worker.negotiate(None, "2026-11-09")  # 11시 협상은 그대로 돈다
    assert real and negotiation_on(conn, "2026-11-09")["id"] == real
    conn.close()


def test_today_is_team_time():
    from datetime import datetime, timedelta, timezone
    from server.daily import today
    assert today() == datetime.now(timezone(timedelta(hours=9))).date().isoformat()
