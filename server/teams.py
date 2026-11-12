"""팀: 만들기(회사 주소 → 좌표 → 근처 식당 가져오기), 초대 코드로 가입, 팀별 식당 동기화.

팀마다 회사 위치가 달라서 근처 식당 목록과 걷는 시간이 다르다. 식당 정보·메뉴판은 카카오 장소 id가 같으면 팀이 같이 쓴다.
"""
import os
import secrets

import httpx

from server import kakao
from server.storage.db import connect
from server.storage.pg import PgConnection as Connection

DEFAULT_RADIUS_M = 800
MAX_NAME = 40


def clean(text: str, what: str, limit: int = MAX_NAME) -> str:
    text = " ".join((text or "").split())
    if not text or len(text) > limit:
        raise ValueError(f"{what} 1~{limit}자로 입력해 주세요.")
    return text


def api_key() -> str:
    key = os.environ.get("KAKAO_REST_API_KEY")
    if not key:
        raise kakao.KakaoError("KAKAO_REST_API_KEY 환경 변수가 비어 있어요 (.env에 넣어 주세요).")
    return key


def locate(address: str, transport=None) -> tuple[float, float]:
    """회사 주소(또는 건물 이름) → (경도, 위도). 못 찾으면 KakaoError."""
    with httpx.Client(headers={"Authorization": f"KakaoAK {api_key()}"}, timeout=10, transport=transport) as c:
        return kakao.find_origin(c, address)


def create_team(conn: Connection, name: str, company: str, address: str, origin: tuple[float, float],
                radius_m: int = DEFAULT_RADIUS_M) -> dict:
    team = {"id": f"t_{secrets.token_hex(4)}", "name": clean(name, "팀 이름은"), "company": clean(company, "회사 이름은"),
            "address": clean(address, "회사 주소는", 120), "lng": origin[0], "lat": origin[1], "radius_m": radius_m,
            "invite_code": secrets.token_urlsafe(6)}
    with conn:
        conn.execute("INSERT INTO teams (id, name, company, address, lng, lat, radius_m, invite_code) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", tuple(team.values()))
    return team


def update_team(conn: Connection, team: str, name: str, company: str, address: str,
                origin: tuple[float, float] | None = None) -> None:
    """팀 이름·회사·주소 고치기. origin을 주면 주소와 회사 위치를 바꾼다 (식당은 다시 가져온다).
    origin이 없으면 주소는 그대로 둔다 (주소가 비어 있는 예전 기본 팀도 이름은 고칠 수 있게)."""
    values = [clean(name, "팀 이름은"), clean(company, "회사 이름은")]
    with conn:
        if origin:
            conn.execute("UPDATE teams SET name = ?, company = ?, address = ?, lng = ?, lat = ? WHERE id = ?",
                         (*values, clean(address, "회사 주소는", 120), origin[0], origin[1], team))
        else:
            conn.execute("UPDATE teams SET name = ?, company = ? WHERE id = ?", (*values, team))


def leave(conn: Connection, team: str, uid: str) -> bool:
    """팀에서 나감(내보냄). 사람은 지우지 않는다: 지난 협상·별점은 학습 데이터로 남고, 팀원 목록·11시 협상에서만 빠진다.
    카카오 연결을 풀어 그 계정이 다른 팀에 새로 들어갈 수 있다. 우리 팀 팀원이 아니면 False."""
    with conn:
        n = conn.execute("UPDATE users SET left_at = to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'), "
                         "kakao_id = NULL WHERE id = ? AND team_id = ? AND left_at IS NULL", (uid, team)).rowcount
    return n > 0


def new_invite(conn: Connection, team: str) -> str:
    """초대 코드를 새로 만든다. 예전 링크는 바로 막힌다 (링크가 밖으로 샜을 때)."""
    code = secrets.token_urlsafe(6)
    with conn:
        conn.execute("UPDATE teams SET invite_code = ? WHERE id = ?", (code, team))
    return code


WEBHOOK_HOSTS = (".logic.azure.com", ".powerplatform.com", ".webhook.office.com")  # Teams Workflows·예전 커넥터


def set_notify_url(conn: Connection, team: str, url: str | None) -> None:
    """팀 Teams 알림 웹훅. 서버가 이 주소로 요청을 보내므로 Teams 웹훅 주소만 받는다 (내부망 주소로 보내게 하는 것을 막음)."""
    url = (url or "").strip() or None
    if url:
        from urllib.parse import urlsplit
        u = urlsplit(url)
        if u.scheme != "https" or not (u.hostname or "").endswith(WEBHOOK_HOSTS):
            raise ValueError("Teams Workflows에서 만든 https 웹훅 주소를 넣어 주세요.")
    with conn:
        conn.execute("UPDATE teams SET notify_url = ? WHERE id = ?", (url, team))


def notify_url(team: str) -> str | None:
    """팀 알림 주소: 팀 설정에서 등록한 주소, 없으면 기본 팀만 .env의 LUNCH_NOTIFY_TEAM_URL."""
    from server.storage.db import DEFAULT_TEAM
    conn = connect()
    try:
        row = conn.execute("SELECT notify_url FROM teams WHERE id = ?", (team,)).fetchone()
    finally:
        conn.close()
    if row and row[0]:
        return row[0]
    return os.environ.get("LUNCH_NOTIFY_TEAM_URL") if team == DEFAULT_TEAM else None


def get_team(conn: Connection, team: str) -> dict | None:
    row = conn.execute("SELECT * FROM teams WHERE id = ?", (team,)).fetchone()
    return dict(row) if row else None


def by_invite(conn: Connection, code: str) -> dict | None:
    row = conn.execute("SELECT * FROM teams WHERE invite_code = ?", (code,)).fetchone()
    return dict(row) if row else None


def sync_team(team: str, transport=None, relocate: bool = False) -> dict:
    """그 팀 회사 근처 식당을 카카오에서 가져와 맞춘다. 좌표가 없는 팀(예전 기본 팀)은 .env 설정을 쓴다.
    relocate: 회사 주소를 바꾼 뒤라 예전 동네 식당이 한꺼번에 빠지는 게 정상 (대량 사라짐 검사를 끈다)."""
    conn = connect()
    try:
        t = get_team(conn, team)
        if t is None:
            raise ValueError(f"없는 팀이에요: {team}")
        if t["lng"] is not None:
            fetched = kakao.fetch_restaurants(api_key(), t["radius_m"], origin=(t["lng"], t["lat"]), transport=transport)
        else:
            fetched = kakao.fetch_restaurants(**kakao.settings(), transport=transport)
        return kakao.sync(conn, fetched, team, **({"max_close_ratio": 1.0} if relocate else {}))
    finally:
        conn.close()


def import_restaurants(team: str, relocate: bool = False) -> dict:
    """새 팀의 첫 식당 가져오기·회사를 옮긴 뒤 다시 가져오기 (워커 작업)."""
    from rq import get_current_job
    counts = sync_team(team, relocate=relocate)
    if job := get_current_job():
        moved = f", 예전 동네 {counts['closed']}곳은 목록에서 뺐어요" if counts["closed"] else ""
        job.meta.update(message=f"근처 식당 {counts['added']}곳을 가져왔어요{moved}.", restaurants=counts["added"])
        job.save_meta()
    return counts
