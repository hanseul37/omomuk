"""오늘의 취향 질문과, 답변을 식당 태그·제약으로 바꾸는 규칙. 질문을 바꾸려면 이 파일만 고친다."""

QUESTIONS = [
    {"id": "kinds", "label": "오늘 어떤 종류가 당기나요?", "multi": True,
     "options": ["밥", "면", "빵", "고기", "국물", "샐러드"]},
    {"id": "tastes", "label": "어떤 맛이 좋아요?", "multi": True, "options": ["매운맛", "담백", "기름진"]},
    {"id": "amount", "label": "얼마나 먹고 싶어요?", "multi": False, "options": ["가볍게", "보통", "든든하게"]},
    {"id": "avoid", "label": "오늘은 피하고 싶은 음식은?", "multi": True,
     "options": ["한식", "중식", "일식", "양식", "분식", "아시안", "샐러드·포케"]},
    {"id": "walk", "label": "오늘 얼마나 걸을 수 있어요?", "multi": False, "options": ["5분", "10분", "15분", "상관 없음"]},
]
OPTIONS_BY_ID = {q["id"]: q["options"] for q in QUESTIONS}
POLARIZING = ["마라", "내장", "날것", "양고기"]  # 식당 태그 (kakao.TAG_RULES). 프로필에서 좋아요/모름/싫어요
NOTE_LABEL = "한마디 (예: 어제 회식해서 해장하고 싶어요)"

WALK = {"5분": 5, "10분": 10, "15분": 15}
AMOUNT_TAGS = {"가볍게": "가벼움", "든든하게": "든든"}
OPPOSITE_AMOUNT = {"가볍게": "든든", "든든하게": "가벼움"}
AVOID_CATEGORIES = {
    # 카카오 2단계 분류(한식·중식·아시아음식 등)와 세부 분류 태그를 함께 본다.
    "한식": {"한식", "국밥", "칼국수"}, "중식": {"중식"}, "일식": {"일식"},
    "양식": {"양식", "베이커리", "패스트푸드", "패밀리레스토랑"}, "분식": {"분식"},
    "아시안": {"베트남", "아시아음식"}, "샐러드·포케": {"샐러드", "포케"},
}


def wanted_tags(answers: dict) -> set[str]:
    tags = set(answers.get("kinds", [])) | set(answers.get("tastes", []))
    if answers.get("amount") in AMOUNT_TAGS:
        tags.add(AMOUNT_TAGS[answers["amount"]])
    return tags


def options(r: dict) -> list[set[str]]:
    """한 번에 먹을 수 있는 태그 묶음: 대표 메뉴(이름에서 찾은 것, 없으면 식당 기본 태그) + 메뉴판의 메뉴별 태그.
    태그를 다 합치지 않고 메뉴 하나씩 보는 이유: 닭갈비·막국수 집이 '고기+면' 한 그릇처럼 계산되지 않게."""
    base = [set(d["tags"]) for d in r.get("dishes") or []] or [set(r["tags"])]
    return base + [set(m["tags"]) for m in r.get("menus", [])]


def best_match(opts: list[set[str]], tags: set[str]) -> int:
    return max((len(o & tags) for o in opts), default=0)


def wrong_amount(answers: dict, opts: list[set[str]]) -> bool:
    """든든하게를 골랐는데 가벼운 것만 있는 곳처럼, 원하는 양과 반대인 식당."""
    amount = answers.get("amount")
    if amount not in AMOUNT_TAGS:
        return False
    every = set().union(*opts)
    return OPPOSITE_AMOUNT[amount] in every and AMOUNT_TAGS[amount] not in every


def has_other_menu(menus, polar) -> bool:
    """메뉴판에 그 호불호 음식이 아닌 메뉴가 있다 (예: 곱창집의 고기국밥)."""
    return any(not (set(m["tags"]) & set(polar)) for m in menus)


def polarizing_unwanted(tags, liked, menus=()) -> bool:
    """호불호 음식점인데, 그 음식을 좋아한다고 한 적이 없고 메뉴판에 다른 메뉴도 없는 경우."""
    polar = set(tags) & set(POLARIZING)
    return "호불호" in tags and not (polar & set(liked)) and not has_other_menu(menus, polar)


def avoided(answers: dict, category: str, tags=()) -> bool:
    names = {category, *tags}
    return any(names & AVOID_CATEGORIES[a] for a in answers.get("avoid", []))


def walk_limit(answers: dict) -> int | None:
    """오늘 입력한 최대 도보(분). 입력이 없으면 제한 없음."""
    return WALK.get(answers.get("walk"))


def describe(answers: dict) -> str:
    """프롬프트용 한 줄 요약."""
    parts = []
    for q in QUESTIONS:
        v = answers.get(q["id"])
        if v:
            parts.append(f"{q['label']} {', '.join(v) if isinstance(v, list) else v}")
    if answers.get("note"):
        parts.append(f"한마디: {answers['note']}")
    return " / ".join(parts) or "(입력 없음)"
