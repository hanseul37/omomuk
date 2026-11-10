from server.ml.cf import TasteMap


def test_new_person_borrows_taste_from_similar_people():
    """마라를 좋아한 사람들은 양고기도 좋아했다. 프로필에 마라만 고른 새 사람은 먹어 본 적 없는 양고기도 높게 나온다."""
    tm = TasteMap()
    for i in range(6):  # 마라·양고기파 6명, 샐러드파 6명
        tm.add(f"a{i}", {"마라"}, 5)
        tm.add(f"a{i}", {"양고기"}, 5)
        tm.add(f"a{i}", {"샐러드"}, 2)
        tm.add(f"b{i}", {"샐러드"}, 5)
        tm.add(f"b{i}", {"마라"}, 2)
        tm.add(f"b{i}", {"양고기"}, 2)
    tm.profiles = {"new": {"마라"}}
    tm.fit()
    assert tm.score("new", {"양고기"}) > tm.score("new", {"샐러드"})
    assert tm.score("a0", {"양고기"}) > 0 > tm.score("b0", {"양고기"})
    assert tm.score("nobody", {"양고기"}) == 0.0  # 모르는 사람은 0 (피처가 아무 말도 안 한다)


def test_too_few_people_learns_nothing():
    tm = TasteMap({"x": {"국물"}})
    tm.add("x", {"국물"}, 5)
    tm.fit()
    assert tm.score("x", {"국물"}) == 0.0
