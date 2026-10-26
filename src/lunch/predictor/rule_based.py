import json
import sqlite3


class RuleBasedPredictor:
    """예상 만족도(1~5)를 프로필 선호와 식당 태그 일치로 계산한다."""

    version = "rule-v1"

    def __init__(self, conn: sqlite3.Connection):
        self.prefs = {r["user_id"]: json.loads(r["preferences"])
                      for r in conn.execute("SELECT user_id, preferences FROM profiles")}
        self.restaurants = {r["id"]: (r["category"], set(json.loads(r["tags"])))
                            for r in conn.execute("SELECT id, category, tags FROM restaurants")}

    def predict(self, user_ids, restaurant_ids, context):
        notes = context.get("notes", {})
        out = {}
        for uid in user_ids:
            pref = self.prefs[uid]
            cats = set(pref.get("categories", []))
            tastes = set(pref.get("tastes", []))
            note = notes.get(uid, "")
            for rid in restaurant_ids:
                category, tags = self.restaurants[rid]
                score = 3.0
                score += 1.0 if category in cats or tags & cats else 0.0
                score += 0.5 * len(tags & tastes)
                score += 0.5 if any(t in note for t in tags) else 0.0
                out[(uid, rid)] = min(5.0, max(1.0, score))
        return out
