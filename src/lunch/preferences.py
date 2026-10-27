"""오늘의 취향 질문과, 답변을 식당 태그·제약으로 바꾸는 규칙. 질문을 바꾸려면 이 파일만 고친다."""

QUESTIONS = [
    {"id": "kinds", "label": "오늘 어떤 종류가 당기나요?", "multi": True,
     "options": ["밥", "면", "빵", "고기", "국물", "샐러드"]},
    {"id": "tastes", "label": "어떤 맛이 좋아요?", "multi": True, "options": ["매운맛", "담백", "기름진"]},
    {"id": "amount", "label": "얼마나 먹고 싶어요?", "multi": False, "options": ["가볍게", "보통", "든든하게"]},
    {"id": "avoid", "label": "오늘은 피하고 싶은 음식은?", "multi": True,
     "options": ["한식", "중식", "일식", "양식", "분식", "아시안", "샐러드·포케"]},
    {"id": "budget", "label": "오늘 예산은?", "multi": False, "options": ["8천원", "1만원", "1만2천원", "1만5천원"]},
    {"id": "walk", "label": "오늘 얼마나 걸을 수 있어요?", "multi": False, "options": ["5분", "10분", "15분"]},
]
NOTE_LABEL = "한마디 (예: 어제 회식해서 해장하고 싶어요)"

BUDGET = {"8천원": 8000, "1만원": 10000, "1만2천원": 12000, "1만5천원": 15000}
WALK = {"5분": 5, "10분": 10, "15분": 15}
AMOUNT_TAGS = {"가볍게": "가벼움", "든든하게": "든든"}
AVOID_CATEGORIES = {
    "한식": {"한식", "국밥", "칼국수"}, "중식": {"중식"}, "일식": {"일식"}, "양식": {"양식", "베이커리"},
    "분식": {"분식"}, "아시안": {"베트남"}, "샐러드·포케": {"샐러드", "포케"},
}


def wanted_tags(answers: dict) -> set[str]:
    tags = set(answers.get("kinds", [])) | set(answers.get("tastes", []))
    if answers.get("amount") in AMOUNT_TAGS:
        tags.add(AMOUNT_TAGS[answers["amount"]])
    return tags


def avoided(answers: dict, category: str) -> bool:
    return any(category in AVOID_CATEGORIES[a] for a in answers.get("avoid", []))


def budget_walk(answers: dict, profile: dict) -> tuple[int, int]:
    """오늘 입력한 예산·거리가 있으면 프로필 기본값보다 우선한다."""
    return (BUDGET.get(answers.get("budget"), profile["budget"]),
            WALK.get(answers.get("walk"), profile["max_walk_min"]))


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
