import argparse
import sys
from datetime import datetime

import httpx

from lunch.daily import run_today
from lunch.negotiation.engine import run_negotiation
from lunch.kakao import KakaoError, import_to, settings
from lunch.storage.db import connect, data_dir, init_db, seed


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # Windows에서 파이프로 받으면 cp949라 한글이 깨진다
    parser = argparse.ArgumentParser(prog="lunch")
    sub = parser.add_subparsers(dest="cmd", required=True)
    neg = sub.add_parser("negotiate", help="참여자를 직접 지정해 협상한다")
    neg.add_argument("--users", required=True, help="쉼표로 구분한 user_id (예: u_jihoon,u_sua,u_minho)")
    neg.add_argument("--note", action="append", default=[], metavar="USER_ID=한마디", help="오늘의 한마디")
    neg.add_argument("--weather", help="날씨 (예: 비)")
    daily = sub.add_parser("run-today", help="오늘 취향을 입력한 사람들로 협상한다 (작업 스케줄러용)")
    daily.add_argument("--force", action="store_true", help="오늘 이미 돌았어도 다시 돈다")
    imp = sub.add_parser("import-restaurants", help="카카오 로컬 API로 회사 근처 음식점을 가져온다")
    imp.add_argument("--radius", type=int, help="반경(m). 기본은 LUNCH_RADIUS_M 또는 800")
    imp.add_argument("--retag", action="store_true", help="직접 고친 태그를 버리고 자동 태그로 다시 단다")
    sim = sub.add_parser("simulate", help="가상 팀원으로 협상·만족도 데이터(source=sim)를 만든다 (LLM 호출 없음)")
    sim.add_argument("--days", type=int, default=2000, help="시뮬레이션할 평일 수 (6개월치는 약 130)")
    sim.add_argument("--team", type=int, default=6, help="가상 팀원 수")
    sim.add_argument("--seed", type=int, default=0)
    sim.add_argument("--db", default="data/sim.db", help="결과 DB. 있으면 지우고 새로 만든다")
    args = parser.parse_args(argv)
    if args.cmd == "import-restaurants":
        return import_restaurants(args)
    if args.cmd == "simulate":
        return simulate_cmd(args)

    conn = connect()
    init_db(conn)
    seed(conn)
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users")} | {"mediator": "중재자"}

    def show(m, s):
        score = f" ({m.score:g}점)" if m.score else ""
        print(f"[R{m.round}] {names.get(m.agent, m.agent)} {m.action} → "
              f"{s.candidates[m.target_restaurant_id]['name']}{score}: {m.reason}", flush=True)

    print(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} lunch {args.cmd}", flush=True)
    try:
        if args.cmd == "run-today":
            res, info = run_today(conn, force=args.force, on_message=show)
            print(info)
            if res is None:
                return
        else:
            if any("=" not in n for n in args.note):
                parser.error("--note 형식은 USER_ID=한마디")
            notes = dict(n.split("=", 1) for n in args.note)
            user_ids = [u.strip() for u in args.users.split(",") if u.strip()]
            res = run_negotiation(conn, user_ids, notes, {"weather": args.weather} if args.weather else {},
                                  on_message=show)
    except Exception as e:
        sys.exit(f"협상 실패: {e}")
    r = res["restaurant"]
    conceded = ", ".join(f"{names[u]} +{p:g}" for u, p in res["concessions"].items()) or "없음"
    print(f"\n결과 ({res['status']}, {res['rounds']}라운드): {r['name']} | {r['category']} | "
          f"도보 {r['walk_min']}분")
    print(f"양보: {conceded} | 토큰: {res['total_tokens']} | 협상 id: {res['id']}")


def simulate_cmd(args) -> None:
    from lunch.simulate import simulate
    try:
        s = simulate(args.db, days=args.days, team_size=args.team, seed_=args.seed)
    except (ValueError, OSError) as e:
        sys.exit(f"시뮬레이션 실패: {e}")
    if not s["labels"]:
        sys.exit("만족도 라벨이 하나도 만들어지지 않았어요.")
    print(f"협상 {s['negotiations']}건 (조건 맞는 식당이 없어 건너뜀 {s['skipped']}일), 만족도 라벨 {s['labels']}건 → {s['db']}")
    print(f"평균 만족도 {s['mean']:.2f} | 오차(MAE): 규칙 기반 {s['rule_mae']:.3f}, 평균값 예측 {s['mean_mae']:.3f}")
    print("사람별 평균: " + ", ".join(f"{n} {v:.2f}" for n, v in s["per_user"].items()))


def import_restaurants(args) -> None:
    path = data_dir() / "restaurants.json"
    try:
        cfg = settings()
        if args.radius:
            cfg["radius_m"] = args.radius
        restaurants = import_to(path, retag=args.retag, **cfg)
    except (KakaoError, httpx.HTTPError, ValueError, OSError) as e:
        sys.exit(f"가져오기 실패: {e}")
    conn = connect()
    init_db(conn)
    seed(conn)
    by_cat = {}
    for r in restaurants:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    print(f"반경 {cfg['radius_m']}m 음식점 {len(restaurants)}곳 → {path}")
    print("분류: " + ", ".join(f"{c} {n}" for c, n in sorted(by_cat.items(), key=lambda kv: -kv[1])))
    seafood = sum("해산물" in r["tags"] for r in restaurants)
    print(f"해산물 태그 {seafood}곳. 태그는 자동 추정이라 알레르기 관련 태그는 꼭 확인하세요.")
