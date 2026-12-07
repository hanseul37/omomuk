import json
from datetime import date

from server.llm import tracing
from server.llm.client import model_name, provider
from server.negotiation.agents import agent_message, prompt_version
from server.negotiation.mediator import decide
from server.negotiation.persuasion import compromise, objectors
from server.negotiation.protocol import Message, State
from server.predictor.interface import Predictor, get_predictor
from server.preferences import CHARACTER_STYLE, POLARIZING, avoided, hard_avoid, has_other_menu, walk_limit
from server.ml.features import FEATURE_VERSION, FeatureBuilder, dump_row, today as features_today
from server.storage.db import (attach_menus, closed_on, confirmed_visits, rating_details, take_whisper, team_restaurants,
                               ts)
from server.storage.pg import PgConnection as Connection

MAX_ROUNDS = 5       # 1라운드(선호 제출) 뒤 협상 라운드 수
MAX_CANDIDATES = 9
PER_CATEGORY = 2     # 후보가 짬뽕집 여섯 곳처럼 한 분류로 쏠리지 않게
SHORTLIST = 3
FRESH_DAYS = 14      # 실제로 간 곳은 이 기간 동안 덜 추천한다 (FRESH_PENALTY × (1 − 지난 날/14): 어제 −1.39, 14일 뒤 0)
FRESH_PENALTY = 1.5
AGREE_ACTIONS = {"propose", "support", "concede", "counter_propose"}  # 모두 같은 곳을 가리키면 합의


def load_users(conn: Connection, user_ids: list[str]) -> dict[str, dict]:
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
    if len({u["team_id"] for u in found.values()}) > 1:
        raise ValueError("다른 팀 사람끼리는 협상할 수 없어요")
    return {u: found[u] for u in user_ids}


def violates(user: dict, restaurant: dict) -> bool:
    hc = user["hard_constraints"]
    banned = set(hc.get("allergies", [])) | set(hc.get("never", []))
    hit = banned & (set(restaurant["tags"]) | {restaurant["category"]})
    # 호불호 음식만 싫은 거라면 메뉴판에 다른 메뉴가 있을 때 갈 수 있다 (순댓국집의 고기국밥). 알레르기는 예외 없음.
    if hit and hit <= set(POLARIZING) and not hit & set(hc.get("allergies", [])):
        return not has_other_menu(restaurant.get("menus", []), hit)
    return bool(hit)


def filter_candidates(conn: Connection, users: dict[str, dict],
                      answers: dict[str, dict] | None = None, day: str | None = None) -> list[dict]:
    # 거리는 오늘 입력한 사람 중 가장 짧은 값. 아무도 입력하지 않으면 제한 없음. 걷는 시간은 그 팀 회사 기준.
    limits = [w for uid in users if (w := walk_limit((answers or {}).get(uid, {}))) is not None]
    team = next(iter(users.values()))["team_id"]
    rows = [r for r in team_restaurants(conn, team, active=True) if r["walk_min"] <= min(limits, default=10**6)]
    closed = closed_on(conn, day) if day else set()  # 정기 휴무 요일
    restaurants = attach_menus(conn, {r["id"]: dict(r, tags=json.loads(r["tags"])) for r in rows if r["id"] not in closed})
    # 하드 제약은 식당 기본 태그로 거른다 (메뉴판은 빠진 메뉴가 있을 수 있다). 호불호 음식만 메뉴판 예외를 둔다.
    # 오늘 피하고 싶다고 고른 음식도 도보 제한처럼 뺀다 (감점만 하면 다수가 원할 때 그대로 정해진다).
    today = answers or {}
    return [r for r in restaurants.values() if not any(violates(u, r) for u in users.values())
            and not any(avoided(a := today.get(uid, {}), r["category"], r["tags"]) and hard_avoid(a) for uid in users)
            # 저녁 위주 식당(고깃집 구이·양꼬치 등)은 메뉴판에 점심 메뉴가 있을 때만 후보
            and not ("저녁" in r["tags"] and not has_other_menu(r["menus"], {"저녁"}))]


def recommend_scores(conn: Connection, preds: dict, user_ids: list[str], day: str) -> dict:
    """추천 점수 = 예상 만족도 − 최근 방문 감점. 예상 만족도(얼마나 좋아할지)는 그대로 기록하고,
    "좋아하지만 며칠 전에 갔으니 오늘은 덜"은 추천 단계에서 따로 뺀다 (지난 별점과 섞여 희석되지 않게)."""
    visits = confirmed_visits(conn, user_ids, day, FRESH_DAYS)
    out = dict(preds)
    for (u, r), last in visits.items():
        if (u, r) in out:
            out[(u, r)] -= FRESH_PENALTY * max(0.0, 1 - (date.fromisoformat(day) - date.fromisoformat(last)).days / FRESH_DAYS)
    return out


def pick_candidates(candidates: list[dict], user_ids: list[str], preds: dict, unseen: set[str] = frozenset()) -> list[dict]:
    """각자 가장 원하는 곳(3명 이하면 2곳, 그 이상이면 1곳)을 먼저 넣고, 나머지는 그룹 점수 순으로 채운다.
    그룹 점수로만 뽑으면 소수 취향(예: 혼자 빵)이 후보에 아예 없어서 에이전트가 할 말이 없어진다.
    unseen(아무도 별점을 준 적 없는 곳)이 후보에 없으면 마지막 한 자리를 그중 그룹 점수 1위로 채운다:
    가 본 곳만 점수가 확실해 후보가 점점 아는 곳으로 쏠리는 것을 막는다."""
    group = lambda r: sum(preds[(u, r["id"])] for u in user_ids)
    per_user = 2 if len(user_ids) <= 3 else 1
    picked: dict[str, dict] = {}
    for u in user_ids:
        for r in sorted(candidates, key=lambda r: preds[(u, r["id"])], reverse=True)[:per_user]:
            picked[r["id"]] = r
    per_cat: dict[str, int] = {}
    for r in picked.values():
        per_cat[r["category"]] = per_cat.get(r["category"], 0) + 1
    fresh = [r for r in sorted(candidates, key=group, reverse=True) if r["id"] in unseen]
    reserve = 1 if fresh and not any(r in unseen for r in picked) else 0
    for r in sorted(candidates, key=group, reverse=True):
        if len(picked) >= MAX_CANDIDATES - reserve:
            break
        if r["id"] not in picked and per_cat.get(r["category"], 0) < PER_CATEGORY:
            picked[r["id"]] = r
            per_cat[r["category"]] = per_cat.get(r["category"], 0) + 1
    if reserve:  # 남겨 둔 자리: 그새 새로운 곳이 들어왔으면 그룹 점수 다음 곳으로 채운다
        rest = fresh if not any(r in unseen for r in picked) else sorted(candidates, key=group, reverse=True)
        if nxt := next((r for r in rest if r["id"] not in picked), None):
            picked[nxt["id"]] = nxt
    return sorted(picked.values(), key=group, reverse=True)


def shortlist_after_proposals(s: State, proposals: list[Message]) -> list[str]:
    """압축 후보: 1라운드 제안을 많이 받은 곳(동점은 그룹 점수) SHORTLIST-1곳 + 그룹 점수 1위(절충안 후보).
    그룹 점수로만 압축하면 각자 제안한 곳이 2라운드에서 바로 사라져 1라운드가 형식이 된다."""
    count = {r: sum(m.target_restaurant_id == r for m in proposals) for r in s.candidates}
    by_votes = sorted((r for r in s.candidates if count[r]), key=lambda r: (-count[r], -s.group_score(r)))
    by_group = sorted(s.candidates, key=s.group_score, reverse=True)
    picked = list(dict.fromkeys(by_votes[:SHORTLIST - 1] + by_group[:1]))
    return list(dict.fromkeys(picked + by_group))[:SHORTLIST]


def recent_points(conn: Connection, user_ids: list[str], as_of: str | None = None) -> dict[str, float]:
    # as_of(협상 날짜) 기준 최근 14일. 시뮬레이터는 과거 날짜로 돌아서 현재 시각을 쓰면 안 된다.
    rows = conn.execute(
        f"SELECT user_id, SUM(points) FROM concessions WHERE created_at >= ? "
        f"AND user_id IN ({','.join('?' * len(user_ids))}) GROUP BY user_id", [ts(as_of, -14), *user_ids])
    return {r[0]: r[1] for r in rows}


def log_predictions(conn, nid: int, predictor, source: str, user_ids, rids, preds: dict, context: dict) -> None:
    """예측 점수와 그때 쓴 피처를 함께 남긴다. 예측기가 규칙 기반이어도 피처를 남겨서 나중 학습 데이터가 된다.
    피처 계산기는 예측기에 붙여 두고 다시 쓴다 (History를 처음부터 다시 읽지 않게)."""
    fb = getattr(predictor, "features", None)
    if fb is None:
        fb = predictor.features = FeatureBuilder(conn, source)
    rows = fb.rows(user_ids, rids, context)
    with conn:
        conn.executemany(
            "INSERT INTO predictions (negotiation_id, user_id, restaurant_id, predicted_score, model_version, features, "
            "feature_version, role) VALUES (?, ?, ?, ?, ?, ?, ?, 'serve')",
            [(nid, u, r, preds[(u, r)], predictor.version, dump_row(rows[(u, r)]), FEATURE_VERSION)
             for u in user_ids for r in rids])
        if shadow := getattr(predictor, "last_shadow", None):  # shadow 모델 점수: 협상엔 안 쓰고 비교용으로만
            version, scores = shadow
            conn.executemany(
                "INSERT INTO predictions (negotiation_id, user_id, restaurant_id, predicted_score, model_version, "
                "features, feature_version, role) VALUES (?, ?, ?, ?, ?, ?, ?, 'shadow')",
                [(nid, u, r, scores[(u, r)], version, dump_row(rows[(u, r)]), FEATURE_VERSION)
                 for u in user_ids for r in rids])


def run_negotiation(conn: Connection, user_ids: list[str], notes: dict[str, str] | None = None,
                    context: dict | None = None, source: str = "real", predictor: Predictor | None = None,
                    on_message=None, answers: dict[str, dict] | None = None, on_start=None) -> dict:
    """on_start(협상 id): 협상 행이 생기는 즉시 부른다 (워커가 진행 상황을 API에 알릴 때).
    실제 LLM으로 돌 때는 협상 하나가 Langfuse trace 하나가 된다 (가상 팀 시뮬레이션·mock은 추적하지 않는다)."""
    if provider() == "mock":
        return _run_negotiation(conn, user_ids, notes, context, source, predictor, on_message, answers, on_start)
    try:
        with tracing.observe("negotiation", as_type="agent", input={"users": user_ids, "answers": answers or {}},
                             metadata={"source": source, "prompt_version": prompt_version()}) as trace:
            res = _run_negotiation(conn, user_ids, notes, context, source, predictor, on_message, answers, on_start)
            tracing.update(trace, output={"status": res["status"], "rounds": res["rounds"],
                                          "restaurant": res["restaurant"]["name"]},
                           metadata={"negotiation_id": res["id"], "source": source, "prompt_version": prompt_version()})
        return res
    finally:  # 협상 span이 닫힌 뒤에 보낸다 (워커는 작업마다 프로세스가 끝나서, 늦게 닫힌 span은 사라진다)
        tracing.flush()


def _run_negotiation(conn, user_ids, notes, context, source, predictor, on_message, answers, on_start) -> dict:
    answers = answers or {}
    notes = notes or {u: a["note"] for u, a in answers.items() if a.get("note")}
    context = context or {}
    # 요일은 협상하는 날짜 기준 (실행한 날이 아니라). 날짜가 없으면 오늘(팀 시간)
    context = {"weekday": date.fromisoformat(context.get("date") or features_today()).strftime("%a")} | context
    predictor = predictor or get_predictor(conn)
    users = load_users(conn, user_ids)
    team = next(iter(users.values()))["team_id"]
    context = context | {"team": team}  # 예측·피처가 그 팀 회사 기준 걷는 시간을 쓰게
    for uid, u in users.items():  # 오늘 고른 태도·캐릭터가 프로필 기본값보다 우선한다
        today = answers.get(uid, {})
        u["character"] = today.get("character") or u["preferences"].get("character")
        u["negotiation_style"] = CHARACTER_STYLE.get(u["character"], u["negotiation_style"])  # 캐릭터가 양보 성향도 정한다
    llm_models = {"agent": model_name("agent"), "mediator": model_name("mediator")}
    with conn:
        nid = conn.execute(
            "INSERT INTO negotiations (participants, context, prompt_version, predictor_version, llm_models, source, "
            "team_id) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (json.dumps(user_ids), json.dumps(context, ensure_ascii=False), prompt_version(),
             predictor.version, json.dumps(llm_models), source, team)).fetchone()[0]
        conn.executemany("INSERT INTO daily_notes (negotiation_id, user_id, note) VALUES (?, ?, ?)",
                         [(nid, u, n) for u, n in notes.items() if n])
    if on_start:
        on_start(nid)

    rnd, total_tokens = 0, 0

    def log(msg: Message, usage: dict) -> None:
        nonlocal total_tokens
        total_tokens += usage["tokens_in"] + usage["tokens_out"]
        s.history.append(msg)
        with conn:
            conn.execute(
                "INSERT INTO messages (negotiation_id, round, agent, action, target_restaurant_id, score, reason, "
                "concession, raw, tokens_in, tokens_out, latency_ms, attempts, fallback, violation) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (nid, msg.round, msg.agent, msg.action, msg.target_restaurant_id, msg.score, msg.reason,
                 msg.concession, msg.model_dump_json(), usage["tokens_in"], usage["tokens_out"],
                 usage["latency_ms"], usage.get("attempts"), usage.get("fallback"), usage.get("violation")))  # mock은 attempts가 없다
        if on_message:
            on_message(msg, s)

    try:
        candidates = filter_candidates(conn, users, answers, context.get("date"))
        if not candidates:
            raise ValueError("거리·하드 제약을 만족하는 식당이 없다")
        preds = predictor.predict(user_ids, [r["id"] for r in candidates],
                                  context | {"notes": notes, "answers": answers})
        day = context.get("date") or features_today()
        rated = {r for _, r in confirmed_visits(conn, user_ids, day, 0)}
        scores = recommend_scores(conn, preds, user_ids, day)
        candidates = pick_candidates(candidates, user_ids, scores, {r["id"] for r in candidates} - rated)
        log_predictions(conn, nid, predictor, source, user_ids, [r["id"] for r in candidates], preds,
                        context | {"notes": notes, "answers": answers})
        # 시작할 때 적은 버전은 예상이다. 예측 서비스가 규칙 기반으로 대신했거나 그사이 champion이 바뀌면 다르다
        with conn:
            conn.execute("UPDATE negotiations SET predictor_version = ? WHERE id = ?", (predictor.version, nid))
        s = State(users, {r["id"]: r for r in candidates}, scores, recent_points(conn, user_ids, context.get("date")), notes,
                  answers, ratings=rating_details(conn, context.get("date")))
        # 1라운드 전에는 그룹 점수 상위로 임시 압축. 1라운드가 끝나면 제안을 반영해 다시 정한다.
        s.shortlist = sorted(s.candidates, key=s.group_score, reverse=True)[:SHORTLIST]

        for rnd in range(1, MAX_ROUNDS + 2):
            if rnd > 1 and objectors(s, rnd):  # 반대가 남아 있으면 모두가 덜 아쉬운 곳도 검토할 수 있게 한다
                s.shortlist = list(dict.fromkeys(s.shortlist + [compromise(s)]))
            said = []
            for uid in user_ids:
                if source == "real":  # 진행 중에 주인이 보낸 귓속말 (협상은 기다리지 않는다). 가상 팀은 보낼 사람이 없다
                    s.whispers[uid] = take_whisper(conn, nid, uid, rnd)
                msg, usage = agent_message(uid, rnd, s)
                log(msg, usage)
                said.append(msg)
            if rnd == 1:
                s.shortlist = shortlist_after_proposals(s, said)
            targets = {m.target_restaurant_id for m in said}
            if len(targets) == 1 and all(m.action in AGREE_ACTIONS for m in said):
                result, status = targets.pop(), "agreed"
                break
        else:
            msg, usage = decide(s, rnd)
            log(msg, usage)
            result, status = msg.target_restaurant_id, "decided"

        # 결과가 마음에 안 들 때 바로 바꿀 수 있게 그룹 점수 순 2·3순위를 함께 남긴다.
        backups = [r for r in sorted(s.candidates, key=s.group_score, reverse=True) if r != result][:2]
        first = {m.agent: m.target_restaurant_id for m in s.history if m.round == 1}
        concessions = {} if context.get("test") else {u: 0.5 if s.ranked(u)[1:2] == [result] else 1.0
                       for u in user_ids if first[u] != result}
        with conn:
            conn.executemany("INSERT INTO concessions (user_id, negotiation_id, points) VALUES (?, ?, ?)",
                             [(u, nid, p) for u, p in concessions.items()])
            conn.execute("UPDATE negotiations SET status = ?, result_restaurant_id = ?, rounds = ?, total_tokens = ?, "
                         "context = ? WHERE id = ?",
                         (status, result, rnd, total_tokens,
                          json.dumps(context | {"shortlist": s.shortlist, "backups": backups}, ensure_ascii=False),
                          nid))
    except Exception:
        with conn:
            conn.execute("UPDATE negotiations SET status = 'failed', rounds = ?, total_tokens = ? WHERE id = ?",
                         (rnd, total_tokens, nid))
        raise
    return {"id": nid, "status": status, "restaurant": s.candidates[result], "rounds": rnd,
            "backups": [s.candidates[r] for r in backups],
            "concessions": concessions, "total_tokens": total_tokens}
