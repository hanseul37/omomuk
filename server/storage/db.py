import json
import os
import secrets
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from server.storage.pg import PgConnection as Connection, Row

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
TABLES = ["teams", "users", "profiles", "restaurants", "team_restaurants", "negotiations", "daily_notes",
          "messages", "predictions", "feedback", "concessions", "daily_inputs", "menu_items", "whispers", "weekly_quotes"]
DEFAULT_TEAM = "t_default"  # 여러 팀 이전부터 있던 데이터의 팀 (마이그레이션 0007), 시뮬레이션·테스트의 기본 팀
MAX_MENU_NAME = 40
MAX_PRICE = 1_000_000


_WARNED: set[str] = set()
DEFAULT_URL = "postgresql://lunch:lunch@127.0.0.1:5432/lunch"  # compose의 postgres. localhost는 IPv6(::1)로 먼저 붙다 멈출 수 있다
DEFAULT_REDIS_URL = "redis://:lunch-redis@127.0.0.1:6379/1"  # compose의 redis (협상 큐·LLM 속도 제한)


def redis_url() -> str:
    return os.environ.get("REDIS_URL") or DEFAULT_REDIS_URL


def db_url(target=None) -> str:
    """연결할 데이터베이스 주소. postgresql:// 주소면 그대로, 'lunch_sim' 같은 이름이면 DATABASE_URL과 같은 서버의
    그 데이터베이스, 없으면 DATABASE_URL."""
    url = os.environ.get("DATABASE_URL") or DEFAULT_URL
    if not url.startswith(("postgresql://", "postgres://")):  # 예전 .env의 sqlite:/// 등
        if url not in _WARNED:
            _WARNED.add(url)
            print(f"DATABASE_URL이 Postgres 주소가 아니라서({url.split(':')[0]}) 기본 {DEFAULT_URL.split('@')[1]}를 써요",
                  file=sys.stderr)
        url = DEFAULT_URL
    if not target:
        return url
    if "://" in str(target):
        return str(target)
    return urlunsplit(urlsplit(url)._replace(path=f"/{target}"))


def db_name(target=None) -> str:
    return urlsplit(db_url(target)).path.lstrip("/")


KEEP_DATABASES = {"lunch", "mlflow", "prefect", "langfuse", "postgres", "template0", "template1"}


def recreate_database(target, template: str | None = None) -> str:
    """데이터베이스를 지우고 새로 만든다 (시뮬레이션·테스트용, 운영 DB에 쓰지 않는다). 주소를 돌려준다.
    template이 없으면 Alembic으로 최신 스키마까지 올린다."""
    import psycopg
    name = db_name(target)
    if name == db_name() or name in KEEP_DATABASES:  # 데모 모드에서 --db lunch를 잘못 주면 운영 DB가 지워진다
        raise ValueError(f"{name} DB는 지울 수 없어요")
    with psycopg.connect(db_url("postgres"), autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else ""))
        # 수만 번 커밋하는 시뮬레이션용: 꺼져도 다시 돌리면 되는 데이터라 디스크 동기화를 기다리지 않는다
        admin.execute(f'ALTER DATABASE "{name}" SET synchronous_commit = off')
    if not template:
        from server.storage.migrate import upgrade
        upgrade(db_url(name))
    return db_url(name)


def drop_database(target) -> None:
    import psycopg
    with psycopg.connect(db_url("postgres"), autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{db_name(target)}" WITH (FORCE)')


def connect(target=None) -> Connection:
    """Postgres 연결. target은 주소나 데이터베이스 이름 (없으면 DATABASE_URL)."""
    return Connection(db_url(target))


def ts(as_of: str | None = None, days: int = 0) -> str:
    """created_at과 같은 꼴('YYYY-MM-DD HH:MM:SS', UTC). as_of가 날짜면 그날 0시. 날짜 계산은 SQL 대신 여기서 한다."""
    base = datetime.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).replace(tzinfo=None)
    return (base + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def init_db(conn: Connection) -> None:
    """스키마는 Alembic(lunch db upgrade)이 관리해서 확인만 한다
    (컨테이너 여러 개가 동시에 스키마를 고치지 않게 compose의 migrate 컨테이너가 한 번만 올린다)."""
    migrated = (conn.execute("SELECT to_regclass('alembic_version')").fetchone()[0] is not None
                and conn.execute("SELECT version_num FROM alembic_version").fetchone() is not None)
    if not migrated:
        raise RuntimeError("Postgres 스키마가 없어요. 먼저 `lunch db upgrade` (docker compose는 migrate 컨테이너)")


def data_dir() -> Path:
    """식당·페르소나 JSON 위치. 테스트는 LUNCH_DATA_DIR로 tests/data의 샘플을 쓴다."""
    return Path(os.environ.get("LUNCH_DATA_DIR") or DATA_DIR)


def seed(conn: Connection, data_dir_=None, team: str = DEFAULT_TEAM) -> None:
    """data/restaurants.json(가져오기 결과)과 personas.json(있을 때만)을 그 팀으로 DB에 넣는다.
    팀이 없으면 만든다 (빈 DB·시뮬레이션). 화면에서 만든 팀은 식당을 카카오에서 바로 가져온다 (teams.py).
    식당 파일이 없으면(Docker 이미지·새로 받은 저장소) 앱이 쓰는 DB의 기본 팀 식당을 복사한다 (시뮬레이션 DB를 채울 때)."""
    base = Path(data_dir_ or data_dir())
    load = lambda name: json.loads((base / name).read_text(encoding="utf-8")) if (base / name).exists() else None
    personas, restaurants = load("personas.json") or [], load("restaurants.json")
    if restaurants is None:
        restaurants = app_restaurants(conn)
    dump = lambda v: json.dumps(v, ensure_ascii=False)
    with conn:
        conn.execute("INSERT INTO teams (id, name, invite_code) VALUES (?, '우리 팀', ?) ON CONFLICT(id) DO NOTHING",
                     (team, secrets.token_urlsafe(6)))
        for p in personas:
            # 화면에서 고친 프로필을 덮어쓰지 않도록 없을 때만 넣는다.
            conn.execute("INSERT INTO users (id, name, negotiation_style, team_id) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT(id) DO NOTHING", (p["id"], p["name"], p["negotiation_style"], team))
            conn.execute(
                "INSERT INTO profiles (user_id, hard_constraints, preferences, private) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(user_id) DO NOTHING",
                (p["id"], dump(p["hard_constraints"]), dump(p["preferences"]), dump(p["private"])),
            )
        # 식당은 DB가 원본이다. 파일은 빈 팀을 처음 채우는 초기값이고, 이후 변경은 주기 동기화(kakao.sync)가 맡는다.
        if restaurants is None or conn.execute("SELECT 1 FROM team_restaurants WHERE team_id = ? LIMIT 1",
                                               (team,)).fetchone():
            return
        for r in restaurants:
            conn.execute(
                "INSERT INTO restaurants (id, name, category, tags, address, place_url, dishes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (r["id"], r["name"], r["category"], dump(r["tags"]), r.get("address"), r.get("place_url"),
                 dump(r.get("dishes", []))))
            conn.execute("INSERT INTO team_restaurants (team_id, restaurant_id, walk_min, is_active) VALUES (?, ?, ?, ?)",
                         (team, r["id"], r["walk_min"], int(r["is_active"])))


def app_restaurants(conn: Connection) -> list[dict] | None:
    """앱이 쓰는 DB(DATABASE_URL)의 기본 팀 식당을 restaurants.json과 같은 꼴로. conn이 그 DB 자신이거나 비어 있으면 None."""
    if conn.execute("SELECT current_database()").fetchone()[0] == db_name():
        return None
    try:
        app = connect()
    except Exception:  # 앱 DB에 닿지 않으면 식당 없이 시작한다 (호출한 쪽이 '식당이 없어요'로 알린다)
        return None
    try:
        rows = [dict(r) for r in team_restaurants(app, DEFAULT_TEAM)]
    finally:
        app.close()
    return [r | {"tags": json.loads(r["tags"]), "dishes": json.loads(r["dishes"] or "[]")} for r in rows] or None


def team_restaurants(conn: Connection, team: str, active: bool = False, ids=None) -> list[Row]:
    """그 팀에서 본 식당: 식당 정보 + 그 팀 회사에서 걷는 시간(walk_min)·그 동네 목록에 있는지(is_active)."""
    where, params = ["t.team_id = ?"] + (["t.is_active = 1"] if active else []), [team]
    if ids is not None:
        ids = list(ids)
        if not ids:
            return []
        where.append(f"r.id IN ({','.join('?' * len(ids))})")
        params += ids
    return conn.execute(f"SELECT r.*, t.walk_min, t.is_active FROM restaurants r "
                        f"JOIN team_restaurants t ON t.restaurant_id = r.id WHERE {' AND '.join(where)} "
                        f"ORDER BY r.id", params).fetchall()


def team_of(conn: Connection, user_id: str) -> str | None:
    row = conn.execute("SELECT team_id FROM users WHERE id = ?", (user_id,)).fetchone()
    return row[0] if row else None


def save_feedback(conn: Connection, negotiation_id: int, user_id: str, satisfaction: int,
                  source: str = "real", menu_item_id: int | None = None) -> None:
    """만족도(1~5)와 먹은 메뉴를 저장한다. 같은 사람·협상에 다시 저장하면 덮어쓴다."""
    with conn:
        conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source, menu_item_id) "
                     "VALUES (?, ?, ?, ?, ?) ON CONFLICT (negotiation_id, user_id) DO UPDATE SET "
                     "satisfaction = excluded.satisfaction, source = excluded.source, menu_item_id = excluded.menu_item_id, "
                     "created_at = excluded.created_at",
                     (negotiation_id, user_id, satisfaction, source, menu_item_id))


def add_menu_item(conn: Connection, restaurant_id: str, name: str, price: int | None = None,
                  user_id: str | None = None) -> int:
    """메뉴를 식당 메뉴판에 넣고 id를 돌려준다. 이미 있으면 가격만 새 값으로 갱신한다 (가격을 넣었을 때)."""
    from server.kakao import menu_tags
    name = " ".join(name.split())
    if not name or len(name) > MAX_MENU_NAME:
        raise ValueError(f"메뉴 이름은 1~{MAX_MENU_NAME}자로 입력해 주세요.")
    if price is not None and not 0 <= int(price) <= MAX_PRICE:
        raise ValueError("가격을 확인해 주세요.")
    with conn:
        conn.execute(
            "INSERT INTO menu_items (restaurant_id, name, price, tags, created_by) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(restaurant_id, name) DO UPDATE SET price = COALESCE(excluded.price, menu_items.price)",
            (restaurant_id, name, None if price is None else int(price),
             json.dumps(menu_tags(name), ensure_ascii=False), user_id))
    return conn.execute("SELECT id FROM menu_items WHERE restaurant_id = ? AND name = ?",
                        (restaurant_id, name)).fetchone()[0]


def set_closed_weekdays(conn: Connection, restaurant_id: str, weekdays: list[int]) -> None:
    """정기 휴무 요일 (0=월 ~ 6=일). 빈 목록이면 휴무 없음."""
    if any(not 0 <= d <= 6 for d in weekdays):
        raise ValueError("요일은 0(월)~6(일)이에요.")
    with conn:
        n = conn.execute("UPDATE restaurants SET closed_weekdays = ? WHERE id = ?",
                         (json.dumps(sorted(set(weekdays))), restaurant_id)).rowcount
    if not n:
        raise ValueError(f"없는 식당이에요: {restaurant_id}")


def closed_on(conn: Connection, day: str) -> set[str]:
    """그날 정기 휴무인 식당."""
    weekday = datetime.strptime(day, "%Y-%m-%d").weekday()
    return {r["id"] for r in conn.execute("SELECT id, closed_weekdays FROM restaurants WHERE closed_weekdays <> '[]'")
            if weekday in json.loads(r["closed_weekdays"])}


def menus_by_restaurant(conn: Connection) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in conn.execute("SELECT * FROM menu_items ORDER BY restaurant_id, name"):
        out.setdefault(r["restaurant_id"], []).append(dict(r, tags=json.loads(r["tags"])))
    return out


def attach_menus(conn: Connection, restaurants: dict[str, dict]) -> dict[str, dict]:
    """식당 dict에 menus(이름·가격·태그 목록)와 price(메뉴 가격 중간값, 모르면 None)를 붙이고 dishes를 푼다."""
    menus = menus_by_restaurant(conn)
    for rid, r in restaurants.items():
        r["dishes"] = json.loads(r["dishes"]) if isinstance(r.get("dishes"), str) else r.get("dishes", [])
        r["menus"] = menus.get(rid, [])
        prices = sorted(m["price"] for m in r["menus"] if m["price"] is not None)
        r["price"] = prices[len(prices) // 2] if prices else None
    return restaurants


def pending_feedback(conn: Connection, team: str = DEFAULT_TEAM, days: int = 2) -> list[dict]:
    """그 팀의 최근 결과가 난 협상 중 아직 만족도를 안 낸 참여자 목록."""
    rows = conn.execute(
        "SELECT n.id, n.created_at, n.participants, n.context, r.id AS rid, r.name AS restaurant FROM negotiations n "
        "JOIN restaurants r ON r.id = n.result_restaurant_id "
        "WHERE n.status IN ('agreed', 'decided') AND n.source = 'real' AND n.team_id = ? AND n.created_at >= ? "
        "ORDER BY n.id DESC", (team, ts(days=-days))).fetchall()
    out = []
    for n in rows:
        if json.loads(n["context"]).get("test"):  # 테스트 협상에는 별점을 묻지 않는다 (학습 데이터에 섞이지 않게)
            continue
        done = {r[0] for r in conn.execute("SELECT user_id FROM feedback WHERE negotiation_id = ?", (n["id"],))}
        users = [u for u in json.loads(n["participants"]) if u not in done]
        if users:
            out.append({"id": n["id"], "created_at": n["created_at"], "rid": n["rid"], "restaurant": n["restaurant"],
                        "users": users})
    return out


def save_profile(conn: Connection, user_id: str, name: str, negotiation_style: str,
                 hard_constraints: dict, preferences: dict, private: dict, team: str = DEFAULT_TEAM,
                 kakao_id: str | None = None) -> None:
    """팀·카카오 회원 번호는 처음 만들 때만 정한다 (고칠 때는 그대로 둔다)."""
    dump = lambda v: json.dumps(v, ensure_ascii=False)
    with conn:
        conn.execute("INSERT INTO users (id, name, negotiation_style, team_id, kakao_id) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(id) DO UPDATE SET name = excluded.name, negotiation_style = excluded.negotiation_style",
                     (user_id, name, negotiation_style, team, kakao_id))
        conn.execute(
            "INSERT INTO profiles (user_id, hard_constraints, preferences, private) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET hard_constraints = excluded.hard_constraints, "
            "preferences = excluded.preferences, private = excluded.private, updated_at = CURRENT_TIMESTAMP",
            (user_id, dump(hard_constraints), dump(preferences), dump(private)))


def load_profile(conn: Connection, user_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM users JOIN profiles ON profiles.user_id = users.id WHERE users.id = ?",
                       (user_id,)).fetchone()
    if row is None:
        return None
    p = dict(row)
    for k in ("hard_constraints", "preferences", "private"):
        p[k] = json.loads(p[k])
    return p


def save_daily_input(conn: Connection, day: str, user_id: str, answers: dict) -> None:
    """오늘의 취향 답변 저장. day는 로컬 날짜 YYYY-MM-DD, 다시 저장하면 덮어쓴다."""
    with conn:
        conn.execute("INSERT INTO daily_inputs (date, user_id, answers) VALUES (?, ?, ?) ON CONFLICT(date, user_id) "
                     "DO UPDATE SET answers = excluded.answers, updated_at = CURRENT_TIMESTAMP",
                     (day, user_id, json.dumps(answers, ensure_ascii=False)))


def daily_inputs(conn: Connection, day: str) -> dict[str, dict]:
    rows = conn.execute("SELECT user_id, answers FROM daily_inputs WHERE date = ? ORDER BY updated_at", (day,))
    return {r["user_id"]: json.loads(r["answers"]) for r in rows}


def past_ratings(conn: Connection, as_of: str | None = None) -> dict[tuple[str, str], tuple[float, int]]:
    """(사람, 식당) → (그 사람이 준 별점 평균, 횟수). as_of(협상 날짜) 이전 기록만."""
    rows = conn.execute(
        "SELECT f.user_id, n.result_restaurant_id, AVG(f.satisfaction), COUNT(*) FROM feedback f "
        "JOIN negotiations n ON n.id = f.negotiation_id WHERE n.result_restaurant_id IS NOT NULL "
        "AND n.created_at < ? GROUP BY f.user_id, n.result_restaurant_id", (ts(as_of),))
    return {(r[0], r[1]): (r[2], r[3]) for r in rows}


def rating_details(conn: Connection, as_of: str | None = None) -> dict[tuple[str, str], dict]:
    """(사람, 식당) → {avg, n, menus}: 에이전트가 판단에 쓰는 내 지난 평가 (발언으로는 말하지 않는다)."""
    out = {k: {"avg": avg, "n": n, "menus": []} for k, (avg, n) in past_ratings(conn, as_of).items()}
    rows = conn.execute(
        "SELECT f.user_id, n.result_restaurant_id, m.name FROM feedback f JOIN negotiations n ON n.id = f.negotiation_id "
        "JOIN menu_items m ON m.id = f.menu_item_id WHERE n.created_at < ?", (ts(as_of),))
    for uid, rid, menu in rows:
        if (uid, rid) in out and menu not in out[(uid, rid)]["menus"]:
            out[(uid, rid)]["menus"].append(menu)
    return out


def past_inputs(conn: Connection, user_id: str, before: str) -> list[dict]:
    """그날 이전에 입력한 오늘의 취향들, 최근 것부터 ('오늘 빠져요'는 뺀다)."""
    rows = conn.execute("SELECT answers FROM daily_inputs WHERE user_id = ? AND date < ? ORDER BY date DESC",
                        (user_id, before))
    return [a for r in rows if not (a := json.loads(r["answers"])).get("skip")]


def negotiation_on(conn: Connection, day: str, team: str = DEFAULT_TEAM) -> Row | None:
    """그 팀의 그날 결과가 난 마지막 협상."""
    return conn.execute("SELECT * FROM negotiations WHERE status IN ('agreed', 'decided') AND team_id = ? "
                        "AND context::jsonb ->> 'date' = ? AND (context::jsonb ->> 'test') IS DISTINCT FROM 'true' "
                        "ORDER BY id DESC LIMIT 1", (team, day)).fetchone()


def confirmed_visits(conn: Connection, user_ids: list[str], day: str, days: int) -> dict[tuple[str, str], str]:
    """(사람, 식당) → 그 사람이 마지막으로 실제로 간 날짜. 실제로 간 것은 그 협상에 별점을 남긴 경우다
    (추천만 받고 안 갔을 수 있다). day 전날까지 days일. days가 0이면 기간 제한 없이."""
    start = (date.fromisoformat(day) - timedelta(days=days)).isoformat() if days else ""
    return {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT f.user_id, n.result_restaurant_id, MAX(n.context::jsonb ->> 'date') FROM feedback f "
        "JOIN negotiations n ON n.id = f.negotiation_id WHERE f.user_id = ANY(?) AND n.result_restaurant_id IS NOT NULL "
        "AND (n.context::jsonb ->> 'test') IS DISTINCT FROM 'true' "
        "AND n.context::jsonb ->> 'date' >= ? AND n.context::jsonb ->> 'date' < ? GROUP BY 1, 2",
        (list(user_ids), start, day))}


def add_whisper(conn: Connection, negotiation_id: int, user_id: str, kind: str, text: str | None = None) -> None:
    with conn:
        conn.execute("INSERT INTO whispers (negotiation_id, user_id, kind, text) VALUES (?, ?, ?, ?)",
                     (negotiation_id, user_id, kind, text))


def take_whisper(conn: Connection, negotiation_id: int, user_id: str, rnd: int) -> dict | None:
    """이번 차례에 반영할 귓속말: {kind, text}. 버튼(양보·버티기)은 마지막 것, 글은 모두 이어 붙인다.
    1라운드는 각자 제안만 하므로 버튼은 2라운드까지 남겨 둔다. 읽은 귓속말에는 반영한 라운드를 적는다."""
    rows = conn.execute("SELECT id, kind, text FROM whispers WHERE negotiation_id = ? AND user_id = ? "
                        "AND used_round IS NULL ORDER BY id", (negotiation_id, user_id)).fetchall()
    rows = [r for r in rows if r["kind"] == "text" or rnd > 1]
    if not rows:
        return None
    with conn:
        conn.executemany("UPDATE whispers SET used_round = ? WHERE id = ?", [(rnd, r["id"]) for r in rows])
    buttons = [r["kind"] for r in rows if r["kind"] != "text"]
    return {"kind": buttons[-1] if buttons else None, "text": " / ".join(r["text"] for r in rows if r["kind"] == "text")}


def list_negotiations(conn: Connection, team: str = DEFAULT_TEAM, limit: int = 50) -> list[Row]:
    return conn.execute("SELECT n.*, r.name AS restaurant, r.category FROM negotiations n "
                        "LEFT JOIN restaurants r ON r.id = n.result_restaurant_id WHERE n.team_id = ? "
                        "ORDER BY n.id DESC LIMIT ?", (team, limit)).fetchall()


def load_negotiation(conn: Connection, nid: int) -> dict:
    """협상 기록 화면용: 협상, 발언, 후보 식당, 예측 점수, 양보를 한 번에 읽는다."""
    neg = dict(conn.execute("SELECT * FROM negotiations WHERE id = ?", (nid,)).fetchone())
    preds = {(r["user_id"], r["restaurant_id"]): r["predicted_score"] for r in conn.execute(
        "SELECT user_id, restaurant_id, predicted_score FROM predictions WHERE negotiation_id = ? AND role = 'serve' "
        "ORDER BY id", (nid,))}
    rids = list(dict.fromkeys(r for _, r in preds))  # 막 시작한 협상은 아직 예측이 없어 비어 있다
    restaurants = attach_menus(conn, {r["id"]: dict(r, tags=json.loads(r["tags"]))
                                      for r in team_restaurants(conn, neg["team_id"], ids=rids)})
    return {
        "negotiation": neg,
        "messages": conn.execute("SELECT * FROM messages WHERE negotiation_id = ? ORDER BY id", (nid,)).fetchall(),
        "candidates": {r: restaurants[r] for r in rids},
        "predictions": preds,
        "concessions": {r["user_id"]: r["points"] for r in conn.execute(
            "SELECT user_id, points FROM concessions WHERE negotiation_id = ?", (nid,))},
    }


if __name__ == "__main__":
    conn = connect()
    init_db(conn)
    seed(conn)
    for t in TABLES:
        print(f"{t}: {conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}")
