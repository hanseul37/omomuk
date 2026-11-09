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
