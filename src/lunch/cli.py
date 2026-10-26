import argparse
import sys

from lunch.negotiation.engine import run_negotiation
from lunch.storage.db import connect, init_db, seed


def main(argv=None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows에서 파이프로 받으면 cp949라 한글이 깨진다
    parser = argparse.ArgumentParser(prog="lunch")
    sub = parser.add_subparsers(dest="cmd", required=True)
    neg = sub.add_parser("negotiate", help="점심 협상을 실행한다")
    neg.add_argument("--users", required=True, help="쉼표로 구분한 user_id (예: u_jihoon,u_sua,u_minho)")
    neg.add_argument("--note", action="append", default=[], metavar="USER_ID=한마디", help="오늘의 한마디")
    neg.add_argument("--weather", help="날씨 (예: 비)")
    args = parser.parse_args(argv)

    if any("=" not in n for n in args.note):
        parser.error("--note 형식은 USER_ID=한마디")
    notes = dict(n.split("=", 1) for n in args.note)
    user_ids = [u.strip() for u in args.users.split(",") if u.strip()]

    conn = connect()
    init_db(conn)
    if conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 0:
        seed(conn)
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users")} | {"mediator": "중재자"}

    def show(m, s):
        score = f" ({m.score:g}점)" if m.score else ""
        print(f"[R{m.round}] {names.get(m.agent, m.agent)} {m.action} → "
              f"{s.candidates[m.target_restaurant_id]['name']}{score}: {m.reason}", flush=True)

    try:
        res = run_negotiation(conn, user_ids, notes, {"weather": args.weather} if args.weather else {},
                              on_message=show)
    except Exception as e:
        sys.exit(f"협상 실패: {e}")
    r = res["restaurant"]
    conceded = ", ".join(f"{names[u]} +{p:g}" for u, p in res["concessions"].items()) or "없음"
    print(f"\n결과 ({res['status']}, {res['rounds']}라운드): {r['name']} | {r['category']} | "
          f"{r['price']}원 | 도보 {r['walk_min']}분")
    print(f"양보: {conceded} | 토큰: {res['total_tokens']} | 협상 id: {res['id']}")
