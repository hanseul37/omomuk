import pytest

from lunch.ml.features import History
from lunch.negotiation import engine
from lunch.negotiation.agents import candidate_lines
from lunch.negotiation.protocol import State
from lunch.predictor.rule_based import RuleBasedPredictor
from lunch.storage.db import add_menu_item, attach_menus, connect, init_db, menus_by_restaurant, seed


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect(tmp_path / "test.db")
    init_db(conn)
    seed(conn)
    yield conn
    conn.close()


def test_add_menu_item_tags_upsert_and_validation(conn):
    mid = add_menu_item(conn, "r_001", "  제육볶음 ", 9000, "u_sua")
    assert add_menu_item(conn, "r_001", "제육볶음") == mid            # 같은 이름은 하나, 가격 없으면 그대로
    assert add_menu_item(conn, "r_001", "제육볶음", 9500) == mid
    m = menus_by_restaurant(conn)["r_001"][0]
    assert m["price"] == 9500 and {"고기", "매운맛"} <= set(m["tags"])
    for bad in ("", "가" * 41):
        with pytest.raises(ValueError):
            add_menu_item(conn, "r_001", bad)
    with pytest.raises(ValueError):
        add_menu_item(conn, "r_001", "추어탕", -1)


def test_price_is_median_of_menus(conn):
    for name, price in [("A", 8000), ("B", 9000), ("C", 12000), ("D", None)]:
        add_menu_item(conn, "r_001", name, price)
    assert attach_menus(conn, {"r_001": {}})["r_001"]["price"] == 9000


def test_menu_tags_raise_score_without_inflation(conn):
    ctx = {"answers": {"u_minho": {"kinds": ["고기"], "tastes": ["매운맛"]}}}
    before = RuleBasedPredictor(conn).predict(["u_minho"], ["r_001"], ctx)[("u_minho", "r_001")]
    add_menu_item(conn, "r_001", "제육볶음")
    one = RuleBasedPredictor(conn).predict(["u_minho"], ["r_001"], ctx)[("u_minho", "r_001")]
    assert one > before + 0.5  # 순댓국집이지만 제육볶음으로 고기·매운맛을 먹을 수 있다
    add_menu_item(conn, "r_001", "불고기")
    add_menu_item(conn, "r_001", "매운 닭갈비")
    many = RuleBasedPredictor(conn).predict(["u_minho"], ["r_001"], ctx)[("u_minho", "r_001")]
    assert many == one  # 메뉴가 늘어도 한 끼에 먹는 메뉴 하나 기준이라 더 오르지 않는다


def test_menus_reach_negotiation_prompt_but_not_hard_filter(conn):
    add_menu_item(conn, "r_001", "해물파전", 15000)  # 민호는 해산물 알레르기
    users = engine.load_users(conn, ["u_minho"])
    cands = {r["id"]: r for r in engine.filter_candidates(conn, users)}
    assert "r_001" in cands  # 메뉴판 태그로는 거르지 않는다 (기본 태그만)
    s = State(users, cands, {("u_minho", r): 3.0 for r in cands}, {}, {})
    assert "메뉴: 해물파전 15,000원" in candidate_lines(s, ["r_001"])


def test_history_learns_from_eaten_menu_tags():
    h = History()
    r = {"id": "r_001", "category": "국밥", "walk_min": 5, "tags": ["국물"],
         "menus": [{"tags": ["고기"]}], "price": 9000}
    h.add("u", r, 5, "2026-01-01", eaten_tags=["고기"])
    assert h.stat("ut", "u", "고기") == (5.0, 1) and h.stat("ut", "u", "국물")[1] == 0
    row = h.row("u", r, {"kinds": ["고기"]}, {"date": "2026-01-02"}, 3.0)
    assert row["ut_mean"] == 5.0 and row["wanted_match"] == 1 and row["price"] == 9000 and row["tag_고기"] == 1


def test_polarizing_place_ok_when_other_menu_exists(conn):
    """내장 요리집이라도 고기국밥이 메뉴판에 있으면 내장을 싫어하는 사람도 갈 수 있고 감점도 없다."""
    conn.execute("UPDATE restaurants SET tags = '[\"국물\", \"밥\", \"내장\", \"호불호\"]' WHERE id = 'r_001'")
    conn.execute("UPDATE profiles SET hard_constraints = '{\"allergies\": [], \"never\": [\"내장\"]}' WHERE user_id = 'u_sua'")
    conn.commit()
    sua = engine.load_users(conn, ["u_sua"])
    assert "r_001" not in {r["id"] for r in engine.filter_candidates(conn, sua)}  # 메뉴판이 비면 거른다
    before = RuleBasedPredictor(conn).predict(["u_jihoon"], ["r_001"], {})[("u_jihoon", "r_001")]
    add_menu_item(conn, "r_001", "막창구이")
    assert "r_001" not in {r["id"] for r in engine.filter_candidates(conn, sua)}  # 내장 메뉴만으론 안 된다
    add_menu_item(conn, "r_001", "고기국밥")
    assert "r_001" in {r["id"] for r in engine.filter_candidates(conn, sua)}
    assert RuleBasedPredictor(conn).predict(["u_jihoon"], ["r_001"], {})[("u_jihoon", "r_001")] > before


def test_dinner_place_needs_lunch_menu(conn):
    """고깃집 같은 저녁 위주 식당은 메뉴판에 점심 메뉴가 있을 때만 후보가 된다."""
    conn.execute("UPDATE restaurants SET tags = '[\"고기\", \"든든\", \"저녁\"]' WHERE id = 'r_001'")
    conn.commit()
    users = engine.load_users(conn, ["u_jihoon"])
    ids = lambda: {r["id"] for r in engine.filter_candidates(conn, users)}
    assert "r_001" not in ids()
    add_menu_item(conn, "r_001", "생삼겹살")
    assert "r_001" not in ids()  # 구이 메뉴는 점심 메뉴가 아니다
    add_menu_item(conn, "r_001", "점심특선 김치찌개")
    assert "r_001" in ids()
