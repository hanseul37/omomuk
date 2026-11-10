import pytest

from server.negotiation.engine import run_negotiation
from server.predictor.interface import get_predictor
from server.preferences import avoided, describe, walk_limit, wanted_tags
from server.storage.db import connect, daily_inputs, init_db, save_daily_input, save_profile, load_profile, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    yield conn
    conn.close()


def test_answer_mapping():
    a = {"kinds": ["면"], "tastes": ["매운맛"], "amount": "든든하게", "avoid": ["한식"], "walk": "5분"}
    assert wanted_tags(a) == {"면", "매운맛", "든든"}
    assert avoided(a, "국밥") and not avoided(a, "중식")
    assert walk_limit(a) == 5 and walk_limit({}) is None and walk_limit({"walk": "상관 없음"}) is None
    assert "면" in describe(a) and describe({}) == "(입력 없음)"


def test_predictor_uses_answers(conn):
    p = get_predictor(conn)
    base = p.predict(["u_minho"], ["r_003", "r_007"], {})
    today = p.predict(["u_minho"], ["r_003", "r_007"],
                      {"answers": {"u_minho": {"kinds": ["면"], "avoid": ["한식"]}}})
    assert today[("u_minho", "r_003")] > base[("u_minho", "r_003")]   # 쌀국수(면)
    assert today[("u_minho", "r_007")] < base[("u_minho", "r_007")]   # 김치찌개(한식) 회피


def test_today_walk_filters_candidates(conn):
    res = run_negotiation(conn, ALL, answers={"u_sua": {"walk": "5분"}})
    walks = [r[0] for r in conn.execute(
        "SELECT walk_min FROM (SELECT r.*, t.walk_min, t.is_active FROM restaurants r JOIN team_restaurants t ON t.restaurant_id = r.id) AS restaurants JOIN predictions p ON p.restaurant_id = restaurants.id "
        "WHERE p.negotiation_id = ?", (res["id"],))]
    assert walks and max(walks) <= 5


def test_answers_reach_prompt_and_note(conn, monkeypatch):
    prompts = []

    def fake_chat(role, msgs, cls, mock_obj=None, check=None, name=None):
        prompts.append(msgs[0]["content"])
        return mock_obj, {"tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "model": "fake"}

    monkeypatch.setattr("server.negotiation.agents.chat_json", fake_chat)
    res = run_negotiation(conn, ALL, answers={"u_jihoon": {"kinds": ["면"], "note": "해장 필요"}})
    assert "면" in prompts[0] and "해장 필요" in prompts[0]
    assert conn.execute("SELECT note FROM daily_notes WHERE negotiation_id = ?", (res["id"],)).fetchone()[0] == "해장 필요"


def test_daily_input_and_profile_storage(conn):
    save_daily_input(conn, "2026-10-27", "u_sua", {"kinds": ["밥"]})
    save_daily_input(conn, "2026-10-27", "u_sua", {"kinds": ["면"]})
    assert daily_inputs(conn, "2026-10-27") == {"u_sua": {"kinds": ["면"]}}
    save_profile(conn, "u_new", "하늘", "negotiator", {"allergies": ["해산물"]}, {}, {})
    p = load_profile(conn, "u_new")
    assert p["name"] == "하늘" and p["hard_constraints"]["allergies"] == ["해산물"]
    seed(conn)  # 다시 시드해도 화면에서 고친 프로필을 덮어쓰지 않는다
    save_profile(conn, "u_sua", "수아", "stubborn", {}, {}, {})
    seed(conn)
    assert load_profile(conn, "u_sua")["negotiation_style"] == "stubborn"


def test_wrong_amount():
    from server.preferences import wrong_amount
    light, hearty = [{"가벼움", "죽"}], [{"든든", "고기"}]
    assert wrong_amount({"amount": "든든하게"}, light) and not wrong_amount({"amount": "든든하게"}, hearty)
    assert wrong_amount({"amount": "가볍게"}, hearty) and not wrong_amount({}, light)
    assert not wrong_amount({"amount": "든든하게"}, light + [{"든든"}])  # 메뉴판에 든든한 메뉴가 있으면 감점 없음


def test_today_avoid_filters_candidates(conn):
    res = run_negotiation(conn, ALL, answers={"u_sua": {"avoid": ["한식"]}})
    cats = [r[0] for r in conn.execute(
        "SELECT DISTINCT category FROM restaurants JOIN predictions p ON p.restaurant_id = restaurants.id "
        "WHERE p.negotiation_id = ?", (res["id"],))]
    assert cats and "한식" not in cats and "국밥" not in cats


def test_level_changes_weight():
    from server.preferences import wanted_score
    opts = [{"면", "국물"}]
    little, much = (wanted_score(opts, {"kinds": ["면"], "kinds_level": lv}) for lv in ("조금", "많이"))
    assert little < wanted_score(opts, {"kinds": ["면"]}) < much  # 강도를 안 고르면 보통


def test_soft_avoid_only_penalizes(conn):
    res = run_negotiation(conn, ALL, answers={"u_sua": {"avoid": ["한식"], "avoid_level": "되도록"}})
    cats = {r[0] for r in conn.execute(
        "SELECT DISTINCT category FROM restaurants JOIN predictions p ON p.restaurant_id = restaurants.id "
        "WHERE p.negotiation_id = ?", (res["id"],))}
    assert cats & {"한식", "국밥"}  # '되도록'이면 후보에 남고 감점만 된다


def test_today_character_sets_style(conn):
    seen = {}
    run_negotiation(conn, ALL, answers={"u_minho": {"character": "미식가"}},
                    on_message=lambda m, s: seen.update({u: (p["negotiation_style"], p["character"])
                                                         for u, p in s.users.items()}))
    assert seen["u_minho"] == ("stubborn", "미식가")  # 프로필은 양보형이지만 오늘 고른 캐릭터가 양보 성향도 정한다
    assert seen["u_sua"][0] == "negotiator"


def test_character_bonus():
    from server.predictor.rule_based import character_bonus
    assert character_bonus("실속파", set(), 2, False) > character_bonus("실속파", set(), 15, False)
    assert character_bonus("모험가", set(), 5, True) < 0 < character_bonus("모험가", set(), 5, False)
    assert character_bonus("건강파", {"담백"}, 5, False) > 0 > character_bonus("건강파", {"기름진"}, 5, False)
    assert all(abs(character_bonus(c, {"가성비", "기름진"}, w, v)) <= 0.5
               for c in ("실속파", "모험가", "건강파", "미식가", None) for w in (1, 30) for v in (True, False))
