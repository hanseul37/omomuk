"""팀 기록: 실제 협상만 세고(테스트 협상 제외), 배지·자주 간 식당·주별 별점·명대사를 낸다."""
from server.negotiation.engine import run_negotiation
from server.stats import pick_quote, team_stats, week_of
from server.storage.db import save_feedback
from tests.test_api import client, db  # noqa: F401 (db는 fixture)
from server.storage.db import connect

ALL = ["u_jihoon", "u_sua", "u_minho"]


def test_month_stats_count_only_real_negotiations(db):
    conn = connect()
    real = [run_negotiation(conn, ALL, context={"date": d}) for d in ("2026-11-02", "2026-11-03")]
    run_negotiation(conn, ALL, context={"date": "2026-11-04", "test": True})  # 테스트 협상은 세지 않는다
    run_negotiation(conn, ALL, context={"date": "2026-10-30"})  # 다른 달
    save_feedback(conn, real[0]["id"], "u_sua", 4)
    save_feedback(conn, real[1]["id"], "u_sua", 2)
    s = team_stats(conn, "t_default", "2026-11")
    assert s["negotiations"] == 2 and s["agreed"] + s["decided"] == 2
    assert sum(p["count"] for p in s["places"]) == 2
    assert s["weekly"] == [{"week": "2026-11-02", "avg": 3.0, "ratings": 2}]  # 팀 평균만 (사람별 별점은 비공개)
    assert {b["key"] for b in s["badges"]} >= {"wish"} and all(b["count"] > 0 for b in s["badges"])
    assert team_stats(conn, "t_default", "2026-12")["negotiations"] == 0

    q = pick_quote(conn, "t_default", week_of("2026-11-03"))  # mock: 가장 긴 발언
    assert q and q["agent"] in ALL and q["reason"]
    assert team_stats(conn, "t_default", "2026-11")["quote"]["reason"] == q["reason"]
    assert pick_quote(conn, "t_default", "2026-12-07") is None  # 발언 없는 주

    c = client()
    assert c.get("/team/stats", params={"month": "2026-11"}).json()["negotiations"] == 2
    assert c.get("/team/stats", params={"month": "2026-1"}).status_code == 422


def test_persuader_names_come_from_persuaded_by():
    from server.stats import PERSUADER
    assert PERSUADER.findall("수아님: 우동 있음; 다 같이 보면 더 공평함 (가장 아쉬운 사람 3.3 → 3.7); 민호님: 다 같이 보면 가장 무난함") \
        == ["수아", "민호"]
