"""3단계 시뮬레이터: 숨은 취향을 가진 가상 팀원으로 협상·만족도 데이터(source=sim)를 만든다.

목적은 4~7단계 학습·재학습 파이프라인 검증이다. 가상 취향은 무작위라 우리 팀 입맛과 무관하므로,
실제 예측에 쓰는 모델은 source=real 데이터로만 학습한다.
"""
import json
import math
import os
import random
from datetime import date, timedelta
from pathlib import Path

from lunch.negotiation.engine import run_negotiation
from lunch.predictor.interface import get_predictor
from lunch.preferences import AVOID_CATEGORIES, QUESTIONS, avoided, wanted_tags
from lunch.storage.db import ROOT, connect, init_db, seed

TAGS = ["국물", "해장", "면", "밥", "빵", "고기", "해산물", "매운맛", "샐러드", "가벼움", "저칼로리", "담백", "기름진",
        "든든", "가성비"]
STYLES = ["peacemaker", "negotiator", "stubborn"]
WEATHER = ["맑음", "맑음", "흐림", "비"]
NAMES = ["가온", "나래", "다솜", "라온", "마루", "바다", "사랑", "아라"]
OPTIONS = {q["id"]: q["options"] for q in QUESTIONS}
NOISE = 0.5           # 같은 사람이 같은 곳을 먹어도 날마다 만족도가 흔들리는 정도
BORED_DAYS = 10       # 이 기간(영업일) 안에 같은 곳을 또 가면 덜 만족한다


def make_team(rng: random.Random, size: int, categories: list[str]) -> list[dict]:
    """가상 팀원. hidden은 만족도를 정하는 숨은 취향이고, 프로필에는 그 일부만 노이즈를 섞어 적는다."""
    team = []
    for i in range(size):
        hidden = {"categories": {c: rng.gauss(0, 0.7) for c in categories},
                  "tags": {t: rng.gauss(0, 0.5) for t in TAGS},
                  "walk_cost": rng.uniform(0.03, 0.12),   # 걷는 1분당 감점
                  "boredom": rng.uniform(0.3, 1.2)}
        noisy = lambda d: sorted(d, key=lambda k: d[k] + rng.gauss(0, 0.4), reverse=True)
        team.append({
            "id": f"s_{i + 1:02d}", "name": NAMES[i] if i < len(NAMES) else f"가상{i + 1}",
            "negotiation_style": rng.choice(STYLES), "hidden": hidden,
            "hard_constraints": {"allergies": ["해산물"] if rng.random() < 0.15 else [], "never": []},
            "preferences": {"categories": noisy(hidden["categories"])[:2],
                            "tastes": [t for t in noisy(hidden["tags"])[:3] if hidden["tags"][t] > 0]},
        })
    return team


def today_answers(rng: random.Random, p: dict, weather: str) -> dict:
    """오늘의 취향 입력. 숨은 취향 + 그날 기분(노이즈). 20%는 아무것도 입력하지 않는다."""
    if rng.random() < 0.2:
        return {}
    h = p["hidden"]
    mood = {t: h["tags"][t] + rng.gauss(0, 0.6) + (0.5 if weather == "비" and t == "국물" else 0) for t in TAGS}
    a = {"kinds": sorted(OPTIONS["kinds"], key=mood.get, reverse=True)[:rng.choice([1, 2])]}
    if tastes := [t for t in OPTIONS["tastes"] if mood[t] > 0.5]:
        a["tastes"] = tastes
    if rng.random() < 0.5:
        a["amount"] = rng.choice(OPTIONS["amount"])
    if rng.random() < 0.3:
        a["avoid"] = [min(OPTIONS["avoid"],
                          key=lambda o: min(h["categories"].get(c, 0) for c in AVOID_CATEGORIES[o]))]
    if rng.random() < 0.6:
        w = h["walk_cost"]
        a["walk"] = "5분" if w > 0.1 else "10분" if w > 0.07 else rng.choice(["15분", "상관 없음"])
    return a


def utility(p: dict, r: dict, quality: float, answers: dict, weather: str, days_since: int | None) -> float:
    """숨은 효용 (노이즈 전). 규칙 기반 예측기가 모르는 식당 맛·거리·질림이 들어 있다."""
    h = p["hidden"]
    tags = set(r["tags"]) & set(TAGS)
    u = 3 + h["categories"].get(r["category"], 0) + quality
    u += sum(h["tags"][t] for t in tags) / math.sqrt(max(1, len(tags)))
    u += 0.8 * len(tags & wanted_tags(answers)) - (1.5 if avoided(answers, r["category"], r["tags"]) else 0)
    u -= h["walk_cost"] * r["walk_min"] * (2 if weather == "비" else 1)
    if days_since is not None and days_since < BORED_DAYS:
        u -= h["boredom"] * (1 - days_since / BORED_DAYS)
    return u


def weekdays_until_yesterday(n: int) -> list[date]:
    out, d = [], date.today()
    while len(out) < n:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return out[::-1]


def simulate(db_path, days: int = 2000, team_size: int = 6, seed_: int = 0, predictor: str = "rule",
             loaded=None, drift_at: int | None = None, hook=None, every: int = 20) -> dict:
    """loaded=(모델, 버전)을 주면 그 모델로 협상한다 (재학습 파이프라인의 시스템 관문이 challenger를 시험할 때).
    drift_at: 이 날(순번)부터 가상 팀원의 숨은 취향을 새로 뽑는다 (드리프트 주입, 프로필은 그대로).
    hook(conn, i, day): every일마다 부른다. (모델, 버전)을 돌려주면 그 모델로 바꿔 협상한다 (모니터링 실험)."""
    os.environ["LLM_PROVIDER"] = "mock"  # 대량 실행은 규칙 기반 협상만 쓴다 (LLM 호출 0회)
    rng = random.Random(seed_)
    path = Path(db_path) if Path(db_path).is_absolute() else ROOT / db_path
    if path.exists():
        path.unlink()  # seed로 언제든 다시 만들 수 있어서 매번 새로 만든다
    conn = connect(path)
    conn.execute("PRAGMA synchronous = OFF")  # 수만 번 커밋하므로. 중간에 꺼지면 다시 돌리면 된다
    init_db(conn)
    seed(conn)
    restaurants = [dict(r, tags=json.loads(r["tags"]))
                   for r in conn.execute("SELECT * FROM restaurants WHERE is_active = 1 ORDER BY id")]
    if not restaurants:
        raise ValueError("식당이 없어요. 먼저 lunch import-restaurants 를 실행하세요.")
    by_id = {r["id"]: r for r in restaurants}
    quality = {r["id"]: rng.gauss(0, 0.6) for r in restaurants}
    team = make_team(rng, team_size, sorted({r["category"] for r in restaurants}))
    with conn:
        for p in team:
            conn.execute("INSERT INTO users (id, name, negotiation_style) VALUES (?, ?, ?)",
                         (p["id"], p["name"], p["negotiation_style"]))
            conn.execute("INSERT INTO profiles (user_id, hard_constraints, preferences) VALUES (?, ?, ?)",
                         (p["id"], json.dumps(p["hard_constraints"], ensure_ascii=False),
                          json.dumps(p["preferences"], ensure_ascii=False)))
    path.with_suffix(".truth.json").write_text(
        json.dumps({"seed": seed_, "team": team, "quality": quality}, ensure_ascii=False, indent=1), encoding="utf-8")

    if predictor == "ml" or loaded:  # 기본은 레지스트리의 lunch-sim champion
        from lunch.predictor.lgbm import LGBMPredictor
        predictor = LGBMPredictor(conn, "sim", loaded=loaded)
    else:
        predictor = get_predictor(conn)
    last_visit: dict[tuple[str, str], int] = {}
    skipped = 0
    for i, d in enumerate(weekdays_until_yesterday(days)):
        day, weather = d.isoformat(), rng.choice(WEATHER)
        if i == drift_at:
            for p in team:
                h = p["hidden"]
                h["categories"] = {c: rng.gauss(0, 0.7) for c in h["categories"]}
                h["tags"] = {t: rng.gauss(0, 0.5) for t in TAGS}
        if hook and i and i % every == 0 and (new := hook(conn, i, day)):
            from lunch.predictor.lgbm import LGBMPredictor
            predictor = LGBMPredictor(conn, "sim", loaded=new)
        members = rng.sample(team, rng.randint(min(3, team_size), team_size))
        ids = [p["id"] for p in members]
        answers = {p["id"]: a for p in members if (a := today_answers(rng, p, weather))}
        try:
            res = run_negotiation(conn, ids, context={"date": day, "weekday": d.strftime("%a"), "weather": weather},
                                  source="sim", predictor=predictor, answers=answers)
        except ValueError:  # 오늘 조건을 다 만족하는 식당이 없는 날
            skipped += 1
            continue
        r = by_id[res["restaurant"]["id"]]
        stamp = f"{day} 12:00:00"
        with conn:
            for p in members:
                gap = i - last_visit[(p["id"], r["id"])] if (p["id"], r["id"]) in last_visit else None
                u = utility(p, r, quality[r["id"]], answers.get(p["id"], {}), weather, gap)
                sat = max(1, min(5, round(u + rng.gauss(0, NOISE))))
                conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source) "
                             "VALUES (?, ?, ?, 'sim')", (res["id"], p["id"], sat))
                last_visit[(p["id"], r["id"])] = i
            conn.executemany("INSERT INTO daily_inputs (date, user_id, answers, updated_at) VALUES (?, ?, ?, ?)",
                             [(day, u, json.dumps(a, ensure_ascii=False), stamp) for u, a in answers.items()])
            # 엔진은 현재 시각으로 기록하므로 시뮬레이션 날짜로 옮긴다 (양보 포인트 14일 창이 이 값을 본다).
            conn.execute("UPDATE negotiations SET created_at = ? WHERE id = ?", (stamp, res["id"]))
            for table in ("messages", "predictions", "feedback", "concessions"):
                conn.execute(f"UPDATE {table} SET created_at = ? WHERE negotiation_id = ?", (stamp, res["id"]))
    summary = report(conn)
    conn.close()
    return summary | {"skipped": skipped, "db": str(path), "predictor": predictor.version}


def report(conn) -> dict:
    """만족도 라벨 수와, 규칙 기반 예측이 실제(가상) 만족도를 얼마나 맞히는지. 4단계 모델이 넘어야 할 기준선."""
    rows = conn.execute(
        "SELECT u.name, f.satisfaction, p.predicted_score FROM feedback f "
        "JOIN negotiations n ON n.id = f.negotiation_id JOIN users u ON u.id = f.user_id "
        "JOIN predictions p ON p.negotiation_id = f.negotiation_id AND p.user_id = f.user_id AND p.role = 'serve' "
        "AND p.restaurant_id = n.result_restaurant_id WHERE f.source = 'sim'").fetchall()
    if not rows:
        return {"negotiations": 0, "labels": 0}
    # 예측 오차는 규칙 기반 점수로 본다 (ML로 돌렸으면 ML 점수). 이름은 호환을 위해 rule_mae로 둔다.
    sats = [r[1] for r in rows]
    mean = sum(sats) / len(sats)
    per_user: dict[str, list[int]] = {}
    for name, sat, _ in rows:
        per_user.setdefault(name, []).append(sat)
    return {
        "negotiations": conn.execute("SELECT COUNT(*) FROM negotiations WHERE source = 'sim' "
                                     "AND status IN ('agreed', 'decided')").fetchone()[0],
        "labels": len(rows), "mean": mean,
        "rule_mae": sum(abs(s - p) for _, s, p in rows) / len(rows),
        "mean_mae": sum(abs(s - mean) for s in sats) / len(sats),  # 평균값만 찍는 예측의 오차
        "per_user": {n: sum(v) / len(v) for n, v in per_user.items()},
    }
