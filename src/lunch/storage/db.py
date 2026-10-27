import json
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = Path(__file__).with_name("schema.sql")
DATA_DIR = ROOT / "data"
TABLES = ["users", "profiles", "restaurants", "negotiations", "daily_notes",
          "messages", "predictions", "feedback", "concessions"]


def connect(path=None) -> sqlite3.Connection:
    path = Path(path or os.environ.get("LUNCH_DB_PATH") or DATA_DIR / "lunch.db")
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))


def seed(conn: sqlite3.Connection, data_dir=DATA_DIR) -> None:
    data_dir = Path(data_dir)
    personas = json.loads((data_dir / "personas.json").read_text(encoding="utf-8"))
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dump = lambda v: json.dumps(v, ensure_ascii=False)
    with conn:
        for p in personas:
            # INSERT OR REPLACE는 users 행을 지웠다 다시 넣어서 profiles FK가 깨지므로 upsert를 쓴다.
            conn.execute(
                "INSERT INTO users (id, name, negotiation_style) VALUES (?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET name = excluded.name, negotiation_style = excluded.negotiation_style",
                (p["id"], p["name"], p["negotiation_style"]),
            )
            conn.execute(
                "INSERT OR REPLACE INTO profiles (user_id, hard_constraints, preferences, private, budget, max_walk_min) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (p["id"], dump(p["hard_constraints"]), dump(p["preferences"]), dump(p["private"]),
                 p["budget"], p["max_walk_min"]),
            )
        for r in restaurants:
            conn.execute(
                "INSERT INTO restaurants (id, name, category, price, walk_min, tags, is_active) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET name = excluded.name, category = excluded.category, price = excluded.price, "
                "walk_min = excluded.walk_min, tags = excluded.tags, is_active = excluded.is_active",
                (r["id"], r["name"], r["category"], r["price"], r["walk_min"], dump(r["tags"]), int(r["is_active"])),
            )


def save_feedback(conn: sqlite3.Connection, negotiation_id: int, user_id: str, satisfaction: int,
                  source: str = "real") -> None:
    """만족도(1~5)를 저장한다. 같은 사람·협상에 다시 저장하면 덮어쓴다."""
    with conn:
        conn.execute("DELETE FROM feedback WHERE negotiation_id = ? AND user_id = ?", (negotiation_id, user_id))
        conn.execute("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source) VALUES (?, ?, ?, ?)",
                     (negotiation_id, user_id, satisfaction, source))


def pending_feedback(conn: sqlite3.Connection, days: int = 2) -> list[dict]:
    """최근 결과가 난 협상 중 아직 만족도를 안 낸 참여자 목록."""
    rows = conn.execute(
        "SELECT n.id, n.created_at, n.participants, r.name AS restaurant FROM negotiations n "
        "JOIN restaurants r ON r.id = n.result_restaurant_id "
        "WHERE n.status IN ('agreed', 'decided') AND n.source = 'real' AND n.created_at >= datetime('now', ?) "
        "ORDER BY n.id DESC", (f"-{days} days",)).fetchall()
    out = []
    for n in rows:
        done = {r[0] for r in conn.execute("SELECT user_id FROM feedback WHERE negotiation_id = ?", (n["id"],))}
        users = [u for u in json.loads(n["participants"]) if u not in done]
        if users:
            out.append({"id": n["id"], "created_at": n["created_at"], "restaurant": n["restaurant"], "users": users})
    return out


if __name__ == "__main__":
    conn = connect()
    init_db(conn)
    seed(conn)
    for t in TABLES:
        print(f"{t}: {conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}")
