"""진짜 설득: 발언에 붙은 근거(메뉴·공정성·무난함)를 코드가 사실 확인하고, 확인된 근거가 듣는 사람의 허용 폭을 넓힌다.

선두 식당이 내 최선보다 덜 좋은 정도(차이)가 허용 폭 이하가 되면 설득된 것이다.
허용 폭 = 태도 기본값 + 라운드마다 조금씩 + 지난 라운드에 나를 향해 나온 '확인된' 근거들.
"""
import re
from dataclasses import dataclass, field

from server.kakao import text_tags
from server.negotiation.protocol import Argument, Message, State
from server.preferences import wanted_tags

BASE_TOLERANCE = {"peacemaker": 1.0, "negotiator": 0.6, "stubborn": 0.3}
PER_ROUND = 0.15
BONUS = {"menu": 0.3, "fairness": 0.2, "group": 0.2}
BACKING = ("propose", "support", "counter_propose", "concede")  # 이미 그곳을 밀거나 받아들인 발언
# 메뉴 이름이 아닌 성격 태그. '면'이 '짜장면'에 들어 있다고 짜장면이 있는 걸로 치면 안 된다.
GENERIC = {"국물", "해장", "면", "밥", "빵", "고기", "해산물", "해산물메뉴", "매운맛", "샐러드", "가벼움", "저칼로리",
           "담백", "기름진", "든든", "가성비", "호불호", "저녁", "마라", "내장", "날것", "양고기", "한식", "중식", "일식",
           "양식", "분식", "육류", "중국요리", "찌개", "탕", "국"}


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
        if a.menu in GENERIC:  # 거짓 메뉴가 아니라 성격 단어다. 근거로 치지 않고 빼기만 한다 (다시 쓰게 하지 않는다)
            return f"'{a.menu}'는 메뉴 이름이 아니라 성격이라 메뉴 근거가 되지 않는다"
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


def objected(s: State, uid: str, rid: str) -> bool:
    """그 식당에 반대한 적이 있나. 반대한 사람에게 '다 같이 무난하다'는 반대 이유에 대한 답이 아니다."""
    return any(m.agent == uid and m.action == "object" and m.target_restaurant_id == rid for m in s.history)


def heard(s: State, uid: str, rnd: int, rid: str) -> tuple[float, list[str]]:
    """지난 라운드에 rid를 밀며 나에게 나온 확인된 근거: (허용 폭 보너스, 설명들)."""
    reasons, bonus, seen = [], 0.0, set()
    for m in s.history:
        if m.round != rnd - 1 or m.agent == uid or m.target_restaurant_id != rid:
            continue
        for a in m.arguments:
            if (a.kind == "menu" and a.to != uid) or (a.kind == "fairness" and a.to not in (None, uid)):
                continue
            # '다 같이 무난함'은 누가 말해도 같은 사실 하나라 한 번만 센다
            key = ("*", a.kind) if a.kind == "group" else (m.agent, a.kind)
            if key in seen or verify(s, m.agent, rid, a):
                continue
            if a.kind == "fairness" and s.points.get(m.agent, 0) <= s.points.get(uid, 0):
                continue
            if a.kind == "group" and objected(s, uid, rid):
                continue
            seen.add(key)
            bonus += BONUS[a.kind]
            reasons.append(describe(s, m.agent, a))
    return bonus, reasons


def base_tolerance(s: State, uid: str, rnd: int) -> float:
    return BASE_TOLERANCE[s.users[uid]["negotiation_style"]] + PER_ROUND * max(0, rnd - 2)


def last_said(s: State, uid: str) -> Message | None:
    return next((m for m in reversed(s.history) if m.agent == uid), None)


def worst(s: State, rid: str) -> float:
    return min(s.preds[(u, rid)] for u in s.users)


def persuasion(s: State, uid: str, rnd: int) -> tuple[bool, list[str], float, float]:
    """(받아들이나, 설득한 근거들, 차이, 허용 폭). 선두가 이미 내 최선이면 차이 0이라 받아들일 필요가 없다.
    근거들은 근거가 있어야 받아들인 경우(설득)에만 돌려준다. 라운드가 길어져 받아들인 건 설득이 아니라 양보다."""
    leader = s.leader(rnd)
    gap = max(s.preds[(uid, r)] for r in s.shortlist) - s.preds[(uid, leader)]
    bonus, reasons = heard(s, uid, rnd, leader)
    base = base_tolerance(s, uid, rnd)
    tol = base + bonus
    # 이미 선두를 밀고 있었다면 설득된 게 아니다 (자기 제안을 계속 지지하는 경우)
    prev = last_said(s, uid)
    backing = prev is not None and prev.target_restaurant_id == leader and prev.action in BACKING
    return 0 < gap <= tol and not backing, reasons if gap > base else [], gap, tol


FAIRER = 0.2  # 절충안이 '더 공평하다'고 볼 최소 차이: 가장 덜 만족하는 사람의 예상 만족도


def swayed(s: State, uid: str, rnd: int) -> tuple[str | None, list[str]]:
    """선두가 한 번 정해지면 끝까지 가지 않게: 지난 라운드에 나온 절충안이 선두보다 더 공평하고
    (가장 덜 만족하는 사람이 FAIRER 이상 나음) 나에게 손해가 허용 폭 안이면 그쪽으로 옮겨 간다. (절충안, 이유들)"""
    leader, prev = s.leader(rnd), last_said(s, uid)
    alts = list(dict.fromkeys(m.target_restaurant_id for m in s.history if m.round == rnd - 1 and m.agent != uid
                              and m.action == "counter_propose" and m.target_restaurant_id != leader))
    best = None
    for rid in alts:
        if prev is not None and prev.target_restaurant_id == rid and prev.action in BACKING:
            continue  # 이미 그쪽을 밀고 있다
        if worst(s, rid) < worst(s, leader) + FAIRER:
            continue
        bonus, reasons = heard(s, uid, rnd, rid)
        loss = s.preds[(uid, leader)] - s.preds[(uid, rid)]
        if loss <= base_tolerance(s, uid, rnd) + bonus and (best is None or worst(s, rid) > worst(s, best[0])):
            best = (rid, reasons + [f"다 같이 보면 더 공평함 (가장 아쉬운 사람 {worst(s, leader):.1f} → {worst(s, rid):.1f})"])
    return best or (None, [])


@dataclass
class Stance:
    """한 차례에 코드가 정한 이 사람의 입장. 규칙 발언·지시문·검사·기록이 모두 이것만 읽는다.
    우선순위: 더 공평한 절충안으로 옮김(move_to) > 선두를 받아들임(accepts) > 자유롭게 말함."""
    move_to: str | None = None   # 옮겨 갈 절충안
    move_why: list[str] = field(default_factory=list)
    accepts: bool = False        # 선두에 support·concede 해야 함 (move_to가 있으면 False)
    reasons: list[str] = field(default_factory=list)  # 근거 때문에 받아들였으면 그 근거들 (없으면 양보)
    gap: float = 0.0             # 선두가 내 최선보다 낮은 정도
    tolerance: float = 0.0       # 받아들일 수 있는 차이
    hold: bool = False           # 주인이 귓속말로 "끝까지 버텨": 내 최선을 계속 민다 (반대 횟수 제한을 이번에 풀어 준다)

    def persuaded_by(self, target: str) -> str | None:
        """기록할 설득 근거: 절충안으로 옮겼거나, 근거로 선두를 받아들였을 때만."""
        if self.move_to:
            return "; ".join(self.move_why) if target == self.move_to and self.move_why else None
        return "; ".join(self.reasons) if self.accepts and self.reasons else None


def stance(s: State, uid: str, rnd: int) -> Stance:
    if rnd == 1:
        return Stance()
    alt, why = swayed(s, uid, rnd)
    accepts, reasons, gap, tol = persuasion(s, uid, rnd)
    return Stance(alt, why, accepts and not alt, reasons, gap, tol)


def compromise(s: State) -> str:
    """절충안: 가장 덜 만족하는 사람의 예상 만족도가 가장 높은 후보 (동점이면 그룹 점수)."""
    return max(s.candidates, key=lambda r: (min(s.preds[(u, r)] for u in s.users), s.group_score(r)))


def objectors(s: State, rnd: int) -> list[Message]:
    """선두에 맞서고 있는 사람들의 마지막 발언: 선두에 반대했거나 다른 곳을 절충안으로 낸 경우."""
    leader, last = s.leader(rnd), {}
    for m in s.history:
        if m.round < rnd:
            last[m.agent] = m
    return [m for m in last.values() if (m.action == "object" and m.target_restaurant_id == leader)
            or (m.action == "counter_propose" and m.target_restaurant_id != leader)]


def echoed_supporter(s: State, uid: str, m: Message) -> str | None:
    """'○○님 말씀처럼'으로 인용한 사람이 사실 내 제안에 찬성만 했다면 그 이름. 찬성은 새 근거가 아니다."""
    for name in re.findall(r"([가-힣]{1,4})님(?:의)? ?(?:말씀|말|의견|얘기)(?:처럼|대로|에 동의|에 공감)", m.reason):
        cited = resolve_to(s, name)
        said = [i for i, h in enumerate(s.history) if h.agent == cited]
        if cited == uid or cited not in s.users or not said:
            continue
        i = said[-1]
        h = s.history[i]
        mine_before = any(x.agent == uid and x.target_restaurant_id == h.target_restaurant_id and x.action in BACKING
                          for x in s.history[:i])
        new_for_me = any(a.kind == "menu" and a.to == uid for a in h.arguments)
        if h.action in BACKING and h.target_restaurant_id == m.target_restaurant_id and mine_before and not new_for_me:
            return s.users[cited]["name"]
    return None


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
