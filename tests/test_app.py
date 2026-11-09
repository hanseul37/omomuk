from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from lunch.daily import today
from lunch.storage.db import connect, daily_inputs, init_db, save_daily_input, seed

APP = str(Path(__file__).resolve().parents[1] / "src" / "lunch" / "ui" / "app.py")


@pytest.fixture
def conn(api_app, monkeypatch):
    """화면은 API만 부른다. 확인은 테스트가 DB를 직접 읽어서 한다."""
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    yield conn
    conn.close()


def app(user=None):
    at = AppTest.from_file(APP, default_timeout=30)
    if user:
        at.query_params["user"] = user
    return at.run()


def test_without_user_asks_who_and_picking_logs_in(conn):
    at = app()
    assert not at.exception
    assert any("누구세요?" in m.value for m in at.markdown)
    next(b for b in at.button if b.label.endswith("수아")).click().run()
    assert not at.exception and at.query_params["user"] == "u_sua"
    assert any("오늘 참여" in m.value for m in at.markdown)  # 홈: 참여자가 둘러앉은 탁자


def test_save_today_answers(conn):
    at = app("u_sua")
    assert not at.exception
    at.text_input[0].input("국물 땡겨요")
    next(b for b in at.button if b.label == "저장").click().run()
    assert not at.exception
    saved = daily_inputs(conn, today())["u_sua"]
    # mock은 선택지 단어만 골라낸다: 한마디가 '국물' 선택으로 반영되고, 이해한 내용을 보여 준다
    assert saved["note"] == "국물 땡겨요" and saved["kinds"] == ["국물"] and saved["note_parsed"] == {"kinds": ["국물"]}
    assert any("이렇게 이해했어요" in s.value for s in at.success)


def test_run_now_then_history_and_feedback(conn):
    for u in ["u_sua", "u_minho"]:
        save_daily_input(conn, today(), u, {"kinds": ["면"]})
    save_daily_input(conn, today(), "u_jihoon", {"skip": True})
    at = app("u_sua")
    run_now = next(b for b in at.button if b.label == "기다리지 않고 지금 협상하기")
    run_now.click().run()
    assert not at.exception and not at.error
    assert any("lunch-result" in m.value and "포메인" in m.value for m in at.markdown)
    chat = next(m.value for m in at.markdown if '<div class="nego-row' in m.value)  # 대화방: 발언마다 도장, 내 대리인은 오른쪽
    assert chat.count("nego-row") >= 2 and 'class="seal' in chat and "nego-row me" in chat
    assert any("테이블 현황" in m.value for m in at.markdown)
    assert next(s for s in at.selectbox if s.label == "협상").value  # 협상 기록에 방금 협상이 보인다
    assert any("토큰" in c.value for c in at.caption)


def test_create_profile(conn):
    at = app()
    next(b for b in at.button if b.label == "➕ 새 프로필 만들기").click().run()
    at.text_input[0].input("하늘")
    at.radio(key="polar_마라").set_value("싫어요")
    at.radio(key="polar_날것").set_value("좋아요")
    at.radio(key="profile_character").set_value("모험가")
    next(b for b in at.button if b.label == "저장").click().run()
    assert not at.exception
    row = conn.execute("SELECT id, negotiation_style FROM users WHERE name = '하늘'").fetchone()
    assert row and row["negotiation_style"] == "negotiator"
    assert at.query_params["user"] == row["id"]
    prof = conn.execute("SELECT hard_constraints, preferences FROM profiles WHERE user_id = ?", (row["id"],)).fetchone()
    assert "마라" in prof["hard_constraints"] and "날것" in prof["preferences"]  # 싫어요는 제외, 좋아요는 선호
    assert "모험가" in prof["preferences"]


def test_test_negotiation_button_runs_without_inputs(conn):
    at = app("u_sua")
    btn = next(b for b in at.button if b.label == "테스트 협상 돌리기")
    btn.click().run()
    assert not at.exception and not at.error
    assert conn.execute("SELECT COUNT(*) FROM negotiations WHERE status IN ('agreed', 'decided')").fetchone()[0] == 1



def test_quick_buttons(conn):
    from lunch.storage.db import save_daily_input as save
    save(conn, "2000-01-01", "u_sua", {"kinds": ["면"], "note": "옛날 메모"})
    at = app("u_sua")
    next(b for b in at.button if b.label == "🔁 어제처럼").click().run()
    assert daily_inputs(conn, today())["u_sua"] == {"kinds": ["면"]}  # 한마디는 옮기지 않는다
    next(b for b in at.button if b.label == "🙅 오늘 빠져요").click().run()
    assert daily_inputs(conn, today())["u_sua"] == {"skip": True}
    next(b for b in at.button if b.label == "다시 참여할게요").click().run()
    assert daily_inputs(conn, today())["u_sua"] == {}
    assert not at.exception


def test_bold_names_in_speech():
    from lunch.ui.components import bold_names
    c, n = {"x": {"name": "싸움의고수 문정법조타운점"}, "y": {"name": "담옥"}}, {"a": "수아", "mediator": "중재자"}
    out = bold_names("수아님, 싸움의고수보다 담옥이 <좋아요>", n, c)
    assert out == ('<b class="pp">수아님</b>, <b class="pl">싸움의고수</b>보다 <b class="pl">담옥</b>이 &lt;좋아요&gt;')


def test_time_left_and_day_label():
    from datetime import datetime
    from lunch.ui.components import KST, day_label, until_run
    at = lambda h, m: datetime(2026, 11, 9, h, m, tzinfo=KST)
    assert until_run("11:00", at(10, 22)) == "38분 남음"
    assert until_run("11:00", at(8, 30)) == "2시간 30분 남음"
    assert until_run("11:00", at(11, 5)) == "곧 시작해요"
    assert day_label("2026-11-09") == "11월 9일 월요일"


def test_rating_waits_until_after_lunch():
    from datetime import datetime
    from lunch.ui.components import KST, after_lunch
    made = "2026-11-09 02:00:04"  # UTC = 11:00 협상
    assert not after_lunch(made, datetime(2026, 11, 9, 12, 30, tzinfo=KST))
    assert after_lunch(made, datetime(2026, 11, 9, 13, 0, tzinfo=KST))
    assert after_lunch(made, datetime(2026, 11, 10, 9, 0, tzinfo=KST))
