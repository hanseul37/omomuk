import json

import httpx
import pytest

from server import kakao
from server.storage.db import connect, init_db, seed

ORIGIN = (127.0, 37.5)


def place(i, name, category, dx=0.0005):
    return {"id": str(i), "place_name": name, "category_name": category, "x": str(ORIGIN[0] + dx),
            "y": str(ORIGIN[1]), "road_address_name": f"테헤란로 {i}", "place_url": f"http://place.map.kakao.com/{i}"}


def transport(places, cap_split_over=45):
    """rect 안에 든 장소만 돌려주는 가짜 카카오 서버. 페이지당 15건."""
    calls = []

    def handler(req):
        assert req.headers["Authorization"] == "KakaoAK test-key"
        q = dict(req.url.params)
        calls.append(q)
        if req.url.path.endswith("/address.json"):
            return httpx.Response(200, json={"documents": [{"x": str(ORIGIN[0]), "y": str(ORIGIN[1])}]})
        assert q["category_group_code"] == "FD6"
        x1, y1, x2, y2 = map(float, q["rect"].split(","))
        inside = [p for p in places if x1 <= float(p["x"]) < x2 and y1 <= float(p["y"]) < y2 + 1e-9]
        page = int(q["page"])
        shown = inside[:45]
        docs = shown[(page - 1) * 15: page * 15]
        return httpx.Response(200, json={"meta": {"total_count": len(inside), "pageable_count": len(shown),
                                                  "is_end": page * 15 >= len(shown)}, "documents": docs})
    return httpx.MockTransport(handler), calls


def test_auto_tags():
    tags = kakao.auto_tags("음식점 > 한식 > 해장국", "청진동해장국")
    assert {"해장국", "국물", "해장", "밥", "든든"} <= set(tags)
    assert "해산물" in kakao.auto_tags("음식점 > 한식 > 국수 > 칼국수", "바다해물칼국수")
    assert "빵" in kakao.auto_tags("음식점 > 간식 > 제과,베이커리", "파리바게뜨")


def test_fetch_filters_and_converts():
    places = [place(1, "청진동해장국", "음식점 > 한식 > 해장국"),
              place(2, "먼 곳 식당", "음식점 > 한식", dx=0.05),          # 반경 밖
              place(3, "호프집", "음식점 > 술집 > 호프,요리주점")]       # 술집 제외
    t, _ = transport(places)
    got = kakao.fetch_restaurants("test-key", 800, address="서울 강남구 테헤란로 1", transport=t)
    assert [r["id"] for r in got] == ["k_1"]
    r = got[0]
    assert r["category"] == "한식" and r["walk_min"] >= 1 and r["place_url"].startswith("http")


def test_splits_rect_when_over_45():
    places = [place(i, f"식당{i}", "음식점 > 분식", dx=(i - 50) * 0.00008) for i in range(100)]
    t, calls = transport(places)
    got = kakao.fetch_restaurants("test-key", 800, origin=ORIGIN, transport=t)
    assert len(got) == 100  # 45건 제한을 사각형 분할로 넘는다
    assert len(calls) > 3


def test_import_keeps_manual_edits_and_seeds(tmp_path, monkeypatch):
    path = tmp_path / "restaurants.json"
    t, _ = transport([place(1, "청진동해장국", "음식점 > 한식 > 해장국")])
    kakao.import_to(path, "test-key", 800, origin=ORIGIN, transport=t)
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["tags"] = ["직접 고침"]
    data[0]["is_active"] = False
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    again = kakao.import_to(path, "test-key", 800, origin=ORIGIN, transport=t)
    assert again[0]["tags"] == ["직접 고침"] and again[0]["is_active"] is False

    monkeypatch.setenv("LUNCH_DATA_DIR", str(tmp_path))
    conn = connect()
    seed(conn)
    assert conn.execute("SELECT place_url FROM restaurants WHERE id = 'k_1'").fetchone()[0].startswith("http")


def test_settings_require_key(monkeypatch):
    monkeypatch.delenv("KAKAO_REST_API_KEY", raising=False)
    with pytest.raises(kakao.KakaoError, match="KAKAO_REST_API_KEY"):
        kakao.settings()
    monkeypatch.setenv("KAKAO_REST_API_KEY", "k")
    monkeypatch.setenv("LUNCH_ORIGIN", "127.1,37.5")
    assert kakao.settings()["origin"] == (127.1, 37.5)


def test_polarizing_tags():
    mala = kakao.auto_tags("음식점 > 중식 > 중국요리", "탕화쿵푸마라탕")
    assert {"마라", "호불호", "매운맛"} <= set(mala) and not {"국물", "면"} & set(mala)  # 칼국수 대신이 될 수 없다
    assert {"내장", "호불호"} <= set(kakao.auto_tags("음식점 > 한식 > 육류,고기 > 곱창,막창", "황소곱창"))
    assert {"날것", "호불호"} <= set(kakao.auto_tags("음식점 > 한식 > 해물,생선 > 회", "바다횟집"))
    assert "호불호" not in kakao.auto_tags("음식점 > 한식", "강남회관")  # '회관'은 회가 아니다
    assert "호불호" not in kakao.auto_tags("음식점 > 한식 > 국밥", "할매순대국")  # 순대국밥은 호불호로 보지 않는다


def test_dishes_from_name_and_cold_noodles():
    d = kakao.dishes("항아리닭갈비막국수 송파문정점")
    assert [x["name"] for x in d] == ["닭갈비", "막국수"]
    assert "국물" not in d[1]["tags"]                    # 막국수는 차가운 면
    assert kakao.dishes("신가한우국밥") == []              # 음식 이름이 하나면 나누지 않는다
    assert "국물" in kakao.text_tags("칼국수")


def test_one_meal_per_dish(tmp_path):
    from server.preferences import best_match, options
    r = {"tags": ["고기", "매운맛", "국물", "면"], "dishes": kakao.dishes("항아리닭갈비막국수")}
    assert best_match(options(r), {"고기", "면"}) == 1   # 닭갈비와 막국수를 한 그릇으로 치지 않는다


def test_dinner_places():
    assert "저녁" in kakao.auto_tags("음식점 > 한식 > 육류,고기 > 삼겹살", "무죄삼겹")
    assert "저녁" in kakao.auto_tags("음식점 > 중식 > 양꼬치", "하얼빈양꼬치")
    assert "저녁" in kakao.auto_tags("음식점 > 한식 > 육류,고기", "칠성집갈매기")
    assert "저녁" not in kakao.auto_tags("음식점 > 한식 > 순대", "굿맘할매순대국&할매포차")  # 점심 메뉴가 이름에 있다
    assert "저녁" not in kakao.auto_tags("음식점 > 한식 > 국밥", "신가한우국밥")
    assert "저녁" in kakao.auto_tags("음식점 > 한식 > 육류,고기", "문정목장")
    assert "저녁" not in kakao.auto_tags("음식점 > 한식 > 육류,고기", "88제육 송파점")
    assert "저녁" in kakao.menu_tags("생삼겹살") and "저녁" not in kakao.menu_tags("점심특선 김치찌개")
    assert "저녁" not in kakao.menu_tags("고등어 생선구이")


def test_jjamppong_has_seafood_menu():
    tags = kakao.auto_tags("음식점 > 중식 > 중국요리", "해남짬뽕")
    assert "해산물메뉴" in tags and "해산물" not in tags  # 짜장면도 있으니 빼지 않고 표시만


def test_sync_adds_closes_reopens_updates_and_logs():
    """DB가 원본: 새 가게 추가, 사라진 가게는 지우지 않고 문 닫음, 다시 나타나면 다시 엶, 바뀐 정보는 갱신."""
    conn = connect()
    seed(conn)  # 샘플 식당 (tests/data)
    rows = [dict(r) for r in conn.execute("SELECT id, name, category, walk_min, address, place_url, dishes, tags "
                                          "FROM (SELECT r.*, t.walk_min, t.is_active FROM restaurants r JOIN team_restaurants t ON t.restaurant_id = r.id) AS restaurants WHERE is_active = 1 ORDER BY id")]
    fetched = [dict(r, dishes=json.loads(r["dishes"]), tags=json.loads(r["tags"])) for r in rows]
    gone, moved = fetched[0]["id"], fetched[1]["id"]
    fetched = fetched[1:]                                   # 한 곳이 목록에서 사라짐
    fetched[0] = fetched[0] | {"walk_min": 99, "tags": ["바뀐태그"]}  # 거리가 바뀜 (태그는 직접 고쳤을 수 있어 유지)
    fetched.append({"id": "k_new", "name": "새가게", "category": "한식", "walk_min": 3, "tags": ["국물"],
                    "dishes": [], "address": "어딘가", "place_url": None})
    c = kakao.sync(conn, fetched, max_close_ratio=0.5)
    assert c | {"total": 0} == {"added": 1, "closed": 1, "reopened": 0, "updated": 1, "total": 0}
    r = {x["id"]: x for x in conn.execute("SELECT id, is_active, walk_min, tags FROM (SELECT r.*, t.walk_min, t.is_active FROM restaurants r JOIN team_restaurants t ON t.restaurant_id = r.id) AS restaurants")}
    assert r[gone]["is_active"] == 0 and r["k_new"]["is_active"] == 1
    assert r[moved]["walk_min"] == 99 and "바뀐태그" not in r[moved]["tags"]
    log = conn.execute("SELECT restaurant_id, change, before, after FROM restaurant_changes ORDER BY id").fetchall()
    assert {(x["restaurant_id"], x["change"]) for x in log} == {("k_new", "added"), (gone, "closed"), (moved, "updated")}
    assert json.loads(next(x for x in log if x["change"] == "updated")["after"]) == {"walk_min": 99}

    c = kakao.sync(conn, fetched + [{**rows[0], "dishes": json.loads(rows[0]["dishes"]), "tags": []}], max_close_ratio=0.5)
    assert c["reopened"] == 1 and conn.execute("SELECT is_active FROM (SELECT r.*, t.walk_min, t.is_active FROM restaurants r JOIN team_restaurants t ON t.restaurant_id = r.id) AS restaurants WHERE id = ?", (gone,)).fetchone()[0] == 1
    assert kakao.sync(conn, fetched + [{**rows[0], "dishes": json.loads(rows[0]["dishes"])}], max_close_ratio=0.5) == \
        {"added": 0, "closed": 0, "reopened": 0, "updated": 0, "total": len(fetched) + 1}  # 다시 돌려도 변화 없음


def test_sync_refuses_mass_closing():
    conn = connect()
    seed(conn)
    before = conn.execute("SELECT COUNT(*) FROM (SELECT r.*, t.walk_min, t.is_active FROM restaurants r JOIN team_restaurants t ON t.restaurant_id = r.id) AS restaurants WHERE is_active = 1").fetchone()[0]
    with pytest.raises(kakao.SyncError, match="반영하지 않았어요"):
        kakao.sync(conn, [])  # 카카오가 빈 목록을 주면 전부 문 닫은 것으로 보이지만 반영하지 않는다
    assert conn.execute("SELECT COUNT(*) FROM (SELECT r.*, t.walk_min, t.is_active FROM restaurants r JOIN team_restaurants t ON t.restaurant_id = r.id) AS restaurants WHERE is_active = 1").fetchone()[0] == before
    assert conn.execute("SELECT COUNT(*) FROM restaurant_changes").fetchone()[0] == 0


def test_second_team_shares_restaurant_info_but_keeps_its_own_walk():
    """가까운 두 팀: 같은 가게(카카오 id)는 식당 정보·메뉴판을 같이 쓰고, 걷는 시간·목록은 팀마다 따로."""
    from server.storage.db import add_menu_item, team_restaurants
    conn = connect()
    seed(conn)
    conn.execute("INSERT INTO teams (id, name, invite_code) VALUES ('t_b', '옆 팀', 'code-b')")
    a = [dict(r) for r in team_restaurants(conn, "t_default", active=True)]
    shared = dict(a[0], walk_min=a[0]["walk_min"] + 7, dishes=json.loads(a[0]["dishes"]), tags=json.loads(a[0]["tags"]))
    own = {"id": "k_only_b", "name": "옆 팀 근처", "category": "한식", "walk_min": 2, "tags": ["국물"], "dishes": []}
    c = kakao.sync(conn, [shared, own], team="t_b")
    assert c["added"] == 2 and conn.execute("SELECT COUNT(*) FROM restaurants WHERE id = ?", (a[0]["id"],)).fetchone()[0] == 1
    b = {r["id"]: r for r in team_restaurants(conn, "t_b")}
    assert set(b) == {a[0]["id"], "k_only_b"} and b[a[0]["id"]]["walk_min"] == a[0]["walk_min"] + 7
    assert "k_only_b" not in {r["id"] for r in team_restaurants(conn, "t_default")}  # 다른 팀 목록에는 안 보인다
    add_menu_item(conn, a[0]["id"], "잔치국수")
    from server.storage.db import menus_by_restaurant
    assert menus_by_restaurant(conn)[a[0]["id"]][0]["name"] == "잔치국수"  # 메뉴판은 같은 가게라 같이 쓴다
