import difflib
import hashlib
import json
import re
import sys
import zlib
from collections import Counter
from string import Template

from openai import APIError

from server.llm.client import LLMFormatError, chat_json
from server.negotiation.persuasion import (Stance, auto_arguments, compromise, echoed_supporter, josa, missing_menu,
                                          objectors, resolve_to, stance, verify)
from server.negotiation.protocol import CheckError, Message, State
from server.preferences import CHARACTERS, OPTIONS_BY_ID, describe, walk_limit, wanted_tags
from server.storage.db import ROOT

PROMPTS = ROOT / "prompts"
PROMPT_FILES = ["agent.md", "mediator.md"]
STYLES = {
    "peacemaker": "양보형: 갈등을 피하고, 다수 의견이 보이면 먼저 양보한다. 다정하고 부드러운 존댓말",
    "negotiator": "절충형: 모두가 받아들일 만한 절충안을 찾아 제안한다. 차분하고 논리적인 존댓말",
    "stubborn": "고집형: 자기 1순위를 끝까지 주장하다가 마지막에야 양보한다. 직설적이고 짧은 존댓말",
}
MAX_REASON = 110  # 발언 최대 글자 수 (화면 말풍선이 길어지지 않게)
STUBBORN_UNTIL = 3  # 고집쟁이는 이 라운드까지 반대한다
FOREIGN = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")  # 모델이 가끔 섞는 일본어·한자
STOCK = re.compile(r"태그|예상 만족도|압축 후보|취향(에|과|이랑) (딱|잘) 맞|당기(거든요|네요|는 날)|다 같이 가기 (괜찮|무난)")  # 모든 에이전트가 똑같이 쓰던 상투어
SELF_HONOR = re.compile(r"드시|드셔|원하시|싶으시|하시고|계시")
POLITE_END = ("요", "니다", "죠", "니까")  # 동료끼리는 항상 존댓말 (~요, ~습니다)
# 각자 준 별점은 비공개 (예상 만족도에만 반영된다). "별 한 개 드린 곳" 같은 말을 막는다. '별로'는 막지 않는다.
RATING = re.compile(r"별점|★|☆|별 ?(한|두|세|네|다섯|[1-5]) ?개|평가(를|했|한|가)|점 ?(줬|주었|드렸|매겼)")
VISIT = re.compile(r"가 ?봤는데|먹어 ?봤는데|가 ?봤더니|먹어 ?봤더니|갔을 때|가 ?본 적|먹어 ?본 적|맛이 (별로|없었)")
PAST = re.compile(r"지난번|저번|지난 협상|지난주|예전에|전에도|번에도")  # 지난 협상을 근거로 드는 표현
RID = re.compile(r"\b[a-z]_\d+")  # r_007, k_12345 같은 식당 ID


def prompt_version() -> str:
    data = b"".join((PROMPTS / f).read_bytes() for f in PROMPT_FILES)
    return hashlib.sha256(data).hexdigest()[:8]


def render(prompt_file: str, /, **values) -> str:
    return Template((PROMPTS / prompt_file).read_text(encoding="utf-8")).substitute(values)


def dump(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def menu_fit_lines(s: State, rids) -> str:
    """후보마다 메뉴별로 누구의 취향과 맞는지 (오늘 고른 종류·맛, 없으면 평소 좋아하는 맛).
    '비빔밥도 제육도 있어서 둘 다 만족' 같은 근거를 LLM이 지어내지 않고 이 사실로 말하게 한다."""
    wants = {u: wanted_tags(s.answers.get(u, {})) or set(p["preferences"].get("tastes", []))
             for u, p in s.users.items()}
    lines = []
    for rid in rids:
        r = s.candidates[rid]
        named = ([(d["name"], set(d["tags"])) for d in r.get("dishes") or []]
                 + [(m["name"], set(m["tags"])) for m in r.get("menus", [])]
                 or [("·".join(r["tags"][:3]) or r["category"], set(r["tags"]))])
        parts = [f"{name} → {', '.join(s.users[u]['name'] + '님' for u in who)}"
                 for name, tags in named if (who := [u for u in s.users if tags & wants[u]])]
        lines.append(f"- {r['name']}: " + (" / ".join(parts) or "맞는 사람이 뚜렷하지 않음"))
    return "\n".join(lines)


def candidate_lines(s: State, rids, uid=None) -> str:
    lines = []
    for rid in rids:
        r = s.candidates[rid]
        line = (f"- {rid} {r['name']} | {r['category']} | 도보 {r['walk_min']}분"
                f" | 태그: {', '.join(r['tags'])}")
        if r.get("dishes"):
            line += " | 대표 메뉴(각각 따로 파는 메뉴): " + ", ".join(d["name"] for d in r["dishes"])
        if r.get("menus"):
            line += " | 메뉴: " + ", ".join(m["name"] + (f" {m['price']:,}원" if m["price"] else "") for m in r["menus"])
        if uid:
            line += f" | 내 예상 만족도 {s.preds[(uid, rid)]:.1f}/5"
            if rt := s.ratings.get((uid, rid)):  # 내 평가만, 판단용 (발언으로 밝히지 않는다)
                ate = f", 먹은 메뉴: {', '.join(rt['menus'])}" if rt["menus"] else ""
                line += f" | 내 지난 평가(비공개) ★{rt['avg']:.1f} ({rt['n']}번{ate})"
        lines.append(line)
    return "\n".join(lines)


HISTORY_TAIL = re.compile(r"\s*(\[근거:[^\]]*\]|/ 양보 조건:.*)\s*$")


REPEAT_RATIO = 0.75  # 0.65는 다른 말을 해도 걸려 규칙 발언 대체의 대부분을 차지했다 (docs/troubleshooting.md 18번)


def history_lines(s: State) -> str:
    if not s.history:
        return "(아직 없음)"
    names = {u: p["name"] for u, p in s.users.items()} | {"mediator": "중재자"}
    return "\n".join(
        f"[R{m.round}] {names[m.agent]}: {m.action} {m.target_restaurant_id} {s.candidates[m.target_restaurant_id]['name']}"
        + f" - {m.reason}"
        + (" [근거: " + ", ".join(f"{a.kind}{'→' + a.to if a.to else ''}{' ' + a.menu if a.menu else ''}"
                                   for a in m.arguments) + "]" if m.arguments else "")
        + (f" / 양보 조건: {m.concession}" if m.concession else "")
        for m in s.history)


SAY = {"가벼움": "가벼운 거", "든든": "든든한 거", "매운맛": "매운 거", "담백": "담백한 거", "기름진": "기름진 거"}


def rule_message(uid: str, rnd: int, s: State, st: Stance | None = None) -> Message:
    """규칙 기반 발언. mock LLM 응답이자 3단계 대량 시뮬레이션용 정책이다.
    LLM 발언이 검사를 끝내 통과하지 못할 때도 쓰이므로, 근거(내 취향·남의 메뉴·전체 순위)를 담아 말한다."""
    name = lambda rid: s.candidates[rid]["name"]
    pick = lambda *opts: opts[(zlib.crc32(uid.encode()) + rnd) % len(opts)]  # 사람마다 다르고 라운드마다 돌아가는 표현
    want = wanted_tags(s.answers.get(uid, {}))

    def why(rid: str, args) -> str:
        mine = [t for t in s.candidates[rid]["tags"] if t in want][:2]
        parts = [f"오늘 {', '.join(SAY.get(t, t) for t in mine)} 당기는데 딱이에요."] if mine else []
        parts += [f"{s.users[a.to]['name']}님 드실 {a.menu}도 있어요." for a in args if a.kind == "menu"][:1]
        parts += ["다 같이 보면 제일 무난해요." for a in args if a.kind == "group"]
        return " ".join(parts[:2])

    def msg(action, rid, opener, concession=None, reasons=True):
        args = auto_arguments(s, uid, rid) if action in ("propose", "support", "counter_propose") else []
        return Message(agent=uid, round=rnd, action=action, target_restaurant_id=rid,
                       score=round(s.preds[(uid, rid)], 1), concession=concession, arguments=args,
                       reason=(opener + " " + why(rid, args)).strip() if reasons else opener)

    mine = s.ranked(uid)
    if rnd == 1:
        n = name(mine[0])
        return msg("propose", mine[0], pick(f"{josa(n, '이/가')} 제일 끌려요.", f"저는 {josa(n, '으로/로')} 가고 싶어요.",
                                            f"{n} 어떠세요?"))
    leader = s.leader(rnd)
    n = name(leader)
    st = st or stance(s, uid, rnd)
    if st.hold:  # 주인이 끝까지 버티라고 했다: 압축 후보 중 내 최선을 민다
        best = best_in_shortlist(s, uid)
        b = name(best)
        if best == leader:
            return msg("support", leader, pick(f"저는 {josa(b, '이/가')} 제일 좋아요.", f"{b} 그대로 가요."))
        return msg("counter_propose", best, pick(f"그래도 저는 {josa(b, '이/가')} 좋아요.", f"저는 {josa(b, '으로/로')} 가고 싶어요."))
    if alt := st.move_to:
        a = name(alt)
        return msg("support", alt, pick(f"듣고 보니 {josa(a, '이/가')} 다 같이 가기 더 낫겠네요.",
                                        f"좋아요, 저도 {josa(a, '으로/로')} 옮길게요."), reasons=False)
    prev = next((m for m in reversed(s.history) if m.agent == uid), None)
    if prev and prev.action in ("support", "concede") and prev.target_restaurant_id == leader:
        return msg("support", leader, pick("네, 저는 그대로 좋아요.", f"저도 {josa(n, '으로/로')} 가는 걸로 할게요.",
                                           "아까 말씀드린 대로 저는 괜찮아요."), reasons=False)
    if leader in mine[:2]:
        return msg("support", leader, pick(f"{n} 좋아요.", f"저도 {n}에 한 표요.", f"{josa(n, '이면/면')} 저도 좋아요."))
    if st.accepts:
        menus = [a.menu for m in s.history if m.round == rnd - 1 and m.target_restaurant_id == leader
                 for a in m.arguments if a.kind == "menu" and a.to == uid]
        return msg("concede", leader, f"{menus[0]}도 있다니 저도 {josa(n, '으로/로')} 할게요." if menus else
                   f"말씀 듣고 보니 {josa(n, '이/가')} 낫겠네요." if st.reasons else f"이번엔 {josa(n, '으로/로')} 맞출게요.")
    style = s.users[uid]["negotiation_style"]
    if style == "negotiator":
        alt = max(s.shortlist, key=lambda r: s.preds[(uid, r)] + s.group_score(r))
        # 그룹 점수가 선두보다 크게 낮은 곳, 나한테도 선두보다 못한 곳은 내세우지 않는다.
        if (alt != leader and s.group_score(alt) >= s.group_score(leader) - 1.0
                and s.preds[(uid, alt)] > s.preds[(uid, leader)]):
            a = name(alt)
            m = msg("counter_propose", alt, pick(f"{josa(a, '은/는')} 어떨까요?", f"차라리 {josa(a, '이/가')} 낫지 않을까요?"))
            if m.reason.endswith("?"):  # 내세울 근거가 없으면 절충이라는 점이라도 말한다
                m.reason += f" {n}보다는 다 같이 가기 나을 것 같아서요."
            return m
    if style == "stubborn" and rnd <= STUBBORN_UNTIL:
        best = name(mine[0])
        return msg("object", leader, pick(f"{n}보다는 {josa(best, '이/가')} 어떨까요? ",
                                          f"그래도 저는 {best} 쪽이 더 좋을 것 같아요. ")
                   + why(mine[0], auto_arguments(s, uid, mine[0])), reasons=False)
    return msg("concede", leader, pick(f"이번엔 {josa(n, '으로/로')} 양보할게요.", f"좋아요, 오늘은 {josa(n, '으로/로')} 가요."),
               "다음엔 제 의견을 먼저 들어 주세요.", reasons=False)


def private_terms(user: dict) -> list[str]:
    terms = []
    for v in user["private"].values():
        for text in v if isinstance(v, list) else [v]:
            text = str(text)
            terms += [text] + [w for w in text.split() if len(w) >= 2]
    return terms


def best_in_shortlist(s: State, uid: str) -> str:
    return max(s.shortlist, key=lambda r: s.preds[(uid, r)])


def may_object(style: str, rnd: int, mine: list[Message]) -> bool:
    """반대를 계속 되풀이하면 협상이 끝나지 않는다. 고집쟁이만 STUBBORN_UNTIL까지, 나머지는 한 번만."""
    if style == "stubborn":
        return rnd <= STUBBORN_UNTIL
    return not any(m.action == "object" for m in mine)


def check_text(reason: str) -> None:
    if RID.search(reason):
        raise CheckError("restaurant_id", "reason에 r_007 같은 식당 ID를 쓰지 말고 식당 이름으로 말해라")
    if FOREIGN.search(reason):
        raise CheckError("foreign", "reason은 한국어로만 쓴다 (일본어·한자 금지)")


def wrong_honorific(reason: str, my_name: str) -> str | None:
    """자기를 3인칭으로 부르거나('민호님'), 자기 행동에 높임말을 쓰는 경우('제가 드시고')."""
    if my_name in reason:  # '민호님도 동의하신', '지훈처럼:' 같은 자기 이름 호칭
        return f"'{my_name}'은(는) 나 자신이다. 내 이름을 쓰지 말고 '저'라고 말해라"
    for sent in re.split(r"(?<=[.!?…])\s+", reason):
        if (re.search(r"(^|\s)(저는|저도|제가|제게|저한테)", sent) and SELF_HONOR.search(sent)
                and not re.search(r"[가-힣]+님", sent)):
            return f"'{sent}': 내 행동에는 높임말(드시다·원하시다 등)을 쓰지 않는다. '먹고 싶어요'처럼 말해라"
    return None


def impolite(reason: str) -> str | None:
    """존댓말로 끝나지 않는 문장 (끝의 문장부호·이모지·물결은 무시). 있으면 그 문장."""
    for sent in re.split(r"(?<=[.!?…])\s+", reason.strip()):
        core = re.sub(r"[^가-힣]+$", "", sent)
        if core and not core.endswith(POLITE_END):
            return sent
    return None


def claims_unpicked(reason: str, answers: dict) -> str | None:
    """오늘 종류·맛을 입력했는데 고르지 않은 것을 '당긴다'고 말하면 그 단어. 입력이 없으면 검사하지 않는다."""
    for qid in ("kinds", "tastes"):
        mine = set(answers.get(qid, []))
        if not mine:
            continue
        for word in set(OPTIONS_BY_ID[qid]) - mine:
            if re.search(rf"{word}[^.,!?]{{0,8}}당[기겨긴]", reason):
                return word
    return None


def copies_others(uid: str, reason: str, s: State) -> bool:
    return any(difflib.SequenceMatcher(None, reason, h.reason).ratio() > 0.75
               for h in s.history if h.agent != uid)


def repeats_myself(uid: str, reason: str, s: State) -> bool:
    """지난 내 발언과 거의 같은 문장 (단어 몇 개만 바꾼 되풀이).
    식당 이름은 빼고 비교한다: 같은 곳을 미는 사람은 매번 이름을 말해서, 짧은 발언은 이름만으로 비슷해진다."""
    names = sorted({n for r in s.candidates.values() if r.get("name") for n in (r["name"], r["name"].split()[0])},
                   key=len, reverse=True)
    strip = (lambda t: re.sub("|".join(map(re.escape, names)), "", t)) if names else (lambda t: t)
    mine = strip(reason)
    return any(difflib.SequenceMatcher(None, mine, strip(h.reason)).ratio() > REPEAT_RATIO
               for h in s.history if h.agent == uid)


def overused(s: State, top: int = 8) -> str:
    """이번 대화에서 세 발언 이상에 나온 두 어절 표현. LLM에게 피하라고 알려 준다."""
    seen = Counter()
    for m in s.history:
        words = re.sub(r"[.,!?…]", " ", m.reason).split()
        seen.update(list(dict.fromkeys(" ".join(p) for p in zip(words, words[1:]))))  # 발언당 한 번, 순서 유지
    common = [p for p, n in seen.most_common(top) if n >= 3]
    return ", ".join(f"'{p}'" for p in common) or "(아직 없음)"


def make_check(uid: str, rnd: int, s: State, st: Stance | None = None):
    st = st or stance(s, uid, rnd)  # 재시도 동안 대화 기록은 그대로라 입장도 그대로다

    def check(m: Message) -> None:
        # 대화 기록 줄의 꼬리('[근거: group]', '/ 양보 조건: ...')를 발언에 따라 붙이는 경우: 떼어 내면 된다
        m.reason = HISTORY_TAIL.sub("", m.reason).strip()
        allowed = list(s.candidates) if rnd == 1 else s.shortlist
        if m.target_restaurant_id not in allowed:
            raise CheckError("target", f"target_restaurant_id는 {allowed} 중 하나여야 한다")
        if rnd == 1 and m.action != "propose":
            raise CheckError("action", "1라운드 action은 propose다")
        # veto는 받지 않는다: 후보는 이미 하드 제약으로 걸렀고, 받으면 반대 횟수·점수 검사를 건너뛴다
        if rnd > 1 and m.action in ("propose", "decide", "veto"):
            raise CheckError("action", "2라운드부터 action은 support, object, counter_propose, concede 중 하나다")
        if m.action in ("object", "concede") and m.target_restaurant_id != s.leader(rnd):
            raise CheckError("leader", f"object·concede의 target은 현재 선두 {s.leader(rnd)}다. 다른 곳을 원하면 counter_propose")
        # 근거: 이름으로 적은 대상은 id로 바꾸고, 확인되지 않는 근거는 그 근거만 뺀다 (설득 효과도 없다).
        # 발언까지 버리면 규칙 발언으로 대체돼 버린다. 다만 후보에 없는 메뉴를 있다고 하면 다시 쓰게 한다.
        kept = []
        for a in m.arguments:
            a.to = resolve_to(s, a.to)
            err = verify(s, uid, m.target_restaurant_id, a)
            if missing_menu(err):
                raise CheckError("false_argument", f"근거(arguments)가 사실이 아니다: {err}")
            if not err:
                kept.append(a)
        m.arguments = kept
        if (alt := st.move_to) and (m.action not in ("support", "counter_propose") or m.target_restaurant_id != alt):
            raise CheckError("swayed", f"절충안 {alt}이(가) 더 공평하고 나에게도 손해가 크지 않다 ({'; '.join(st.move_why)}). "
                             f"{alt}에 support 하고 왜 옮기는지 말해라")
        if st.accepts and (m.action not in ("support", "concede") or m.target_restaurant_id != s.leader(rnd)):
            raise CheckError("persuaded", f"이번 라운드에 설득됐다 (근거: {'; '.join(st.reasons)}). "
                             f"선두 {s.leader(rnd)}에 support 또는 concede 하고, 무엇에 설득됐는지 말해라" if st.reasons else
                             f"선두 {s.leader(rnd)}와 내 최선의 차이가 받아들일 만하다. support 또는 concede 해라")
        if st.hold and (best := best_in_shortlist(s, uid)) != s.leader(rnd) and m.action not in ("object", "counter_propose"):
            raise CheckError("whisper", f"주인이 끝까지 버티라고 했다. {best}을(를) counter_propose 하거나 선두에 object 해라")
        mine = [h for h in s.history if h.agent == uid]
        # 예상 만족도와 어긋나는 반대·절충안은 LLM의 논리 실수다. 점수는 코드가 계산하므로 코드가 막는다.
        mine_score = lambda r: s.preds[(uid, r)]
        if m.action == "object" and mine_score(m.target_restaurant_id) >= max(map(mine_score, s.shortlist)) - 0.3:
            raise CheckError("score_logic", f"이 식당은 압축 후보 중 내 예상 만족도가 가장 높은 편이다"
                             f"({mine_score(m.target_restaurant_id):.1f}/5). 반대하지 말고 support 해라")
        if (rnd > 1 and m.action == "counter_propose"
                and mine_score(m.target_restaurant_id) < mine_score(s.leader(rnd))):
            raise CheckError("score_logic", "지금 선두보다 내 예상 만족도가 낮은 곳을 절충안으로 내지 마라")
        if m.action == "object" and not st.hold and not may_object(s.users[uid]["negotiation_style"], rnd, mine):
            raise CheckError("repeat", "이미 반대했다. 이번엔 counter_propose로 절충안을 내거나 concede로 양보해라")
        pushed = {h.target_restaurant_id for h in mine if h.action == "counter_propose"}
        if (m.action == "counter_propose" and m.target_restaurant_id in pushed and m.target_restaurant_id != s.leader(rnd)
                and not st.hold and not (s.users[uid]["negotiation_style"] == "stubborn" and rnd <= STUBBORN_UNTIL)):
            raise CheckError("repeat", "같은 절충안을 이미 냈다. 다른 절충안을 내거나 support·concede 해라")
        if repeats_myself(uid, m.reason, s):
            raise CheckError("repeat", "지난 내 발언을 그대로 반복하지 마라. 문장 틀부터 바꿔 새 근거나 앞사람에 대한 반응으로 말해라")
        check_text(m.reason)
        if len(m.reason) > MAX_REASON:
            raise CheckError("too_long", f"reason이 {len(m.reason)}자다. 핵심 근거 하나로 {MAX_REASON}자 안에 줄여라")
        if word := claims_unpicked(m.reason, s.answers.get(uid, {})):
            raise CheckError("unpicked", f"오늘 '{word}'을(를) 고르지 않았다. 오늘의 취향에 적힌 것만 내 취향으로 말해라")
        if who := echoed_supporter(s, uid, m):
            raise CheckError("echo", f"{who}님은 내 제안에 찬성했을 뿐 새 근거를 낸 게 아니다. '{who}님 말씀처럼'으로 인용하지 말고 "
                             "내 근거로 말하거나, 반대하는 사람의 걱정에 답해라")
        if copies_others(uid, m.reason, s):
            raise CheckError("copy", "다른 사람 발언을 따라 하지 말고 내 취향·내 근거로 새로 말해라")
        if wrong := wrong_honorific(m.reason, s.users[uid]["name"]):
            raise CheckError("honorific", wrong)
        if casual := impolite(m.reason):
            raise CheckError("impolite", f"'{casual}'처럼 반말로 끝나는 문장이 있다. 모든 문장을 존댓말(~요, ~습니다)로 끝내라")
        if stock := STOCK.search(m.reason):
            raise CheckError("stock", f"'{stock.group(0)}' 같은 상투적인 말 대신 내 캐릭터 말투로 새롭게 말해라")
        if RATING.search(text := m.reason + (m.concession or "")) or VISIT.search(text):
            raise CheckError("rating_leak", "내 지난 평가와 방문 경험은 말하지 않는다. '거기보다는 ○○는 어떨까요?'처럼 대안을 권해라")
        if not s.points.get(uid) and PAST.search(m.reason + (m.concession or "")):
            raise CheckError("past", "최근 양보 기록이 없다. 지난 협상 이야기를 지어내지 말고 오늘 취향으로 말해라")
        text = m.reason + (m.concession or "")
        if any(t in text for t in private_terms(s.users[uid])):
            raise CheckError("private_leak", "비공개 정보를 그대로 말하면 안 된다. 돌려서 표현해라")
    return check


def agent_message(uid: str, rnd: int, s: State) -> tuple[Message, dict]:
    u = s.users[uid]
    st = stance(s, uid, rnd)  # 이 차례의 입장을 한 번 정해 지시문·규칙 발언·검사·기록이 같이 쓴다
    w = s.whispers.get(uid) or {}
    if w.get("kind") == "concede":  # 주인의 귓속말 버튼은 코드가 행동을 정한다 (LLM은 말만)
        st = Stance(accepts=True)
    elif w.get("kind") == "hold":
        st = Stance(hold=True)
    if rnd == 1:
        rids, actions = list(s.candidates), "propose"
        instruction = "후보를 검토하고 가장 원하는 곳 하나를 propose 한다."
    else:
        rids, actions = s.shortlist, "support | object | counter_propose | concede"
        leader = s.leader(rnd)
        yes, no = s.votes(leader, rnd)
        instruction = (f"현재 선두 후보는 {leader} {s.candidates[leader]['name']}이다 "
                       f"(지난 라운드 이 식당에 찬성·양보 {yes}명, 반대 {no}명. 이 숫자와 다른 '다수 의견'을 말하지 않는다). "
                       "압축된 후보 중에서 "
                       "찬성(support), 반대(object), 절충안(counter_propose), 양보(concede) 중 하나를 고른다. "
                       "object·concede의 대상은 현재 선두이고, 다른 곳을 내세우려면 counter_propose를 쓴다. "
                       "같은 반대를 되풀이하지 말고, 이미 반대했다면 절충안을 내거나 양보한다. 협상 스타일을 지킨다.\n"
                       "압축 후보 전체 순위 (모두의 예상 만족도 합, 높을수록 다 같이 무난함): "
                       + ", ".join(f"{i}위 {s.candidates[r]['name']}"
                                   for i, r in enumerate(sorted(s.shortlist, key=s.group_score, reverse=True), 1)))
        alt = st.move_to
        instruction += (f"\n주인({u['name']} 본인)이 귓속말로 끝까지 버티라고 했다. 압축 후보 중 내 최선인 "
                        f"{s.candidates[best_in_shortlist(s, uid)]['name']}을(를) 계속 민다 (선두가 바로 그곳이면 support)." if st.hold else
                        f"\n주인({u['name']} 본인)이 귓속말로 이번엔 양보해도 된다고 했다. 선두에 concede 하고, 이번엔 맞추겠다고 말한다."
                        if w.get("kind") == "concede" else
                        f"\n지난 라운드에 나온 절충안 {s.candidates[alt]['name'] if alt else ''}이(가) 선두보다 더 공평하고 "
                        f"나에게도 손해가 크지 않다 (근거: {'; '.join(st.move_why)}). 그 절충안에 support 하고, "
                        "누구의 어떤 말에 마음이 움직였는지 말한다. 점수 숫자는 말하지 않는다." if alt else
                        "\n당신은 이번 라운드에 설득됐다 (근거: " + "; ".join(st.reasons)
                        + "). 선두에 support 또는 concede 하고, 어떤 근거에 설득됐는지 말한다." if st.accepts and st.reasons else
                        "\n선두가 내 최선과 크게 다르지 않아 받아들일 만하다. 선두에 support 또는 concede 한다. "
                        "설득됐다고 말하지 말고, 이번엔 맞추겠다는 정도로 말한다." if st.accepts else
                        f"\n아직 설득되지 않았다 (선두가 내 최선보다 {st.gap:.1f}점 낮고, 받아들일 수 있는 차이는 {st.tolerance:.1f}). "
                        "다른 곳을 내세우거나 지지할 때는 다른 사람을 설득할 근거를 arguments로 함께 낸다.")
        against = [o for o in objectors(s, rnd) if o.agent != uid]
        if against and not alt and uid not in {o.agent for o in objectors(s, rnd)}:
            fair = compromise(s)
            instruction += ("\n" + ", ".join(f"{s.users[o.agent]['name']}님('{o.reason}')" for o in against)
                            + "이(가) 선두에 맞서고 있다. '순위 1위라 무난하다', '다수가 좋아한다'는 그 반대에 대한 답이 아니다. "
                            "그 사람이 오늘 원하는 메뉴가 선두에 있으면(메뉴별로 맞는 사람 목록) menu 근거로 걱정을 풀어 주고, "
                            f"없으면 모두가 덜 아쉬운 절충안 {s.candidates[fair]['name']}"
                            + ("(압축 후보에 있음)" if fair in s.shortlist else "") + "을(를) 검토한다.")
    walk = walk_limit(s.answers.get(uid, {}))
    prompt = render(
        "agent.md", user_id=uid, name=u["name"], style=STYLES[u["negotiation_style"]],
        people=", ".join(f"{p['name']}={pid}" for pid, p in s.users.items() if pid != uid),
        character=(f"{u['character']}: {CHARACTERS[u['character']]}" if u.get("character") in CHARACTERS
                   else "특별히 없음 (자연스러운 말투)"),
        preferences=dump(u["preferences"]), hard_constraints=dump(u["hard_constraints"]),
        private=dump(u["private"]), walk=f"{walk}분" if walk else "제한 없음",
        points=s.points.get(uid, 0),
        today=describe(s.answers.get(uid, {}) | ({"note": s.notes[uid]} if s.notes.get(uid) else {})),
        candidates=candidate_lines(s, rids, uid), fits=menu_fit_lines(s, rids), history=history_lines(s),
        avoid=overused(s),
        round=rnd, instruction=instruction, actions=actions, allowed=", ".join(rids),
        whisper=(f"주인({u['name']} 본인)이 방금 귓속말로 부탁했다: \"{w['text']}\"\n"
                 "이번 발언에 반영하되, 위의 규칙·비공개 정보·사실 확인은 그대로 지킨다. 귓속말을 받았다는 말은 하지 않는다."
                 if w.get("text") else ""))
    msgs = [{"role": "system", "content": prompt},
            {"role": "user", "content": f"{rnd}라운드 {u['name']}의 발언을 JSON 하나로 출력해."}]
    rule = rule_message(uid, rnd, s, st)
    api_fallback = {"tokens_in": 0, "tokens_out": 0, "latency_ms": 0, "model": "api-error", "attempts": 0,
                    "fallback": "api"}
    if s.api_down:  # 차례마다 백오프 재시도(약 1분)를 다시 기다리면 5명×6라운드가 작업 시간 제한(15분)을 넘는다
        obj, usage = rule, api_fallback
    else:
        try:
            obj, usage = chat_json("agent", msgs, Message, mock_obj=rule, check=make_check(uid, rnd, s, st),
                                   name=f"{s.users[uid]['name']} R{rnd}")
        except LLMFormatError as e:  # 재시도해도 규칙을 못 지키면 협상을 멈추지 않고 규칙 기반 발언으로 대신한다
            obj, usage = rule, e.usage | {"fallback": "format", "violation": (e.usage.get("violations") or [None])[-1]}
            print(f"[규칙 대체] {uid} R{rnd}: {e}", file=sys.stderr)  # 운영 로그에서 LLM이 어떤 규칙을 자주 어기는지 본다
        except APIError as e:  # 백오프 재시도 뒤에도 API가 실패하면 규칙 발언으로 (협상은 멈추지 않는다)
            obj, usage, s.api_down = rule, api_fallback, True
            print(f"[규칙 대체] {uid} R{rnd}: API 실패 {e}", file=sys.stderr)
    # score는 LLM이 적은 값 대신 코드가 계산한 그 사람의 예상 만족도(1~5)로 둔다.
    return obj.model_copy(update={"agent": uid, "round": rnd,
                                  "score": round(s.preds[(uid, obj.target_restaurant_id)], 1),
                                  "persuaded_by": st.persuaded_by(obj.target_restaurant_id)}), usage
