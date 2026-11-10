import hashlib
import json
import math

from server.preferences import (avoided, best_match, options, polarizing_unwanted, wanted_score, wanted_tags,
                               wrong_amount)
from server.storage.db import DEFAULT_TEAM, attach_menus, past_ratings, ts
from server.storage.pg import PgConnection as Connection


def with_rating(pred: float, rating: tuple[float, int] | None) -> float:
    """직접 가서 준 별점이 있으면 예측보다 그쪽을 믿는다: 1번 가 봤으면 별점 60%, 2번 이상이면 75%.
    오늘 취향에 잘 맞아도 별로였던 곳은 낮게, 좋았던 곳은 높게 나온다."""
    if not rating:
        return pred
    avg, n = rating
    w = 0.6 if n == 1 else 0.75
    return w * avg + (1 - w) * pred


def day_jitter(day: str, rid: str) -> float:
    """날짜·식당마다 정해지는 ±0.15. 태그가 같은 식당끼리 동점일 때 매일 같은 곳만 뽑히지 않게 순서를 돌린다."""
    h = int(hashlib.md5(f"{day}:{rid}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return 0.3 * (h - 0.5)


def character_bonus(character: str | None, tags: set[str], walk_min: int, visited: bool) -> float:
    """캐릭터가 중요하게 보는 것. ±0.5 안이라 취향을 뒤집지 않고 비슷한 곳 사이의 방향만 정한다."""
    if character == "실속파":
        return max(-0.4, min(0.4, 0.05 * (7 - walk_min))) + (0.1 if "가성비" in tags else 0.0)
    if character == "모험가":
        return -0.4 if visited else 0.2
    if character == "건강파":
        return (0.4 if tags & {"가벼움", "담백", "저칼로리"} else 0.0) - (0.4 if "기름진" in tags else 0.0)
    return 0.0  # 미식가·분위기메이커·츤데레는 말투와 근거만 다르다


class RuleBasedPredictor:
    """예상 만족도(1~5)를 프로필 선호, 오늘의 취향, 식당·메뉴 태그 일치, 최근 방문으로 계산한다."""

    version = "rule-v14"
    RECENT_DAYS = 5         # 이 기간 안에 같이 간 곳은 감점
    RECENT_PENALTY = 1.0

    def __init__(self, conn: Connection):
        self.conn = conn
        self.prefs = {r["user_id"]: json.loads(r["preferences"])
                      for r in conn.execute("SELECT user_id, preferences FROM profiles")}
        self.allergies = {r["user_id"]: json.loads(r["hard_constraints"]).get("allergies", [])
                          for r in conn.execute("SELECT user_id, hard_constraints FROM profiles")}
        rows = attach_menus(conn, {r["id"]: dict(r, tags=json.loads(r["tags"]))
                                   for r in conn.execute("SELECT id, category, tags, dishes FROM restaurants")})
        # (분류, 기본 태그, 메뉴별 태그 묶음). 피할 음식은 분류·기본 태그로만 본다 (한식집의 샐러드 메뉴 때문에 피하지 않게).
        self.restaurants = {rid: (r["category"], set(r["tags"]), options(r), r["menus"]) for rid, r in rows.items()}
        # 걷는 시간은 팀(회사 위치)마다 다르다
        self.walk = {(r[0], r[1]): r[2] for r in conn.execute("SELECT team_id, restaurant_id, walk_min FROM team_restaurants")}

    def predict(self, user_ids, restaurant_ids, context):
        notes = context.get("notes", {})
        answers = context.get("answers", {})
        recent = self.recent_visits(context.get("date"))
        rated = past_ratings(self.conn, context.get("date"))
        visited = self.recent_visits(context.get("date"), days=30)
        day = context.get("date")  # 날짜가 있을 때만 동점 순서를 돌린다 (테스트·CLI는 결정적으로)
        team = context.get("team", DEFAULT_TEAM)
        out = {}
        for uid in user_ids:
            pref = self.prefs[uid]
            cats = set(pref.get("categories", []))
            tastes = set(pref.get("tastes", []))
            note = notes.get(uid, "")
            today = answers.get(uid, {})
            wanted = wanted_tags(today)
            for rid in restaurant_ids:
                category, tags, opts, menus = self.restaurants[rid]
                every = set().union(*opts)
                # 오늘 종류·맛을 골랐으면 평소 선호는 절반만 본다 (평소 샐러드파라도 오늘 면을 고르면 면이 앞서게).
                usual = 0.5 if wanted else 1.0
                score = 3.0
                score += usual * 1.0 if category in cats or every & cats else 0.0
                score += usual * 0.5 * best_match(opts, tastes)
                score += 0.5 if any(t in note for t in every) else 0.0
                score += wanted_score(opts, today)
                score -= 1.5 if avoided(today, category, tags) else 0.0
                score -= 1.0 if wrong_amount(today, opts) else 0.0
                score -= 1.0 if polarizing_unwanted(tags, tastes | wanted, menus) else 0.0
                # 못 먹는 재료가 든 메뉴가 일부 있는 곳(예: 해산물 알레르기에 짬뽕집): 갈 수는 있지만 고를 메뉴가 줄어든다
                score -= 0.5 if any(f"{a}메뉴" in tags for a in self.allergies.get(uid, [])) else 0.0
                score -= self.RECENT_PENALTY if (uid, rid) in recent else 0.0
                score += day_jitter(day, rid) if day else 0.0
                score += character_bonus(today.get("character") or pref.get("character"), every, self.walk[(team, rid)],
                                         (uid, rid) in visited)
                # 1~5로 자르면 잘 맞는 곳이 전부 5.0으로 같아진다. 3을 중심으로 부드럽게 눌러 순서를 남긴다.
                pred = 3.0 + 2.0 * math.tanh((score - 3.0) / 2.0)
                out[(uid, rid)] = with_rating(pred, rated.get((uid, rid)))
        return out

    def recent_visits(self, as_of: str | None, days: int | None = None) -> set[tuple[str, str]]:
        """(user_id, restaurant_id): as_of(협상 날짜, 없으면 지금) 기준 최근 RECENT_DAYS일 안에 결과로 정해진 곳.
        시뮬레이터가 예측기 하나를 계속 쓰므로 생성자가 아니라 예측할 때마다 읽는다."""
        rows = self.conn.execute(
            "SELECT participants, result_restaurant_id, context FROM negotiations WHERE status IN ('agreed', 'decided') "
            "AND created_at >= ? AND created_at < ?",
            (ts(as_of, -(days or self.RECENT_DAYS)), ts(as_of)))  # 그날 결과는 빼야 학습 때 다시 계산해도 같다
        return {(u, r["result_restaurant_id"]) for r in rows if not json.loads(r["context"] or "{}").get("test")
                for u in json.loads(r["participants"])}  # 테스트 협상은 실제로 간 곳이 아니다
