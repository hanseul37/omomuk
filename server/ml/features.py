"""만족도 모델 피처. 학습(train.py)과 예측(predictor/lgbm.py)이 이 파일 하나를 같이 써서 계산이 어긋나지 않는다.

과거 기록 피처는 History에 그 시점 이전 만족도만 넣고 계산한다 (미래 정보 누수 방지).
"""
import hashlib
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from server.preferences import avoided, best_match, options, walk_limit, wanted_tags
from server.storage.db import DEFAULT_TEAM, attach_menus
from server.storage.pg import PgConnection as Connection

TAGS = ["국물", "해장", "면", "밥", "빵", "고기", "해산물", "매운맛", "샐러드", "가벼움", "저칼로리", "담백", "기름진",
        "든든", "가성비"]
CATEGORICAL = ["user_id", "category", "weekday", "weather"]
NUMERIC = (["walk_min", "price", "wanted_match", "avoided", "walk_limit", "has_input", "rule_score",
            "u_mean", "u_n", "ur_mean", "ur_n", "uc_mean", "uc_n", "r_mean", "r_n", "ut_mean", "days_since"]
           + [f"tag_{t}" for t in TAGS])
FEATURES = CATEGORICAL + NUMERIC
FEATURE_VERSION = hashlib.sha256(",".join(FEATURES).encode()).hexdigest()[:8]  # 피처 목록이 바뀌면 기록값을 안 쓴다




def today() -> str:
    """팀 시간(KST) 오늘. 컨테이너 시계는 UTC라 date.today()는 오전 9시 전에 어제가 된다."""
    return datetime.now(timezone(timedelta(hours=9))).date().isoformat()

class History:
    """사람·식당·분류·태그별 만족도 누적 (합, 건수)과 마지막 방문일."""

    def __init__(self):
        self.sums = defaultdict(lambda: [0.0, 0])
        self.last = {}

    def add(self, uid: str, r: dict, sat: float, day: str, eaten_tags=None) -> None:
        """eaten_tags: 먹은 메뉴의 태그. 메뉴를 안 적었으면 식당 기본 태그로 본다."""
        tags = r["tags"] if eaten_tags is None else eaten_tags
        for key in (("u", uid), ("ur", uid, r["id"]), ("uc", uid, r["category"]), ("r", r["id"]),
                    *(("ut", uid, t) for t in tags)):
            self.sums[key][0] += sat
            self.sums[key][1] += 1
        self.last[(uid, r["id"])] = day

    def stat(self, *key) -> tuple[float, int]:
        s, n = self.sums.get(key, (0.0, 0))
        return (s / n if n else math.nan), n

    def user_count(self, uid: str) -> int:
        return self.stat("u", uid)[1]

    def row(self, uid: str, r: dict, answers: dict, context: dict, rule_score: float) -> dict:
        day = context.get("date") or today()
        last = self.last.get((uid, r["id"]))
        walk = walk_limit(answers)
        opts = options(r)
        every = set().union(*opts)
        tag_means = [m for t in every if not math.isnan(m := self.stat("ut", uid, t)[0])]
        out = {
            "user_id": uid, "category": r["category"], "weekday": context.get("weekday", ""),
            "weather": context.get("weather", ""), "walk_min": r["walk_min"],
            "price": r["price"] if r.get("price") is not None else math.nan,
            "ut_mean": sum(tag_means) / len(tag_means) if tag_means else math.nan,
            "wanted_match": best_match(opts, wanted_tags(answers)),
            "avoided": int(avoided(answers, r["category"], r["tags"])),
            "walk_limit": walk if walk is not None else math.nan, "has_input": int(bool(answers)),
            "rule_score": rule_score,
            "days_since": (date.fromisoformat(day) - date.fromisoformat(last)).days if last else math.nan,
        }
        for name, key in (("u", ("u", uid)), ("ur", ("ur", uid, r["id"])), ("uc", ("uc", uid, r["category"])),
                          ("r", ("r", r["id"]))):
            out[f"{name}_mean"], out[f"{name}_n"] = self.stat(*key)
        out |= {f"tag_{t}": int(t in every) for t in TAGS}
        return out


def walks(conn: Connection) -> dict[tuple[str, str], int]:
    """(팀, 식당) → 그 팀 회사에서 걷는 시간."""
    return {(r[0], r[1]): r[2] for r in conn.execute("SELECT team_id, restaurant_id, walk_min FROM team_restaurants")}


class FeatureBuilder:
    """예측 시점의 피처. 예측기(LGBMPredictor)와 협상 엔진(기록)이 같이 써서, 기록된 값 = 모델이 실제로 본 입력이 된다.
    History는 날짜가 앞으로만 가면 새 만족도만 더한다 (시뮬레이션처럼 한 인스턴스로 오래 돌 때 빠르게)."""

    def __init__(self, conn: Connection, source: str):
        from server.predictor.rule_based import RuleBasedPredictor
        self.conn, self.source = conn, source
        self.rule = RuleBasedPredictor(conn)
        self.restaurants = load_restaurants(conn)
        self.walk = walks(conn)
        self.hist, self.upto = History(), ""

    def sync(self, as_of: str) -> None:
        """as_of 전날까지의 만족도를 History에 넣는다. 날짜가 거꾸로 가면 처음부터 다시."""
        if as_of < self.upto:
            self.hist, self.upto = History(), ""
        for r in labeled(self.conn, self.source, before=as_of, since=self.upto):
            self.hist.add(r["user_id"], self.restaurants[r["rid"]], r["satisfaction"], r["day"], eaten_tags(r))
        self.upto = as_of

    def rows(self, user_ids, restaurant_ids, context: dict, rule_scores=None) -> dict[tuple[str, str], dict]:
        self.sync(context.get("date") or today())
        scores = rule_scores or self.rule.predict(user_ids, restaurant_ids, context)
        answers, team = context.get("answers", {}), context.get("team", DEFAULT_TEAM)
        return {(u, r): self.hist.row(u, self.restaurants[r] | {"walk_min": self.walk[(team, r)]}, answers.get(u, {}),
                                      context, scores[(u, r)])
                for u in user_ids for r in restaurant_ids}


def dump_row(row: dict) -> str:
    """JSON에는 NaN이 없어서 None으로 저장한다 (Postgres JSON도 NaN을 받지 않는다)."""
    return json.dumps({k: None if isinstance(v, float) and math.isnan(v) else v for k, v in row.items()},
                      ensure_ascii=False, default=float)


def load_row(text: str) -> dict:
    return {k: math.nan if v is None and k in NUMERIC else v for k, v in json.loads(text).items()}


def eaten_tags(row) -> list[str] | None:
    return json.loads(row["menu_tags"]) if row["menu_tags"] else None


def frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=FEATURES)
    for c in CATEGORICAL:
        df[c] = df[c].astype("category")
    return df


def load_restaurants(conn: Connection) -> dict[str, dict]:
    # shortcut: 메뉴판·가격은 지금 시점 것을 쓴다 (과거 학습 행에도). 메뉴가 많이 쌓여 차이가 커지면 등록일로 거른다.
    return attach_menus(conn, {r["id"]: dict(r, tags=json.loads(r["tags"])) for r in conn.execute("SELECT * FROM restaurants")})


def labeled(conn: Connection, source: str, before: str | None = None, since: str = "") -> list:
    """결과 식당에 대한 만족도 기록, 날짜순. day는 협상 날짜(YYYY-MM-DD)."""
    return conn.execute(
        "SELECT substr(n.created_at, 1, 10) AS day, n.id AS nid, n.context, n.team_id, f.user_id, f.satisfaction, "
        "n.result_restaurant_id AS rid, m.tags AS menu_tags FROM feedback f "
        "JOIN negotiations n ON n.id = f.negotiation_id LEFT JOIN menu_items m ON m.id = f.menu_item_id "
        "WHERE f.source = ? AND n.result_restaurant_id IS NOT NULL AND substr(n.created_at, 1, 10) >= ? "
        "AND substr(n.created_at, 1, 10) < ? ORDER BY day, n.id, f.user_id",
        (source, since, before or "9999")).fetchall()
