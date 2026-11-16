import pytest

from server.predictor.interface import get_predictor
from server.storage.db import connect, init_db, seed


@pytest.fixture
def conn(tmp_path):
    conn = connect()
    seed(conn)
    yield conn
    conn.close()


def test_scores_in_range(conn):
    users = ["u_jihoon", "u_sua", "u_minho"]
    rids = [r[0] for r in conn.execute("SELECT id FROM restaurants")]
    scores = get_predictor(conn).predict(users, rids, {})
    assert len(scores) == len(users) * len(rids)
    assert all(1.0 <= s <= 5.0 for s in scores.values())


def test_preference_match_scores_higher(conn):
    p = get_predictor(conn)
    s = p.predict(["u_jihoon", "u_sua"], ["r_001", "r_011"], {})
    assert s[("u_jihoon", "r_001")] > s[("u_jihoon", "r_011")]  # 순댓국 > 샐러드
    assert s[("u_sua", "r_011")] > s[("u_sua", "r_001")]


def test_daily_note_boosts(conn):
    p = get_predictor(conn)
    base = p.predict(["u_minho"], ["r_001"], {})[("u_minho", "r_001")]
    noted = p.predict(["u_minho"], ["r_001"], {"notes": {"u_minho": "해장 필요"}})[("u_minho", "r_001")]
    assert noted > base


def test_recent_visit_lowers_recommendation_not_prediction(conn):
    """실제로 간 곳(별점을 남김)만 14일 동안 덜 추천한다. 추천만 받고 별점이 없으면 안 간 것으로 본다.
    예상 만족도 자체는 그대로라 예측 기록·재학습이 섞이지 않는다."""
    from server.negotiation.engine import FRESH_PENALTY, recommend_scores
    p = get_predictor(conn)
    ids = ["u_jihoon", "u_sua"]
    went = lambda u, d: conn.execute(
        "INSERT INTO negotiations (participants, status, result_restaurant_id, source, context) VALUES (?, 'agreed', 'r_001', "
        "'real', ?) RETURNING id", ('["u_jihoon", "u_sua"]', '{"date": "%s"}' % d)).fetchone()[0]
    before = p.predict(ids, ["r_001"], {"date": "2026-10-28"})
    nid = went("u_jihoon", "2026-10-27")
    conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source) VALUES (?, 'u_jihoon', 5, 'real')", (nid,))
    conn.commit()
    after = p.predict(ids, ["r_001"], {"date": "2026-10-28"})
    assert after[("u_sua", "r_001")] == before[("u_sua", "r_001")]  # 수아는 추천만 받고 별점 없음: 안 간 것
    s = recommend_scores(conn, after, ids, "2026-10-28")
    assert s[("u_jihoon", "r_001")] == pytest.approx(after[("u_jihoon", "r_001")] - FRESH_PENALTY * (1 - 1 / 14))
    assert s[("u_sua", "r_001")] == after[("u_sua", "r_001")]
    assert recommend_scores(conn, after, ids, "2026-11-10")[("u_jihoon", "r_001")] == after[("u_jihoon", "r_001")]  # 14일 뒤


def test_one_candidate_slot_is_kept_for_a_place_nobody_rated():
    from server.negotiation.engine import MAX_CANDIDATES, pick_candidates
    rs = [{"id": f"r{i}", "category": f"c{i}"} for i in range(20)]
    preds = {("a", r["id"]): 5 - i * 0.1 for i, r in enumerate(rs)}  # 점수는 r0이 가장 높고 r19가 가장 낮다
    unseen = {"r15", "r19"}
    picked = [r["id"] for r in pick_candidates(rs, ["a"], preds, unseen)]
    assert len(picked) == MAX_CANDIDATES and "r15" in picked and "r19" not in picked  # 새로운 곳 중 1위 하나
    assert len(pick_candidates(rs, ["a"], preds, {"r1"})) == MAX_CANDIDATES  # 이미 들어 있으면 자리를 따로 안 남긴다


def test_scores_keep_order_near_top(conn):
    """잘 맞는 곳이 전부 5.0으로 같아지지 않는다 (5점에서 자르지 않음)."""
    p = get_predictor(conn)
    ctx = {"answers": {"u_jihoon": {"kinds": ["국물"], "tastes": ["매운맛"]}}}
    s = p.predict(["u_jihoon"], ["r_001", "r_007"], ctx)
    assert all(1.0 < v < 5.0 for v in s.values())


def test_polarizing_food_needs_a_like(conn):
    from server.preferences import polarizing_unwanted
    tags = ["마라", "호불호", "매운맛"]
    assert polarizing_unwanted(tags, set())               # 모름이면 감점
    assert not polarizing_unwanted(tags, {"마라"})         # 좋아요(또는 오늘 원함)면 감점 없음
    assert not polarizing_unwanted(["국물", "면"], set())  # 호불호 식당이 아니면 상관없음


def test_today_beats_usual_profile(conn):
    """평소 샐러드파(수아)라도 오늘 면을 고르면 면집이 샐러드집보다 높다."""
    p = get_predictor(conn)
    noodle, salad = "r_003", "r_011"  # 포메인(국물·면), 그린볼 샐러드
    s = p.predict(["u_sua"], [noodle, salad], {"answers": {"u_sua": {"kinds": ["면"]}}})
    assert s[("u_sua", noodle)] > s[("u_sua", salad)]


def test_allergen_menu_is_penalty_not_filter(conn):
    from server.negotiation import engine
    conn.execute("UPDATE restaurants SET tags = '[\"중국요리\", \"면\", \"해산물메뉴\"]' WHERE id = 'r_003'")
    conn.commit()
    minho = engine.load_users(conn, ["u_minho"])  # 해산물 알레르기
    assert "r_003" in {r["id"] for r in engine.filter_candidates(conn, minho)}  # 짜장면이 있으니 빼지 않는다
    s = get_predictor(conn).predict(["u_minho", "u_sua"], ["r_003"], {})
    conn.execute("UPDATE restaurants SET tags = '[\"중국요리\", \"면\"]' WHERE id = 'r_003'")
    conn.commit()
    t = get_predictor(conn).predict(["u_minho", "u_sua"], ["r_003"], {})
    assert s[("u_minho", "r_003")] < t[("u_minho", "r_003")] and s[("u_sua", "r_003")] == t[("u_sua", "r_003")]
