import os

import pytest
from fastapi.testclient import TestClient

from server import worker
from server.storage.db import connect, save_daily_input, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def db(database, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    conn.close()
    return database


def client():
    from server.api import create_app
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


def test_screen_endpoints(db, inline_queue):
    """화면이 쓰는 읽기·쓰기가 모두 API로 된다 (화면은 DB를 모른다)."""
    c = client()
    assert {"u_sua", "u_minho"} <= {u["id"] for u in c.get("/users").json()}
    uid = c.post("/users", json={"name": "하늘", "negotiation_style": "negotiator", "hard_constraints": {},
                                 "preferences": {"character": "모험가"}}).json()["id"]
    assert c.get(f"/users/{uid}/profile").json()["preferences"]["character"] == "모험가"
    assert c.get("/users/u_nobody/profile").status_code == 404

    assert c.put("/days/2026-10-30/inputs/u_sua", json={"kinds": ["면"]}).json()["saved"]
    day = c.get("/days/2026-10-30").json()
    assert day["inputs"]["u_sua"] == {"kinds": ["면"]} and "u_sua" in day["participants"] and not day["negotiation_id"]
    assert c.get("/users/u_sua/past-inputs", params={"before": "2026-10-31"}).json() == [{"kinds": ["면"]}]
    assert c.post("/notes/parse", json={"note": "국물 땡겨요"}).json()["parsed"] == {"kinds": ["국물"]}

    rid = c.get("/restaurants").json()[0]["id"]
    mid = c.post(f"/restaurants/{rid}/menus", json={"name": "우동", "price": 9000, "user_id": "u_sua"}).json()["id"]
    assert any(m["id"] == mid for m in c.get("/menus").json()[rid])
    assert c.post(f"/restaurants/{rid}/menus", json={"name": " "}).status_code == 422

    nid = c.get(f"/jobs/{c.post('/negotiations', json={'users': ALL, 'date': '2026-10-30'}).json()['job_id']}").json()[
        "negotiation_id"]
    full = c.get(f"/negotiations/{nid}/detail").json()
    assert full["messages"][0]["raw"] and full["candidates"] and len(full["predictions"][0]) == 3
    assert c.get("/negotiations").json()[0]["id"] == nid
    assert c.post("/feedback", json={"negotiation_id": nid, "user_id": "u_sua", "satisfaction": 6}).status_code == 422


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
    assert c.put("/restaurants/nope/closed-weekdays", json={"weekdays": [1]}).status_code == 422


def test_meta_and_note_parsed_on_save(db):
    c = client()
    m = c.get("/meta").json()
    assert m["run_at"] and any(q["id"] == "kinds" for q in m["questions"]) and m["characters"][0]["desc"]
    r = c.put("/days/2026-11-09/inputs/u_sua", params={"parse": 1}, json={"note": "국물 땡겨요", "tastes": []}).json()
    # mock은 선택지 단어만 골라낸다: 한마디가 '국물' 선택으로 들어가고, 이해한 내용을 돌려준다
    assert r["answers"]["kinds"] == ["국물"] and r["understood"] and r["warning"] is None
    assert "tastes" not in r["answers"]  # 빈 선택은 저장하지 않는다
    r = c.put("/days/2026-11-09/inputs/u_sua", params={"parse": 1}, json={"note": "국물 땡겨요"}).json()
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
    assert not conn.execute("SELECT 1 FROM concessions WHERE negotiation_id = ?", (nid,)).fetchall()  # 양보 포인트 없음
    real = worker.negotiate(None, "2026-11-09")  # 11시 협상은 그대로 돈다
    assert real and negotiation_on(conn, "2026-11-09")["id"] == real
    conn.close()


def test_today_is_team_time():
    from datetime import datetime, timedelta, timezone
    from server.daily import today
    assert today() == datetime.now(timezone(timedelta(hours=9))).date().isoformat()
