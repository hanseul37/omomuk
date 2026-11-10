"""협업 필터링 실험 (lunch cf): 여러 동네·여러 팀의 가상 팀원으로, 음식 단위 협업 필터링이 새 사람 예측을 낫게 하는지 잰다.

  가상 데이터  식당을 겹치지 않는 동네로 나누고 동네마다 팀을 둔다. 숨은 취향 = rho × 입맛 유형 + 개인차.
               rho=0이면 사람끼리 취향이 상관없는 대조군 (협업 필터링이 배울 패턴이 없다).
               팀은 그날 팀원 숨은 효용의 합이 큰 곳(노이즈)으로 가고, 숨은 효용 + 노이즈로 별점을 남긴다 (협상 엔진 대신, 빠르게).
               사람마다 합류일이 달라 평가 구간에 처음 들어온 '새 사람'이 생긴다.
  비교         같은 학습·평가 분할에서 LightGBM(협업 필터링 없음) vs LightGBM + cf_score vs 규칙 점수.
               새 사람의 첫 10끼(지금 운영은 별점 10건 미만이면 규칙 점수를 쓴다)와 전체 평가 구간.
"""
import json
import math
import random
from collections import defaultdict
from datetime import date, timedelta

from server.ml import train as t
from server.ml.cf import TasteMap
from server.preferences import wanted_tags
from server.simulate import TAGS, today_answers, utility
from server.storage.db import connect, drop_database, recreate_database, seed

STYLES = ["peacemaker", "negotiator", "stubborn"]
NEW_FIRST = 10   # 새 사람의 첫 몇 끼를 따로 보나 (운영의 MIN_LABELS)


def items_of(r: dict) -> set[str]:
    return {r["category"], *(set(r["tags"]) & set(TAGS))}


def make_people(rng: random.Random, n: int, categories: list[str], rho: float, types: int = 5) -> list[dict]:
    """숨은 취향 = rho × 입맛 유형 + √(1−rho²) × 개인차. 프로필에는 숨은 취향의 윗부분만 노이즈를 섞어 적는다."""
    proto = [({c: rng.gauss(0, 0.7) for c in categories}, {g: rng.gauss(0, 0.5) for g in TAGS}) for _ in range(types)]
    mix = math.sqrt(max(0.0, 1 - rho * rho))
    people = []
    for i in range(n):
        pc, pt = rng.choice(proto)
        cats = {c: rho * pc[c] + mix * rng.gauss(0, 0.7) for c in categories}
        tags = {g: rho * pt[g] + mix * rng.gauss(0, 0.5) for g in TAGS}
        noisy = lambda d: sorted(d, key=lambda k: d[k] + rng.gauss(0, 0.4), reverse=True)
        people.append({
            "id": f"c_{i:03d}", "negotiation_style": rng.choice(STYLES),
            "hidden": {"categories": cats, "tags": tags, "walk_cost": rng.uniform(0.03, 0.12),
                       "boredom": rng.uniform(0.3, 1.2)},
            "preferences": {"categories": noisy(cats)[:2], "tastes": [g for g in noisy(tags)[:3] if tags[g] > 0]},
        })
    return people


def generate(db: str, seed_: int, rho: float, regions: int = 6, teams_per_region: int = 5, team_size: int = 6,
             days: int = 130, late_share: float = 0.3, new_profile: bool = True) -> dict:
    """가상 데이터를 db에 새로 만든다. {사람: 합류일 순번}을 돌려준다.
    new_profile=False면 늦게 들어온 사람은 프로필을 비워 둔다 (초대 링크로 이름만 넣고 들어온 경우)."""
    rng = random.Random(seed_)
    conn = connect(recreate_database(db))
    seed(conn)  # 식당 (기본 팀 목록을 동네로 나눠 쓴다)
    base = [dict(r, tags=json.loads(r["tags"])) for r in conn.execute(
        "SELECT r.*, t.walk_min FROM restaurants r JOIN team_restaurants t ON t.restaurant_id = r.id "
        "WHERE t.team_id = 't_default' AND t.is_active = 1 ORDER BY r.id")]
    base = [r for r in base if "저녁" not in r["tags"]]
    rng.shuffle(base)
    hoods = [base[i::regions] for i in range(regions)]
    categories = sorted({r["category"] for r in base})
    people = make_people(rng, regions * teams_per_region * team_size, categories, rho)
    quality = {r["id"]: rng.gauss(0, 0.6) for r in base}
    joined, teams = {}, []
    with conn:
        conn.execute("DELETE FROM team_restaurants")
        for h, hood in enumerate(hoods):
            for k in range(teams_per_region):
                tid = f"t_r{h}_{k}"
                conn.execute("INSERT INTO teams (id, name, invite_code) VALUES (?, ?, ?)", (tid, tid, f"inv-{tid}"))
                conn.executemany("INSERT INTO team_restaurants (team_id, restaurant_id, walk_min) VALUES (?, ?, ?)",
                                 [(tid, r["id"], r["walk_min"]) for r in hood])
                members = people[(h * teams_per_region + k) * team_size:][:team_size]
                for p in members:
                    late = rng.random() < late_share
                    joined[p["id"]] = rng.randrange(int(days * 0.6), days) if late else 0
                    pref = p["preferences"] if new_profile or not late else {}
                    conn.execute("INSERT INTO users (id, name, negotiation_style, team_id) VALUES (?, ?, ?, ?)",
                                 (p["id"], p["id"], p["negotiation_style"], tid))
                    conn.execute("INSERT INTO profiles (user_id, hard_constraints, preferences) VALUES (?, '{}', ?)",
                                 (p["id"], json.dumps(pref, ensure_ascii=False)))
                teams.append((tid, hood, members))
    last = defaultdict(lambda: -99)
    start = date(2026, 1, 5)
    rows_neg, inputs = [], []
    for i in range(days):
        day = start + timedelta(days=i + (i // 5) * 2)  # 평일만
        weather = rng.choice(["맑음", "맑음", "흐림", "비"])
        for tid, hood, members in teams:
            here = [p for p in members if joined[p["id"]] <= i]
            if len(here) < 2:
                continue
            # 오늘의 취향 (숨은 취향 + 그날 기분, 20%는 입력 안 함). 숨은 효용에도 들어간다
            ans = {p["id"]: today_answers(rng, p, weather) for p in here}
            inputs += [(day.isoformat(), u, a) for u, a in ans.items() if a]
            gain = lambda p, r: utility(p, r, quality[r["id"]], ans[p["id"]], weather,
                                        i - last[(p["id"], r["id"])] if i - last[(p["id"], r["id"])] < 99 else None)
            # 팀은 다 같이 좋은 곳으로 간다 (협상 대신 숨은 효용 합 + 노이즈로 고름)
            r = max(hood, key=lambda r: sum(gain(p, r) for p in here) + rng.gauss(0, 1.5))
            sats = []
            for p in here:
                u = gain(p, r) + rng.gauss(0, 0.5)
                sats.append((p["id"], max(1, min(5, round(u)))))
                last[(p["id"], r["id"])] = i
            rows_neg.append((tid, day.isoformat(), weather, r["id"], [u for u, _ in sats], sats))
    with conn:
        conn.executemany("INSERT INTO daily_inputs (date, user_id, answers) VALUES (?, ?, ?)",
                         [(d, u, json.dumps(a, ensure_ascii=False)) for d, u, a in inputs])
        for tid, day, weather, rid, users, sats in rows_neg:
            nid = conn.execute(
                "INSERT INTO negotiations (participants, context, status, result_restaurant_id, source, team_id, created_at) "
                "VALUES (?, ?, 'agreed', ?, 'sim', ?, ?) RETURNING id",
                (json.dumps(users), json.dumps({"date": day, "weather": weather, "team": tid}), rid, tid,
                 f"{day} 03:00:00")).fetchone()[0]
            conn.executemany("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source) VALUES (?, ?, ?, 'sim')",
                             [(nid, u, s) for u, s in sats])
    conn.close()
    return {"joined": joined, "meals": len(rows_neg), "ratings": sum(len(x[5]) for x in rows_neg)}


def cf_scores(conn, X, days: list[str], use_today: bool = True) -> list[float]:
    """학습 행마다 cf_score. 그날 이전 별점, 그날까지 합류한 사람의 프로필, 그날까지의 오늘의 취향만 쓴다 (미래 정보 없음).
    오늘의 취향은 점심 전에 고르므로 그날 것까지 쓸 수 있다."""
    profiles = {r[0]: set(json.loads(r[1]).get("categories", [])) | set(json.loads(r[1]).get("tastes", []))
                for r in conn.execute("SELECT user_id, preferences FROM profiles")}
    chosen = defaultdict(list)  # 날짜 → [(사람, 고른 종류·맛)]
    if use_today:
        for r in conn.execute("SELECT date, user_id, answers FROM daily_inputs ORDER BY date"):
            chosen[r[0]].append((r[1], wanted_tags(json.loads(r[2])) & set(TAGS)))
    picks, asked = defaultdict(lambda: defaultdict(int)), defaultdict(int)
    restaurants = t.load_restaurants(conn)
    first = {}
    for r in t.labeled(conn, "sim"):
        first.setdefault(r["user_id"], r["day"])
    meals = defaultdict(list)
    for r in t.labeled(conn, "sim"):
        meals[r["day"]].append((r["user_id"], items_of(restaurants[r["rid"]]), r["satisfaction"]))
    tm, done, asked_days, out = TasteMap(), set(), set(), [0.0] * len(days)
    order = sorted(range(len(days)), key=lambda i: days[i])
    cur = None
    for i in order:
        d = days[i]
        if d != cur:  # 날이 바뀌면 전날까지의 별점·합류한 사람으로 다시 만든다
            for dd in sorted(x for x in meals if x < d and x not in done):
                for m in meals[dd]:
                    tm.add(*m)
                done.add(dd)
            for dd in sorted(x for x in chosen if x <= d and x not in asked_days):
                for u, tags in chosen[dd]:
                    asked[u] += 1
                    for g in tags:
                        picks[u][g] += 1
                asked_days.add(dd)
            # 좋아한다는 신호: 프로필에서 고른 것(1)과 오늘의 취향에서 고른 날의 비율 중 큰 값
            tm.profiles = {u: {it: max(1.0 if it in profiles.get(u, ()) else 0.0, picks[u].get(it, 0) / asked[u]
                                       if asked[u] else 0.0) for it in profiles.get(u, set()) | set(picks[u])}
                           for u in set(profiles) | set(picks) if first.get(u, "9999") <= d or u in picks}
            tm.fit()
            cur = d
        row = X.iloc[i]
        items = {row["category"], *(g for g in TAGS if row.get(f"tag_{g}") == 1)}
        out[i] = tm.score(row["user_id"], items)
    return out


def evaluate(db: str, joined: dict, use_today: bool = True) -> dict:
    conn = connect(db)
    X, y, days, _ = t.build_dataset(conn, "sim")
    X = X.assign(cf_score=cf_scores(conn, X, days, use_today))
    conn.close()
    cut = sorted(set(days))[int(len(set(days)) * 0.8)]
    tr, te = t.split_by_day(days, cut)
    Xtr, Xte, ytr, yte = X.iloc[tr], X.iloc[te], [y[i] for i in tr], [y[i] for i in te]
    base_cols = [c for c in X.columns if c != "cf_score"]
    base = t.fit(t.PARAMS, Xtr[base_cols], ytr)
    with_cf = t.fit(t.PARAMS, Xtr, ytr)
    preds = {"규칙": list(Xte["rule_score"]), "LightGBM": list(base.predict(Xte[base_cols])),
             "LightGBM + 협업 필터링": list(with_cf.predict(Xte))}
    users = list(Xte["user_id"])
    # 새 사람: 평가 구간에 처음 별점을 남긴 사람의 첫 NEW_FIRST끼
    seen_before = set(Xtr["user_id"])
    count = defaultdict(int)
    new_idx = []
    for j, u in enumerate(users):
        if u not in seen_before and count[u] < NEW_FIRST:
            new_idx.append(j)
            count[u] += 1
    out = {"rows": len(y), "test_rows": len(yte), "new_people": len(count), "new_rows": len(new_idx)}
    for name, p in preds.items():
        clipped = [min(5.0, max(1.0, v)) for v in p]
        pick = lambda xs: [xs[j] for j in new_idx]
        out[name] = {"mae": t.mae(clipped, yte), "pair": t.pair_accuracy(users, yte, clipped),
                     "new_mae": t.mae(pick(clipped), pick(yte)) if new_idx else None,
                     "new_pair": t.pair_accuracy(pick(users), pick(yte), pick(clipped)) if new_idx else None}
    return out


def run(seeds=(3, 5, 7), rhos=(0.8, 0.0), new_profile: bool = True, use_today: bool = True,
        keep: bool = False) -> list[dict]:
    results = []
    for rho in rhos:
        for s in seeds:
            db = f"lunch_cf_{s}_{int(rho * 10)}"
            g = generate(db, s, rho, new_profile=new_profile)
            r = evaluate(db, g["joined"], use_today) | {"seed": s, "rho": rho, "ratings": g["ratings"],
                                                        "new_profile": new_profile, "use_today": use_today}
            results.append(r)
            if not keep:
                drop_database(db)
    return results
