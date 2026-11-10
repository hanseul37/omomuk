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
    monkeypatch.setattr(worker, "notify", lambda to, title, lines=(), level="info": calls.append((to, title, lines)))
    monkeypatch.setattr("rq.get_current_job", lambda: None)
    users = ["u_jihoon", "u_sua", "u_minho"]
    worker.negotiate(users, "2026-10-30", force=True)
    (to, title, _), = calls
    assert to == "ops" and "테스트 협상" in title  # 테스트 협상은 팀이 아니라 운영 채널로
    calls.clear()
    worker.negotiate(users, "2026-10-31")
    (to, title, lines), = calls
    assert to == "team" and "2026-10-31 점심" in title and "라운드" in lines[0]
