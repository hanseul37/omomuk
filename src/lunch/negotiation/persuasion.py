"""진짜 설득: 발언에 붙은 근거(메뉴·공정성·무난함)를 코드가 사실 확인하고, 확인된 근거가 듣는 사람의 허용 폭을 넓힌다.

선두 식당이 내 최선보다 덜 좋은 정도(차이)가 허용 폭 이하가 되면 설득된 것이다.
허용 폭 = 태도 기본값 + 라운드마다 조금씩 + 지난 라운드에 나를 향해 나온 '확인된' 근거들.
"""
from lunch.kakao import text_tags
from lunch.negotiation.protocol import Argument, Message, State
from lunch.preferences import wanted_tags

BASE_TOLERANCE = {"peacemaker": 1.0, "negotiator": 0.6, "stubborn": 0.3}
PER_ROUND = 0.15
BONUS = {"menu": 0.3, "fairness": 0.2, "group": 0.2}
BACKING = ("propose", "support", "counter_propose", "concede")  # 이미 그곳을 밀거나 받아들인 발언
# 메뉴 이름이 아닌 성격 태그. '면'이 '짜장면'에 들어 있다고 짜장면이 있는 걸로 치면 안 된다.
GENERIC = {"국물", "해장", "면", "밥", "빵", "고기", "해산물", "해산물메뉴", "매운맛", "샐러드", "가벼움", "저칼로리",
           "담백", "기름진", "든든", "가성비", "호불호", "저녁", "마라", "내장", "날것", "양고기", "한식", "중식", "일식",
           "양식", "분식", "육류", "중국요리"}


def josa(word: str, pair: str) -> str:
    """받침에 맞춰 조사를 붙인다: josa('가쯔미', '이/가') → '가쯔미가'. 한글로 끝나지 않으면 '이(가)' 꼴."""
    a, b = pair.split("/")
    if not "가" <= word[-1] <= "힣":
        return f"{word}{a}({b})"
    jong = (ord(word[-1]) - 0xAC00) % 28
    if pair == "으로/로":
        return word + ("로" if jong in (0, 8) else "으로")  # ㄹ 받침은 '로'
    return word + (a if jong else b)


def wants(s: State, uid: str) -> set[str]:
    return wanted_tags(s.answers.get(uid, {})) or set(s.users[uid].get("preferences", {}).get("tastes", []))


def named_options(r: dict) -> list[tuple[str, set[str]]]:
    """식당에서 확인되는 메뉴들: 대표 메뉴, 메뉴판, 그리고 태그(우동·돈까스처럼 메뉴 이름인 태그)."""
    return ([(d["name"], set(d["tags"])) for d in r.get("dishes") or []]
            + [(m["name"], set(m["tags"])) for m in r.get("menus", [])]
            + [(t, set(text_tags(t)) | {t}) for t in r.get("tags", []) if t not in GENERIC])


def group_rank(s: State, rid: str) -> int:
    return sorted(s.shortlist or s.candidates, key=s.group_score, reverse=True).index(rid) + 1 \
        if rid in (s.shortlist or s.candidates) else 99


def resolve_to(s: State, to: str | None) -> str | None:
    """근거 대상: user_id 또는 이름('수아', '수아님')을 user_id로. 모르면 그대로."""
    if to is None or to in s.users:
        return to
    name = to.strip().removesuffix("님").strip()
    return next((u for u, p in s.users.items() if p["name"] == name), to)


def missing_menu(err: str | None) -> bool:
    """후보에 없는 메뉴를 있다고 한 경우: 사실 왜곡이라 근거만 빼지 않고 발언을 다시 쓰게 한다."""
    return bool(err) and "메뉴가 있다는 근거가 없다" in err


def verify(s: State, speaker: str, rid: str, a: Argument) -> str | None:
    """근거가 사실이면 None, 아니면 틀린 이유."""
    if a.kind == "menu":
        if a.to not in s.users or a.to == speaker:
            return "메뉴 근거의 to는 나 말고 다른 참여자의 user_id여야 한다"
        r = s.candidates[rid]
        found = [(n, t) for n, t in named_options(r) if a.menu and (a.menu in n or (len(n) >= 2 and n in a.menu))]
        if not found:
            return f"{r['name']}에 '{a.menu}' 메뉴가 있다는 근거가 없다 (후보 목록의 메뉴·태그만 말한다)"
        if not any(t & wants(s, a.to) for _, t in found):
            return f"'{a.menu}'는 {s.users[a.to]['name']}님이 오늘 원하는 것과 맞지 않는다"
    elif a.kind == "fairness":
        mine, theirs = s.points.get(speaker, 0), s.points.get(a.to, 0) if a.to else 0
        if mine <= theirs:
            return "최근 양보 포인트가 상대보다 높지 않아 공정성 근거를 쓸 수 없다"
    elif a.kind == "group" and group_rank(s, rid) != 1:
        return "그 식당은 압축 후보 전체 순위 1위가 아니다"
    return None


def describe(s: State, speaker: str, a: Argument) -> str:
    who = s.users[speaker]["name"]
    if a.kind == "menu":
        return f"{who}님: {josa(a.menu, '이/가')} 있어 나도 먹을 수 있음"
    return f"{who}님: " + ("지난번 양보를 더 많이 했음" if a.kind == "fairness" else "다 같이 보면 가장 무난함")


def persuasion(s: State, uid: str, rnd: int) -> tuple[bool, list[str], float, float]:
    """(설득됐나, 설득한 근거들, 차이, 허용 폭). 선두가 이미 내 최선이면 차이 0이라 설득될 필요가 없다."""
    leader = s.leader(rnd)
    gap = max(s.preds[(uid, r)] for r in s.shortlist) - s.preds[(uid, leader)]
    reasons, bonus, seen = [], 0.0, set()
    for m in s.history:
        if m.round != rnd - 1 or m.agent == uid or m.target_restaurant_id != leader:
            continue
        for a in m.arguments:
            if (a.kind == "menu" and a.to != uid) or (a.kind == "fairness" and a.to not in (None, uid)):
                continue
            if (m.agent, a.kind) in seen or verify(s, m.agent, leader, a):
                continue
            if a.kind == "fairness" and s.points.get(m.agent, 0) <= s.points.get(uid, 0):
                continue
            seen.add((m.agent, a.kind))
            bonus += BONUS[a.kind]
            reasons.append(describe(s, m.agent, a))
    tol = BASE_TOLERANCE[s.users[uid]["negotiation_style"]] + PER_ROUND * max(0, rnd - 2) + bonus
    # 이미 선두를 밀고 있었다면 설득된 게 아니다 (자기 제안을 계속 지지하는 경우)
    prev = next((m for m in reversed(s.history) if m.agent == uid), None)
    backing = prev is not None and prev.target_restaurant_id == leader and prev.action in BACKING
    return 0 < gap <= tol and not backing, reasons, gap, tol


def auto_arguments(s: State, speaker: str, rid: str) -> list[Argument]:
    """규칙 기반 발언에 붙일 근거: 다른 사람 취향과 맞는 메뉴, 순위 1위면 무난함."""
    args = []
    for u in s.users:
        if u == speaker:
            continue
        hit = next((n for n, t in named_options(s.candidates[rid]) if t & wants(s, u)), None)
        if hit:
            args.append(Argument(kind="menu", to=u, menu=hit))
    if s.shortlist and group_rank(s, rid) == 1:
        args.append(Argument(kind="group"))
    return args[:3]


def label(m: Message, names: dict[str, str]) -> str:
    """화면용: 근거를 한 줄로."""
    return " · ".join(f"메뉴 {a.menu} → {names.get(a.to, a.to)}" if a.kind == "menu" else
                      "공정성(양보 이력)" if a.kind == "fairness" else "다 같이 무난함" for a in m.arguments)
