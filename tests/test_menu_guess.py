import json

from lunch import menu_guess
from lunch.negotiation import engine
from lunch.negotiation.agents import menu_fit_lines
from lunch.negotiation.protocol import State
from lunch.predictor.rule_based import RuleBasedPredictor
from lunch.storage.db import add_menu_item, attach_menus, connect, init_db, seed


def test_guess_all_saves_and_seed_loads(tmp_path, monkeypatch):
    monkeypatch.setenv("LUNCH_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(menu_guess, "chat_json",
                        lambda *a, **k: (menu_guess.MenuGuess(menus=["제육볶음", "제육볶음", "가" * 50, "김치찌개"]), {}))
    rows = [{"id": "r_001", "name": "가게", "kakao_category": "음식점 > 한식", "tags": ["한식"]},
            {"id": "r_002", "name": "고깃집", "kakao_category": "음식점 > 한식", "tags": ["저녁"]}]
    done = menu_guess.guess_all(rows, tmp_path / "menu_guess.json")
    assert done == {"r_001": ["제육볶음", "김치찌개"]}  # 중복·너무 긴 이름 제거, 저녁 위주 식당은 건너뜀
    (tmp_path / "restaurants.json").write_text(
        (Path := __import__("pathlib").Path)(__file__).with_name("data").joinpath("restaurants.json").read_text(encoding="utf-8"),
        encoding="utf-8")
    conn = connect(tmp_path / "x.db")
    init_db(conn)
    seed(conn)
    r = attach_menus(conn, {"r_001": {}})["r_001"]
    assert [m["name"] for m in r["guess_menus"]] == ["김치찌개", "제육볶음"] and r["menus"] == []


def test_guess_menus_weak_and_replaced_by_real(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect(tmp_path / "x.db")
    init_db(conn)
    seed(conn)
    conn.execute("INSERT INTO menu_items (restaurant_id, name, tags, source) VALUES ('r_002', '제육덮밥', ?, 'guess')",
                 (json.dumps(["고기", "매운맛", "밥"], ensure_ascii=False),))
    conn.commit()
    ctx = {"answers": {"u_minho": {"kinds": ["고기"]}}}
    base = RuleBasedPredictor(conn).predict(["u_minho"], ["r_002"], {})[("u_minho", "r_002")]
    guessed = RuleBasedPredictor(conn).predict(["u_minho"], ["r_002"], ctx)[("u_minho", "r_002")]
    add_menu_item(conn, "r_002", "제육덮밥")  # 사람이 실제로 등록하면 실제 메뉴가 된다
    real = RuleBasedPredictor(conn).predict(["u_minho"], ["r_002"], ctx)[("u_minho", "r_002")]
    assert base < guessed < real  # 추정은 실제 메뉴의 절반만
    r = attach_menus(conn, {"r_002": {}})["r_002"]
    assert r["guess_menus"] == [] and [m["name"] for m in r["menus"]] == ["제육덮밥"]


def test_agents_see_guess_marked():
    users = {"a": {"name": "민호", "preferences": {}}}
    st = State(users, {"x": {"name": "X", "category": "한식", "tags": ["한식"],
                             "guess_menus": [{"name": "제육볶음", "tags": ["고기"]}]}},
               {("a", "x"): 3.0}, {}, {}, answers={"a": {"kinds": ["고기"]}})
    assert "제육볶음(추정) → 민호님" in menu_fit_lines(st, ["x"])
