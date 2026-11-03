import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from lunch.storage.pg import PgConnection as Connection, Row

ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = ROOT / "data"
TABLES = ["users", "profiles", "restaurants", "negotiations", "daily_notes",
          "messages", "predictions", "feedback", "concessions", "daily_inputs", "menu_items"]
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


def recreate_database(target, template: str | None = None) -> str:
    """데이터베이스를 지우고 새로 만든다 (시뮬레이션·테스트용, 운영 DB에 쓰지 않는다). 주소를 돌려준다.
    template이 없으면 Alembic으로 최신 스키마까지 올린다."""
    import psycopg
    name = db_name(target)
    if name == db_name():
        raise ValueError(f"지금 쓰는 DB({name})는 지울 수 없어요")
    with psycopg.connect(db_url("postgres"), autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else ""))
        # 수만 번 커밋하는 시뮬레이션용: 꺼져도 다시 돌리면 되는 데이터라 디스크 동기화를 기다리지 않는다
        admin.execute(f'ALTER DATABASE "{name}" SET synchronous_commit = off')
    if not template:
        from lunch.storage.migrate import upgrade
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


def seed(conn: Connection, data_dir_=None) -> None:
    """data/restaurants.json(가져오기 결과)과 personas.json(있을 때만)을 DB에 넣는다."""
    base = Path(data_dir_ or data_dir())
    load = lambda name: json.loads((base / name).read_text(encoding="utf-8")) if (base / name).exists() else None
    personas, restaurants = load("personas.json") or [], load("restaurants.json")
    dump = lambda v: json.dumps(v, ensure_ascii=False)
    with conn:
        for p in personas:
            # 화면에서 고친 프로필을 덮어쓰지 않도록 없을 때만 넣는다. 식당은 기준 데이터라 매번 갱신한다.
            conn.execute("INSERT INTO users (id, name, negotiation_style) VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
                         (p["id"], p["name"], p["negotiation_style"]))
            conn.execute(
                "INSERT INTO profiles (user_id, hard_constraints, preferences, private) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(user_id) DO NOTHING",
                (p["id"], dump(p["hard_constraints"]), dump(p["preferences"]), dump(p["private"])),
            )
        # 식당은 DB가 원본이다. 파일은 빈 DB를 처음 채우는 초기값이고, 이후 변경은 주기 동기화(kakao.sync)가 맡는다.
        if restaurants is None or conn.execute("SELECT 1 FROM restaurants LIMIT 1").fetchone():
            return
        for r in restaurants:
            conn.execute(
                "INSERT INTO restaurants (id, name, category, walk_min, tags, is_active, address, place_url, dishes) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name, "
                "category = excluded.category, walk_min = excluded.walk_min, tags = excluded.tags, "
                "is_active = excluded.is_active, address = excluded.address, place_url = excluded.place_url, "
                "dishes = excluded.dishes",
                (r["id"], r["name"], r["category"], r["walk_min"], dump(r["tags"]), int(r["is_active"]),
                 r.get("address"), r.get("place_url"), dump(r.get("dishes", []))),
            )
        # JSON에서 빠진 식당은 지우지 않고 끈다 (과거 협상·예측 기록이 참조한다).
        ids = [r["id"] for r in restaurants]
        conn.execute(f"UPDATE restaurants SET is_active = 0 WHERE id NOT IN ({','.join('?' * len(ids))})", ids)


def save_feedback(conn: Connection, negotiation_id: int, user_id: str, satisfaction: int,
                  source: str = "real", menu_item_id: int | None = None) -> None:
    """만족도(1~5)와 먹은 메뉴를 저장한다. 같은 사람·협상에 다시 저장하면 덮어쓴다."""
    with conn:
        conn.execute("DELETE FROM feedback WHERE negotiation_id = ? AND user_id = ?", (negotiation_id, user_id))
        conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source, menu_item_id) "
                     "VALUES (?, ?, ?, ?, ?)", (negotiation_id, user_id, satisfaction, source, menu_item_id))


def add_menu_item(conn: Connection, restaurant_id: str, name: str, price: int | None = None,
                  user_id: str | None = None) -> int:
    """메뉴를 식당 메뉴판에 넣고 id를 돌려준다. 이미 있으면 가격만 새 값으로 갱신한다 (가격을 넣었을 때)."""
    from lunch.kakao import menu_tags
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


def report_closure(conn: Connection, restaurant_id: str, day: str, user_id: str | None = None) -> None:
    """그날 문을 닫았다는 제보 (임시 휴무·재료 소진 등). 그날 협상 후보에서 빠진다."""
    datetime.strptime(day, "%Y-%m-%d")  # 형식이 틀리면 ValueError
    with conn:
        conn.execute("INSERT INTO restaurant_closures (restaurant_id, date, reported_by) VALUES (?, ?, ?) "
                     "ON CONFLICT (restaurant_id, date) DO NOTHING", (restaurant_id, day, user_id))


def closed_on(conn: Connection, day: str) -> set[str]:
    """그날 문 닫는 식당: 정기 휴무 요일이거나 그날 휴무 제보가 있는 곳."""
    weekday = datetime.strptime(day, "%Y-%m-%d").weekday()
    regular = {r["id"] for r in conn.execute("SELECT id, closed_weekdays FROM restaurants WHERE closed_weekdays <> '[]'")
               if weekday in json.loads(r["closed_weekdays"])}
    return regular | {r["restaurant_id"] for r in conn.execute(
        "SELECT restaurant_id FROM restaurant_closures WHERE date = ?", (day,))}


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


def pending_feedback(conn: Connection, days: int = 2) -> list[dict]:
    """최근 결과가 난 협상 중 아직 만족도를 안 낸 참여자 목록."""
    rows = conn.execute(
        "SELECT n.id, n.created_at, n.participants, r.id AS rid, r.name AS restaurant FROM negotiations n "
        "JOIN restaurants r ON r.id = n.result_restaurant_id "
        "WHERE n.status IN ('agreed', 'decided') AND n.source = 'real' AND n.created_at >= ? "
        "ORDER BY n.id DESC", (ts(days=-days),)).fetchall()
    out = []
    for n in rows:
        done = {r[0] for r in conn.execute("SELECT user_id FROM feedback WHERE negotiation_id = ?", (n["id"],))}
        users = [u for u in json.loads(n["participants"]) if u not in done]
        if users:
            out.append({"id": n["id"], "created_at": n["created_at"], "rid": n["rid"], "restaurant": n["restaurant"],
                        "users": users})
    return out


def save_profile(conn: Connection, user_id: str, name: str, negotiation_style: str,
                 hard_constraints: dict, preferences: dict, private: dict) -> None:
    dump = lambda v: json.dumps(v, ensure_ascii=False)
    with conn:
        conn.execute("INSERT INTO users (id, name, negotiation_style) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE "
                     "SET name = excluded.name, negotiation_style = excluded.negotiation_style",
                     (user_id, name, negotiation_style))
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


def negotiation_on(conn: Connection, day: str) -> Row | None:
    """그날 결과가 난 마지막 협상."""
    # JSON 함수는 DB마다 달라서 최근 것만 읽어 파이썬에서 고른다
    rows = conn.execute("SELECT * FROM negotiations WHERE status IN ('agreed', 'decided') ORDER BY id DESC LIMIT 200")
    return next((r for r in rows if json.loads(r["context"]).get("date") == day), None)


def list_negotiations(conn: Connection, limit: int = 50) -> list[Row]:
    return conn.execute("SELECT n.*, r.name AS restaurant FROM negotiations n "
                        "LEFT JOIN restaurants r ON r.id = n.result_restaurant_id ORDER BY n.id DESC LIMIT ?",
                        (limit,)).fetchall()


def load_negotiation(conn: Connection, nid: int) -> dict:
    """협상 기록 화면용: 협상, 발언, 후보 식당, 예측 점수, 양보를 한 번에 읽는다."""
    neg = dict(conn.execute("SELECT * FROM negotiations WHERE id = ?", (nid,)).fetchone())
    preds = {(r["user_id"], r["restaurant_id"]): r["predicted_score"] for r in conn.execute(
        "SELECT user_id, restaurant_id, predicted_score FROM predictions WHERE negotiation_id = ? AND role = 'serve' "
        "ORDER BY id", (nid,))}
    rids = list(dict.fromkeys(r for _, r in preds))  # 막 시작한 협상은 아직 예측이 없어 비어 있다
    restaurants = attach_menus(conn, {r["id"]: dict(r, tags=json.loads(r["tags"])) for r in conn.execute(
        f"SELECT * FROM restaurants WHERE id IN ({','.join('?' * len(rids))})", rids)}) if rids else {}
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
