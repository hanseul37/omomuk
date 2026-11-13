import json

import httpx

from server import notify, worker


def test_card_is_teams_adaptive_card():
    c = notify.card("제목", ["한 줄"], level="error")
    att = c["attachments"][0]
    assert c["type"] == "message" and att["contentType"] == "application/vnd.microsoft.card.adaptive"
    body = att["content"]["body"]
    assert body[0]["text"] == "제목" and body[0]["color"] == "Attention" and body[1]["text"] == "한 줄"


def test_notify_posts_to_webhook_and_survives_failure(monkeypatch):
    sent = []

    def handler(request):
        sent.append(request.read())
        return httpx.Response(202 if len(sent) == 1 else 500)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert notify.notify("ops", "없음") is False  # 주소가 없으면 로그만
    monkeypatch.setenv("LUNCH_NOTIFY_OPS_URL", "https://example.invalid/hook")
    assert notify.notify("ops", "보냄", ["a"], client=client) is True and "보냄".encode() in sent[0]
    assert notify.notify("ops", "서버 오류", client=client) is False  # 알림이 실패해도 예외 없이 넘어간다


def watch_with(states):
    """상태가 차례로 바뀌는 작업을 10초 간격으로 지켜본다 (실제로 기다리지 않는다)."""
    now = [0.0]
    seq = iter(states)
    return lambda **kw: worker.watch("j", status=lambda _: {"status": next(seq)}, sleep=lambda s: now.__setitem__(0, now[0] + s),
                                     clock=lambda: now[0], start_wait=30, finish_wait=60, **kw)


def test_watch_fails_when_no_worker_picks_up_or_job_hangs():
    import pytest
    assert watch_with(["queued", "started", "finished"])()["status"] == "finished"
    assert watch_with(["queued", "failed"])()["status"] == "failed"  # 협상 실패는 워커가 이미 알린다
    with pytest.raises(RuntimeError, match="아무 워커도"):
        watch_with(["queued"] * 10)()  # 워커가 죽어 큐에 그대로
    with pytest.raises(RuntimeError, match="끝나지 않았어요"):
        watch_with(["started"] * 10)()  # 협상이 멈춤


def test_two_workers_run_one_real_negotiation_per_day(database, monkeypatch):
    """워커 둘이 같은 날 협상을 동시에 꺼내도 실제 협상은 하나, 나머지는 '이미 끝났어요'로 건너뛴다."""
    import threading
    from server.storage.db import connect, seed
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    monkeypatch.setattr(worker, "notify", lambda *a, **k: None)
    monkeypatch.setattr("rq.get_current_job", lambda: None)
    results = []  # 참여자를 안 주면 프로필이 있는 팀원 전원 (11시 협상과 같은 경로)
    threads = [threading.Thread(target=lambda: results.append(worker.negotiate(None, "2026-11-02"))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 2 and results.count(None) == 1
    assert conn.execute("SELECT COUNT(*) FROM negotiations").fetchone()[0] == 1


def add_team(conn, team: str, copy_from: str = "t_default") -> list[str]:
    """기본 팀의 식당·사람을 복사한 두 번째 팀. 사람 id는 팀 이름을 붙여 새로 만든다."""
    with conn:
        conn.execute("INSERT INTO teams (id, name, invite_code) VALUES (?, ?, ?)", (team, team, f"code-{team}"))
        conn.execute("INSERT INTO team_restaurants (team_id, restaurant_id, walk_min, is_active) "
                     "SELECT ?, restaurant_id, walk_min, is_active FROM team_restaurants WHERE team_id = ?", (team, copy_from))
        users = [r[0] for r in conn.execute("SELECT id FROM users WHERE team_id = ?", (copy_from,))]
        for u in users:
            conn.execute("INSERT INTO users (id, name, negotiation_style, team_id) SELECT ?, name, negotiation_style, ? "
                         "FROM users WHERE id = ?", (f"{u}_{team}", team, u))
            conn.execute("INSERT INTO profiles (user_id, hard_constraints, preferences, private) "
                         "SELECT ?, hard_constraints, preferences, private FROM profiles WHERE user_id = ?", (f"{u}_{team}", u))
    return [f"{u}_{team}" for u in users]


def test_each_team_gets_its_own_negotiation_on_the_same_day(database, monkeypatch):
    """두 번째 팀의 11시 협상이 첫 팀 결과를 보고 '이미 끝났어요'로 건너뛰지 않는다. 결과 알림은 기본 팀 채널로만."""
    from server.storage.db import connect, negotiation_on, seed
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    b_users = add_team(conn, "t_b")
    sent = []
    monkeypatch.setattr(worker, "notify", lambda to, title, lines=(), level="info", team=None: sent.append((to, team)))
    monkeypatch.setattr("rq.get_current_job", lambda: None)
    a = worker.negotiate(None, "2026-11-02", team="t_default")
    b = worker.negotiate(None, "2026-11-02", team="t_b")
    assert a and b and a != b
    assert negotiation_on(conn, "2026-11-02", "t_b")["id"] == b
    assert set(json.loads(conn.execute("SELECT participants FROM negotiations WHERE id = ?", (b,)).fetchone()[0])) == set(b_users)
    assert worker.negotiate(None, "2026-11-02", team="t_b") is None  # 그 팀 안에서는 여전히 하루 한 번
    assert sent == [("team", "t_default")] * 2 + [("team", "t_b")] * 2  # 팀마다 시작·결과


def test_negotiation_records_the_model_that_actually_scored(database, monkeypatch):
    """예측 서비스가 시작할 땐 lgbm이라 했지만 점수는 규칙 기반으로 대신 냈다면, 협상 기록도 규칙 기반이어야 한다."""
    from server.negotiation.engine import run_negotiation
    from server.predictor.rule_based import RuleBasedPredictor
    from server.storage.db import connect, seed
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)

    class FellBack(RuleBasedPredictor):
        version = "lgbm-real-v5"

        def predict(self, *a):
            self.version = "rule-v14"
            return super().predict(*a)
    res = run_negotiation(conn, ["u_jihoon", "u_sua", "u_minho"], predictor=FellBack(conn))
    row = conn.execute("SELECT predictor_version FROM negotiations WHERE id = ?", (res["id"],)).fetchone()
    assert row[0] == "rule-v14"
    assert {r[0] for r in conn.execute("SELECT model_version FROM predictions WHERE negotiation_id = ?", (res["id"],))} == {"rule-v14"}


def test_negotiation_result_goes_to_team_but_test_runs_do_not(database, monkeypatch):
    from server.storage.db import connect, seed
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    conn.close()
    calls = []
    monkeypatch.setattr(worker, "notify", lambda to, title, lines=(), level="info", team=None: calls.append((to, title, lines)))
    monkeypatch.setattr("rq.get_current_job", lambda: None)
    users = ["u_jihoon", "u_sua", "u_minho"]
    worker.negotiate(users, "2026-10-30", force=True)
    (to, title, _), = calls
    assert to == "ops" and "테스트 협상" in title  # 테스트 협상은 팀이 아니라 운영 채널로
    calls.clear()
    worker.negotiate(users, "2026-10-31")  # 사람을 골라 돌린 협상도 테스트: 팀 채널로 가지 않는다
    assert [to for to, *_ in calls] == ["ops"]
    calls.clear()
    worker.negotiate(None, "2026-10-31")  # 11시 협상: 팀 전체. 시작할 때 한 번(귓속말하러 오라고), 끝나고 결과
    (to0, start, _), (to, title, lines) = calls
    assert to0 == "team" and "협상 시작" in start
    assert to == "team" and "2026-10-31 점심" in title and "라운드" in lines[0]


def test_empty_teams_are_skipped_by_schedule(database):
    """팀원이 없는 팀(새 설치의 빈 기본 팀)은 11시 협상·주간 식당 동기화에서 빠진다 (주소가 없어 매주 실패하지 않게)."""
    from server.schedule import active_teams
    from server.storage.db import connect, seed
    conn = connect()
    seed(conn)
    conn.execute("INSERT INTO teams (id, name, invite_code) VALUES ('t_empty', '빈 팀', 'code-empty')")
    assert active_teams(conn) == ["t_default"]
