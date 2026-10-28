import json
import sqlite3
from datetime import date

from lunch.llm.client import model_name
from lunch.negotiation.agents import agent_message, prompt_version
from lunch.negotiation.mediator import decide
from lunch.negotiation.protocol import Message, State
from lunch.predictor.interface import Predictor, get_predictor
from lunch.preferences import walk_limit
from lunch.storage.db import attach_menus

MAX_ROUNDS = 5       # 1라운드(선호 제출) 뒤 협상 라운드 수
MAX_CANDIDATES = 7
SHORTLIST = 3
AGREE_ACTIONS = {"propose", "support", "concede", "counter_propose"}  # 모두 같은 곳을 가리키면 합의


def load_users(conn: sqlite3.Connection, user_ids: list[str]) -> dict[str, dict]:
    rows = conn.execute(
        f"SELECT * FROM users JOIN profiles ON profiles.user_id = users.id "
        f"WHERE users.id IN ({','.join('?' * len(user_ids))})", user_ids).fetchall()
    found = {r["id"]: dict(r) for r in rows}
    missing = [u for u in user_ids if u not in found]
    if missing:
        raise ValueError(f"프로필이 없는 사용자: {missing}")
    for u in found.values():
        for k in ("hard_constraints", "preferences", "private"):
            u[k] = json.loads(u[k])
    return {u: found[u] for u in user_ids}


def violates(user: dict, restaurant: dict) -> bool:
    hc = user["hard_constraints"]
    banned = set(hc.get("allergies", [])) | set(hc.get("never", []))
    return bool(banned & (set(restaurant["tags"]) | {restaurant["category"]}))


def filter_candidates(conn: sqlite3.Connection, users: dict[str, dict],
                      answers: dict[str, dict] | None = None) -> list[dict]:
    # 거리는 오늘 입력한 사람 중 가장 짧은 값. 아무도 입력하지 않으면 제한 없음.
    limits = [w for uid in users if (w := walk_limit((answers or {}).get(uid, {}))) is not None]
    rows = conn.execute("SELECT * FROM restaurants WHERE is_active = 1 AND walk_min <= ? ORDER BY id",
                        (min(limits, default=10**6),))
    restaurants = [dict(r, tags=json.loads(r["tags"])) for r in rows]
    # 하드 제약은 식당 기본 태그로만 거른다. 메뉴판은 팀원이 쌓는 정보라 빠진 메뉴가 있을 수 있다.
    ok = {r["id"]: r for r in restaurants if not any(violates(u, r) for u in users.values())}
    return list(attach_menus(conn, ok).values())


def recent_points(conn: sqlite3.Connection, user_ids: list[str], as_of: str | None = None) -> dict[str, float]:
    # as_of(협상 날짜) 기준 최근 14일. 시뮬레이터는 과거 날짜로 돌아서 현재 시각을 쓰면 안 된다.
    rows = conn.execute(
        f"SELECT user_id, SUM(points) FROM concessions WHERE created_at >= datetime(?, '-14 days') "
        f"AND user_id IN ({','.join('?' * len(user_ids))}) GROUP BY user_id", [as_of or "now", *user_ids])
    return {r[0]: r[1] for r in rows}


def run_negotiation(conn: sqlite3.Connection, user_ids: list[str], notes: dict[str, str] | None = None,
                    context: dict | None = None, source: str = "real", predictor: Predictor | None = None,
                    on_message=None, answers: dict[str, dict] | None = None) -> dict:
    answers = answers or {}
    notes = notes or {u: a["note"] for u, a in answers.items() if a.get("note")}
    context = {"weekday": date.today().strftime("%a")} | (context or {})
    predictor = predictor or get_predictor(conn)
    users = load_users(conn, user_ids)
    llm_models = {"agent": model_name("agent"), "mediator": model_name("mediator")}
    with conn:
        nid = conn.execute(
            "INSERT INTO negotiations (participants, context, prompt_version, predictor_version, llm_models, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (json.dumps(user_ids), json.dumps(context, ensure_ascii=False), prompt_version(),
             predictor.version, json.dumps(llm_models), source)).lastrowid
        conn.executemany("INSERT INTO daily_notes (negotiation_id, user_id, note) VALUES (?, ?, ?)",
                         [(nid, u, n) for u, n in notes.items() if n])

    rnd, total_tokens = 0, 0

    def log(msg: Message, usage: dict) -> None:
        nonlocal total_tokens
        total_tokens += usage["tokens_in"] + usage["tokens_out"]
        s.history.append(msg)
        with conn:
            conn.execute(
                "INSERT INTO messages (negotiation_id, round, agent, action, target_restaurant_id, score, reason, "
                "concession, raw, tokens_in, tokens_out, latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (nid, msg.round, msg.agent, msg.action, msg.target_restaurant_id, msg.score, msg.reason,
                 msg.concession, msg.model_dump_json(), usage["tokens_in"], usage["tokens_out"],
                 usage["latency_ms"]))
        if on_message:
            on_message(msg, s)

    try:
        candidates = filter_candidates(conn, users, answers)
        if not candidates:
            raise ValueError("거리·하드 제약을 만족하는 식당이 없다")
        preds = predictor.predict(user_ids, [r["id"] for r in candidates],
                                  context | {"notes": notes, "answers": answers})
        candidates = sorted(candidates, key=lambda r: sum(preds[(u, r["id"])] for u in user_ids),
                            reverse=True)[:MAX_CANDIDATES]
        with conn:
            conn.executemany(
                "INSERT INTO predictions (negotiation_id, user_id, restaurant_id, predicted_score, model_version) "
                "VALUES (?, ?, ?, ?, ?)",
                [(nid, u, r["id"], preds[(u, r["id"])], predictor.version) for u in user_ids for r in candidates])
        s = State(users, {r["id"]: r for r in candidates}, preds, recent_points(conn, user_ids, context.get("date")), notes, answers)
        s.shortlist = sorted(s.candidates, key=s.group_score, reverse=True)[:SHORTLIST]

        for rnd in range(1, MAX_ROUNDS + 2):
            said = []
            for uid in user_ids:
                msg, usage = agent_message(uid, rnd, s)
                if msg.action == "veto":
                    # 후보는 이미 하드 제약으로 걸렀으므로 정당한 veto가 있을 수 없다.
                    msg = msg.model_copy(update={"action": "object"})
                log(msg, usage)
                said.append(msg)
            targets = {m.target_restaurant_id for m in said}
            if len(targets) == 1 and all(m.action in AGREE_ACTIONS for m in said):
                result, status = targets.pop(), "agreed"
                break
        else:
            msg, usage = decide(s, rnd)
            log(msg, usage)
            result, status = msg.target_restaurant_id, "decided"

        first = {m.agent: m.target_restaurant_id for m in s.history if m.round == 1}
        concessions = {u: 0.5 if s.ranked(u)[1:2] == [result] else 1.0
                       for u in user_ids if first[u] != result}
        with conn:
            conn.executemany("INSERT INTO concessions (user_id, negotiation_id, points) VALUES (?, ?, ?)",
                             [(u, nid, p) for u, p in concessions.items()])
            conn.execute("UPDATE negotiations SET status = ?, result_restaurant_id = ?, rounds = ?, total_tokens = ?, "
                         "context = ? WHERE id = ?",
                         (status, result, rnd, total_tokens,
                          json.dumps(context | {"shortlist": s.shortlist}, ensure_ascii=False), nid))
    except Exception:
        with conn:
            conn.execute("UPDATE negotiations SET status = 'failed', rounds = ?, total_tokens = ? WHERE id = ?",
                         (rnd, total_tokens, nid))
        raise
    return {"id": nid, "status": status, "restaurant": s.candidates[result], "rounds": rnd,
            "concessions": concessions, "total_tokens": total_tokens}
