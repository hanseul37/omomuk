"""화면이 쓰는 앱 API 호출. 화면은 DB에 직접 붙지 않고 여기만 거친다 (LUNCH_API_URL, 기본 http://localhost:8700)."""
import os

import httpx

_client: httpx.Client | None = None  # 테스트는 fastapi TestClient(httpx.Client)로 바꿔 끼운다


class ApiError(Exception):
    """API가 거절했거나(4xx·5xx) 닿지 않음. 메시지는 화면에 그대로 보여 줄 수 있는 문장."""


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(base_url=os.environ.get("LUNCH_API_URL", "http://localhost:8700").rstrip("/"),
                               timeout=30)
    return _client


def call(method: str, path: str, **kw):
    try:
        r = client().request(method, path, **kw)
    except httpx.HTTPError as e:
        raise ApiError(f"앱 API에 연결하지 못했어요 ({e})") from e
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text
        raise ApiError(str(detail or r.status_code))
    return r.json()


def users() -> list[dict]:
    return call("GET", "/users")


def profile(uid: str) -> dict | None:
    try:
        return call("GET", f"/users/{uid}/profile")
    except ApiError:
        return None


def save_profile(uid: str | None, **fields) -> str:
    """uid가 없으면 새로 만든다. 저장한 사람의 id."""
    return (call("PUT", f"/users/{uid}/profile", json=fields) if uid else call("POST", "/users", json=fields))["id"]


def day(date: str) -> dict:
    return call("GET", f"/days/{date}")


def save_input(date: str, uid: str, answers: dict) -> None:
    call("PUT", f"/days/{date}/inputs/{uid}", json=answers)


def past_inputs(uid: str, before: str) -> list[dict]:
    return call("GET", f"/users/{uid}/past-inputs", params={"before": before})


def parse_note(note: str) -> tuple[dict, dict]:
    r = call("POST", "/notes/parse", json={"note": note})
    return r["parsed"], r["usage"]


def restaurants() -> list[dict]:
    return call("GET", "/restaurants")


def menus() -> dict[str, list[dict]]:
    return call("GET", "/menus")


def add_menu(rid: str, name: str, price: int | None, uid: str) -> int:
    return call("POST", f"/restaurants/{rid}/menus", json={"name": name, "price": price, "user_id": uid})["id"]


def set_closed_weekdays(rid: str, weekdays: list[int]) -> None:
    call("PUT", f"/restaurants/{rid}/closed-weekdays", json={"weekdays": weekdays})


def report_closure(rid: str, day: str, uid: str | None) -> None:
    call("POST", f"/restaurants/{rid}/closures", json={"date": day, "user_id": uid})


def pending_feedback(uid: str) -> list[dict]:
    return call("GET", "/feedback/pending", params={"user": uid})


def save_feedback(nid: int, uid: str, satisfaction: int, menu_item_id: int | None = None) -> None:
    call("POST", "/feedback", json={"negotiation_id": nid, "user_id": uid, "satisfaction": satisfaction,
                                    "menu_item_id": menu_item_id})


def negotiations() -> list[dict]:
    return call("GET", "/negotiations")


def negotiation(nid: int) -> dict:
    """협상 하나 전체 (components.transcript에 넘길 모양). 예측은 (사람, 식당) 키로 되돌린다."""
    data = call("GET", f"/negotiations/{nid}/detail")
    return data | {"predictions": {(u, r): s for u, r, s in data["predictions"]}}


def start(payload: dict) -> str:
    return call("POST", "/negotiations", json=payload)["job_id"]


def job(job_id: str) -> dict:
    return call("GET", f"/jobs/{job_id}")
