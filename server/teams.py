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
        raise ValueError(f"{what}은(는) 1~{limit}자로 입력해 주세요.")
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
    team = {"id": f"t_{secrets.token_hex(4)}", "name": clean(name, "팀 이름"), "company": clean(company, "회사 이름"),
            "address": clean(address, "회사 주소", 120), "lng": origin[0], "lat": origin[1], "radius_m": radius_m,
            "invite_code": secrets.token_urlsafe(6)}
    with conn:
        conn.execute("INSERT INTO teams (id, name, company, address, lng, lat, radius_m, invite_code) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", tuple(team.values()))
    return team


def get_team(conn: Connection, team: str) -> dict | None:
    row = conn.execute("SELECT * FROM teams WHERE id = ?", (team,)).fetchone()
    return dict(row) if row else None


def by_invite(conn: Connection, code: str) -> dict | None:
    row = conn.execute("SELECT * FROM teams WHERE invite_code = ?", (code,)).fetchone()
    return dict(row) if row else None


def sync_team(team: str, transport=None) -> dict:
    """그 팀 회사 근처 식당을 카카오에서 가져와 맞춘다. 좌표가 없는 팀(예전 기본 팀)은 .env 설정을 쓴다."""
    conn = connect()
    try:
        t = get_team(conn, team)
        if t is None:
            raise ValueError(f"없는 팀이에요: {team}")
        if t["lng"] is not None:
            fetched = kakao.fetch_restaurants(api_key(), t["radius_m"], origin=(t["lng"], t["lat"]), transport=transport)
        else:
            fetched = kakao.fetch_restaurants(**kakao.settings(), transport=transport)
        return kakao.sync(conn, fetched, team)
    finally:
        conn.close()


def import_restaurants(team: str) -> dict:
    """새 팀의 첫 식당 가져오기 (워커 작업). 처음이라 '한 번에 많이 사라짐' 검사는 해당 없다."""
    from rq import get_current_job
    counts = sync_team(team)
    if job := get_current_job():
        job.meta.update(message=f"근처 식당 {counts['added']}곳을 가져왔어요.", restaurants=counts["added"])
        job.save_meta()
    return counts
