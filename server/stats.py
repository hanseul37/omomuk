"""팀 기록: 한 달 동안의 실제 협상으로 배지·자주 간 식당·정한 방식·주별 별점, 그리고 이번 주 명대사.
테스트 협상과 가상 팀(sim)은 세지 않는다. 사람별 별점은 비공개라 팀 평균만 보인다.

  배지     양보왕(양보 포인트), 설득왕(내 근거에 남이 설득됨), 고집왕(반대·절충안), 소원성취(내 1순위로 정해짐), 귓속말러
  명대사   금요일 점심 뒤 예약(lunch-quote)이 그 주 발언 중 하나를 LLM으로 고른다 (lunch quote로 직접도)
"""
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from string import Template

from pydantic import BaseModel

from server.llm.client import chat_json
from server.storage.db import ROOT
from server.storage.pg import PgConnection as Connection

BADGES = [  # (키, 이름, 그림, 설명)
    ("concede", "양보왕", "🕊️", "양보 포인트"),
    ("persuade", "설득왕", "🗣️", "내 근거에 설득된 횟수"),
    ("stubborn", "고집왕", "🪨", "반대·절충안"),
    ("wish", "소원성취", "🎯", "내 1순위로 정해진 날"),
    ("whisper", "귓속말러", "🤫", "반영된 귓속말"),
]
PERSUADER = re.compile(r"(?:^|; )([^;:]+?)님:")  # persuaded_by: "수아님: 우동 있음; 다 같이 보면 더 공평함"


def real_negotiations(conn: Connection, team: str, start: str, end: str) -> list:
    """그 팀의 [start, end) 날짜에 결과가 난 실제 협상."""
    return conn.execute(
        "SELECT id, participants, result_restaurant_id, status, rounds, context::jsonb ->> 'date' AS day "
        "FROM negotiations WHERE team_id = ? AND source = 'real' AND status IN ('agreed', 'decided') "
        "AND (context::jsonb ->> 'test') IS DISTINCT FROM 'true' "
        "AND context::jsonb ->> 'date' >= ? AND context::jsonb ->> 'date' < ? ORDER BY id", (team, start, end)).fetchall()


def month_range(month: str) -> tuple[str, str]:
    y, m = map(int, month.split("-"))
    return f"{y:04d}-{m:02d}-01", (f"{y + 1:04d}-01-01" if m == 12 else f"{y:04d}-{m + 1:02d}-01")


def week_of(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def team_stats(conn: Connection, team: str, month: str) -> dict:
    start, end = month_range(month)
    negs = real_negotiations(conn, team, start, end)
    ids = [n["id"] for n in negs]
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users WHERE team_id = ?", (team,))}
    by_name = {v: k for k, v in names.items()}
    counts = {k: Counter() for k, *_ in BADGES}
    if ids:
        for r in conn.execute("SELECT user_id, SUM(points) AS p FROM concessions WHERE negotiation_id = ANY(?) "
                              "GROUP BY user_id", (ids,)):
            counts["concede"][r["user_id"]] = float(r["p"])
        for r in conn.execute("SELECT raw FROM messages WHERE negotiation_id = ANY(?) AND agent <> 'mediator'", (ids,)):
            m = json.loads(r["raw"])
            if m["action"] in ("object", "counter_propose"):
                counts["stubborn"][m["agent"]] += 1
            for who in set(PERSUADER.findall(m.get("persuaded_by") or "")):
                if (uid := by_name.get(who.strip())) and uid != m["agent"]:
                    counts["persuade"][uid] += 1
        best = {}  # (협상, 사람) → 그 사람 예상 만족도 1위 식당
        for r in conn.execute("SELECT negotiation_id, user_id, restaurant_id, predicted_score FROM predictions "
                              "WHERE negotiation_id = ANY(?) AND role = 'serve'", (ids,)):
            k = (r["negotiation_id"], r["user_id"])
            if k not in best or r["predicted_score"] > best[k][1]:
                best[k] = (r["restaurant_id"], r["predicted_score"])
        result = {n["id"]: n["result_restaurant_id"] for n in negs}
        for (nid, uid), (rid, _) in best.items():
            if rid == result[nid]:
                counts["wish"][uid] += 1
        for r in conn.execute("SELECT user_id, COUNT(*) AS n FROM whispers WHERE negotiation_id = ANY(?) "
                              "AND used_round IS NOT NULL GROUP BY user_id", (ids,)):
            counts["whisper"][r["user_id"]] = r["n"]
    badges = []
    for key, title, emoji, desc in BADGES:
        c = {u: v for u, v in counts[key].items() if u in names and v > 0}
        if c:
            uid = max(c, key=lambda u: (c[u], names[u]))
            badges.append({"key": key, "title": title, "emoji": emoji, "desc": desc, "user_id": uid, "count": c[uid]})
    places = Counter(n["result_restaurant_id"] for n in negs)
    pnames = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM restaurants WHERE id = ANY(?)",
                                                        (list(places),))} if places else {}
    weekly = defaultdict(list)
    if ids:
        day = {n["id"]: n["day"] for n in negs}
        for r in conn.execute("SELECT negotiation_id, satisfaction FROM feedback WHERE negotiation_id = ANY(?)", (ids,)):
            weekly[week_of(day[r["negotiation_id"]])].append(r["satisfaction"])
    return {
        "month": month, "negotiations": len(negs), "agreed": sum(n["status"] == "agreed" for n in negs),
        "decided": sum(n["status"] == "decided" for n in negs),
        "avg_rounds": round(sum(n["rounds"] or 0 for n in negs) / len(negs), 1) if negs else None,
        "places": [{"name": pnames.get(r, r), "count": c} for r, c in places.most_common(3)],
        "weekly": [{"week": w, "avg": round(sum(v) / len(v), 2), "ratings": len(v)} for w, v in sorted(weekly.items())],
        "badges": badges, "quote": latest_quote(conn, team, end),
    }


def latest_quote(conn: Connection, team: str, before: str) -> dict | None:
    r = conn.execute("SELECT q.week, q.agent, q.reason, q.why, u.name FROM weekly_quotes q JOIN users u ON u.id = q.agent "
                     "WHERE q.team_id = ? AND q.week < ? ORDER BY q.week DESC LIMIT 1", (team, before)).fetchone()
    return dict(r) if r else None


class Pick(BaseModel):
    index: int
    why: str = ""


MAX_LINES = 80  # 한 주 발언이 많아도 프롬프트를 이만큼으로 (최근 것부터)


def pick_quote(conn: Connection, team: str, week: str) -> dict | None:
    """그 주(월요일 날짜) 발언 중 하나를 LLM으로 골라 저장한다. 규칙 발언(대체)은 문장 틀이 같아 뺀다. 발언이 없으면 None."""
    end = (date.fromisoformat(week) + timedelta(days=7)).isoformat()
    ids = [n["id"] for n in real_negotiations(conn, team, week, end)]
    if not ids:
        return None
    rows = conn.execute("SELECT m.negotiation_id, m.agent, m.raw, u.name FROM messages m JOIN users u ON u.id = m.agent "
                        "WHERE m.negotiation_id = ANY(?) AND m.agent <> 'mediator' AND m.fallback IS NULL "
                        "ORDER BY m.id DESC LIMIT ?", (ids, MAX_LINES)).fetchall()
    if not rows:
        return None
    said = [(r, json.loads(r["raw"])["reason"]) for r in rows]
    lines = "\n".join(f"{i}. {r['name']}: {text}" for i, (r, text) in enumerate(said))
    prompt = Template((ROOT / "prompts" / "quote.md").read_text(encoding="utf-8")).substitute(lines=lines)
    mock = Pick(index=max(range(len(said)), key=lambda i: len(said[i][1])), why="mock: 가장 긴 발언")

    def check(p: Pick) -> None:
        if not 0 <= p.index < len(said):
            raise ValueError(f"index는 0~{len(said) - 1} 중 하나다")
    pick, _ = chat_json("mediator", [{"role": "user", "content": prompt}], Pick, mock_obj=mock, check=check, name="명대사")
    r, text = said[pick.index]
    with conn:
        conn.execute("INSERT INTO weekly_quotes (team_id, week, negotiation_id, agent, reason, why) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (team_id, week) DO UPDATE SET negotiation_id = excluded.negotiation_id, "
                     "agent = excluded.agent, reason = excluded.reason, why = excluded.why",
                     (team, week, r["negotiation_id"], r["agent"], text, pick.why))
    return {"week": week, "agent": r["agent"], "name": r["name"], "reason": text, "why": pick.why}
