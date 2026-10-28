"""카카오 로컬 API로 회사 근처 음식점을 가져와 data/restaurants.json을 만든다.

음식점 판별: 카카오의 장소 카테고리 그룹 코드 FD6(음식점)으로 검색한다. 카페는 CE7이라 들어오지 않는다.
"""
import json
import math
import os

import httpx

API = "https://dapi.kakao.com/v2/local/search"
FOOD = "FD6"
MAX_PER_QUERY = 45        # 카카오는 검색 하나당 최대 45건(15건 × 3쪽)까지만 준다
MAX_SPLIT_DEPTH = 5
WALK_M_PER_MIN = 67
DETOUR = 1.3              # 직선거리 → 실제 걷는 거리 보정
EXCLUDE_CATEGORIES = {"술집"}

# (카테고리 경로나 가게 이름에 들어가는 단어, 붙일 태그). 자동 추정이라 틀린 건 JSON에서 고친다.
TAG_RULES = [
    (("국밥", "해장국", "곰탕", "설렁탕", "순대", "감자탕", "찌개", "전골", "국수", "칼국수", "라멘", "우동",
      "쌀국수", "짬뽕", "샤브샤브"), ("국물",)),
    (("해장국", "국밥", "순대", "콩나물"), ("해장",)),
    (("국수", "칼국수", "냉면", "라멘", "우동", "소바", "파스타", "쌀국수", "짜장", "짬뽕", "중식",
      "중국요리"), ("면",)),
    (("한식", "국밥", "덮밥", "돈까스", "돈가스", "초밥", "비빔밥", "김밥", "백반", "도시락", "카레", "일식"), ("밥",)),
    (("베이커리", "제과", "샌드위치", "햄버거", "토스트", "브런치"), ("빵",)),
    (("고기", "육류", "갈비", "삼겹", "돼지", "소고기", "불고기", "제육", "치킨", "돈까스", "돈가스", "스테이크",
      "햄버거", "곱창"), ("고기",)),
    (("해물", "해산물", "생선", "횟집", "초밥", "스시", "조개", "아귀", "낙지", "쭈꾸미", "주꾸미", "장어", "대게",
      "꽃게", "굴국밥", "오징어"), ("해산물",)),
    (("마라", "짬뽕", "떡볶이", "낙지", "쭈꾸미", "주꾸미", "닭갈비", "김치찌개", "매운", "불닭", "제육"), ("매운맛",)),
    (("샐러드", "포케"), ("샐러드", "가벼움", "저칼로리")),
    (("죽", "샌드위치", "김밥"), ("가벼움",)),
    (("곰탕", "설렁탕", "초밥", "죽", "샤브샤브", "두부", "칼국수"), ("담백",)),
    (("돈까스", "돈가스", "튀김", "치킨", "햄버거", "피자", "중식", "중국요리", "패스트푸드"), ("기름진",)),
    (("국밥", "해장국", "고기", "돈까스", "돈가스", "제육", "뷔페", "백반", "갈비"), ("든든",)),
    (("분식", "김밥", "기사식당"), ("가성비",)),
    # 호불호가 큰 음식. "호불호" 표시로 프로필에서 좋다고 한 사람 말고는 점수를 낮춘다.
    (("마라", "훠궈"), ("마라", "호불호")),
    # 순대는 내장으로 보지 않는다: 순대국밥은 내장을 꺼리는 사람도 흔히 먹는다.
    (("곱창", "막창", "대창", "닭발", "선지", "내장"), ("내장", "호불호")),
    (("횟집", "사시미", "육회", "물회", "생선회", "> 회"), ("날것", "호불호")),
    (("양꼬치", "양고기", "양갈비"), ("양고기", "호불호")),
]
# 마라탕은 국물·면이 있어도 칼국수를 원하는 사람에게 맞는 음식이 아니라서 일반 국물·면 태그를 뺀다.
NOT_GENERIC = {"마라": {"국물", "면"}}


class KakaoError(RuntimeError):
    pass


def _get(client: httpx.Client, path: str, **params) -> dict:
    resp = client.get(f"{API}/{path}.json", params=params)
    if resp.status_code in (401, 403):
        raise KakaoError(f"카카오 API 인증 실패({resp.status_code}). KAKAO_REST_API_KEY와 앱의 로컬 API 사용 설정을 확인하세요.")
    resp.raise_for_status()
    return resp.json()


def find_origin(client: httpx.Client, address: str) -> tuple[float, float]:
    """주소(또는 건물·회사 이름)를 (경도 x, 위도 y)로 바꾼다."""
    for path in ("address", "keyword"):
        docs = _get(client, path, query=address)["documents"]
        if docs:
            return float(docs[0]["x"]), float(docs[0]["y"])
    raise KakaoError(f"'{address}'의 좌표를 찾지 못했어요. LUNCH_ORIGIN=경도,위도 로 직접 지정하세요.")


def distance_m(x1: float, y1: float, x2: float, y2: float) -> float:
    dx = math.radians(x2 - x1) * math.cos(math.radians((y1 + y2) / 2))
    return math.hypot(dx, math.radians(y2 - y1)) * 6_371_000


def _search_rect(client: httpx.Client, rect: tuple[float, float, float, float], depth: int = 0) -> list[dict]:
    """사각형 안 음식점 전부. 45건을 넘으면 4등분해서 다시 찾는다."""
    rect_s = ",".join(f"{v:.7f}" for v in rect)
    first = _get(client, "category", category_group_code=FOOD, rect=rect_s, page=1, size=15)
    if first["meta"]["total_count"] > MAX_PER_QUERY and depth < MAX_SPLIT_DEPTH:
        x1, y1, x2, y2 = rect
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        quads = [(x1, y1, mx, my), (mx, y1, x2, my), (x1, my, mx, y2), (mx, my, x2, y2)]
        return [d for q in quads for d in _search_rect(client, q, depth + 1)]
    docs, page, data = list(first["documents"]), 1, first
    while not data["meta"]["is_end"] and page < 3:
        page += 1
        data = _get(client, "category", category_group_code=FOOD, rect=rect_s, page=page, size=15)
        docs += data["documents"]
    return docs


def text_tags(text: str) -> list[str]:
    """이름(가게·메뉴)에 든 단어로 태그를 추정한다."""
    return list(dict.fromkeys(t for words, add in TAG_RULES if any(w in text for w in words) for t in add))


def auto_tags(category_name: str, place_name: str) -> list[str]:
    parts = [p.strip() for p in category_name.split(">")[1:]]  # 맨 앞 "음식점" 제외
    tags = [t for p in parts[1:] for t in p.split(",") if t]   # 세부 분류도 태그로 (예: 해장국)
    tags = list(dict.fromkeys(tags + text_tags(f"{category_name} {place_name}")))
    drop = set().union(*(NOT_GENERIC[t] for t in tags if t in NOT_GENERIC))
    return [t for t in tags if t not in drop]


def to_restaurant(doc: dict, origin: tuple[float, float]) -> dict:
    parts = [p.strip() for p in doc["category_name"].split(">")]
    dist = distance_m(*origin, float(doc["x"]), float(doc["y"]))
    return {
        "id": f"k_{doc['id']}",
        "name": doc["place_name"],
        "category": parts[1] if len(parts) > 1 else "기타",
        "walk_min": max(1, math.ceil(dist * DETOUR / WALK_M_PER_MIN)),
        "tags": auto_tags(doc["category_name"], doc["place_name"]),
        "is_active": True,
        "address": doc.get("road_address_name") or doc.get("address_name"),
        "place_url": doc.get("place_url"),
        "kakao_category": doc["category_name"],
        "distance_m": round(dist),
    }


def fetch_restaurants(api_key: str, radius_m: int, address: str | None = None,
                      origin: tuple[float, float] | None = None, transport=None) -> list[dict]:
    with httpx.Client(headers={"Authorization": f"KakaoAK {api_key}"}, timeout=10, transport=transport) as client:
        origin = origin or find_origin(client, address)
        x, y = origin
        dy = radius_m / 111_320
        dx = dy / math.cos(math.radians(y))
        docs = _search_rect(client, (x - dx, y - dy, x + dx, y + dy))
    found = {}
    for d in docs:
        r = to_restaurant(d, origin)
        if r["distance_m"] <= radius_m and r["category"] not in EXCLUDE_CATEGORIES:
            found[r["id"]] = r
    return sorted(found.values(), key=lambda r: r["distance_m"])


def merge(fetched: list[dict], existing: list[dict], retag: bool = False) -> list[dict]:
    """다시 가져와도 직접 고친 태그·사용 여부는 유지한다 (retag=True면 태그를 새로 추정)."""
    old = {r["id"]: r for r in existing}
    out = []
    for r in fetched:
        if r["id"] in old:
            r = r | {"is_active": old[r["id"]]["is_active"]} | ({} if retag else {"tags": old[r["id"]]["tags"]})
        out.append(r)
    return out


def import_to(path, api_key: str, radius_m: int, address: str | None = None,
              origin: tuple[float, float] | None = None, retag: bool = False, transport=None) -> list[dict]:
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    restaurants = merge(fetch_restaurants(api_key, radius_m, address, origin, transport), existing, retag)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in restaurants) + "\n]\n",
                    encoding="utf-8")
    return restaurants


def settings() -> dict:
    """환경 변수에서 가져오기 설정을 읽는다."""
    key = os.environ.get("KAKAO_REST_API_KEY")
    if not key:
        raise KakaoError("KAKAO_REST_API_KEY 환경 변수가 비어 있어요 (.env에 넣어 주세요).")
    origin = os.environ.get("LUNCH_ORIGIN")
    address = os.environ.get("COMPANY_ADDRESS")
    if not origin and not address:
        raise KakaoError("COMPANY_ADDRESS(회사 주소) 또는 LUNCH_ORIGIN(경도,위도)을 .env에 넣어 주세요.")
    return {"api_key": key, "address": address,
            "origin": tuple(float(v) for v in origin.split(",")) if origin else None,
            "radius_m": int(os.environ.get("LUNCH_RADIUS_M", "800"))}
