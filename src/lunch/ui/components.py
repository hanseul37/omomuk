"""화면 조각. 데이터는 받기만 하고 DB·LLM은 건드리지 않는다."""
import json
import math
import re
from html import escape

import streamlit as st

from lunch.negotiation.protocol import Message

AVATARS = ["🐯", "🐰", "🐻", "🦊", "🐼", "🐨", "🐸", "🐧"]
STATUS = {"agreed": "전원 합의", "decided": "중재자 판정"}

CSS = """
<style>
.lunch-card {background: #FFFFFF; border-radius: 14px; padding: 12px 14px;
             margin-bottom: 10px; border: 2px solid #FFE0CC;}
.lunch-card.short {border-color: #FF7A45; box-shadow: 0 2px 8px rgba(255,122,69,.25);}
.lunch-card .name {font-weight: 700; font-size: 1.05rem;}
.lunch-card .meta {opacity: .75; font-size: .85rem; margin: 2px 0 6px;}
.lunch-chip {display: inline-block; background: rgba(255,122,69,.15); border-radius: 999px;
             padding: 1px 8px; margin: 0 4px 4px 0; font-size: .75rem;}
.lunch-result {border-radius: 18px; padding: 20px 22px; color: white;
               background: linear-gradient(135deg, #FF7A45, #FFB347);}
.lunch-result .big {font-size: 1.7rem; font-weight: 800; margin: 4px 0;}
</style>
"""

# 협상 대화방. 도장(결재 도장처럼 두 글자)이 발언의 행동을 나타낸다. 내 대리인은 오른쪽.
CHAT_CSS = """
<style>
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css');
@import url('https://fonts.googleapis.com/css2?family=Gowun+Batang:wght@700&display=swap');
.nego {--ink:#2B2B2B; --paper:#FFFFFF; --mine:#B8461B; --seal:#C8322B; --muted:#7A6F66; --line:#EADFD5;
       font-family: Pretendard, sans-serif; color: var(--ink);}
.nego-row {display:flex; gap:10px; align-items:flex-start; margin:10px 0; max-width:100%;}
.nego-row.me {flex-direction:row-reverse;}
.nego-face {flex:none; width:38px; height:38px; border-radius:50%; background:#FFE9DB; display:grid;
            place-items:center; font-size:1.3rem;}
.nego-col {max-width:min(78%, 34rem); position:relative;}
@media (max-width:480px) {.nego-col {max-width:86%;} .nego-face {width:32px; height:32px; font-size:1.1rem;}}
.nego-who {font-size:.78rem; color:var(--muted); margin:0 4px 3px;}
.me .nego-who {text-align:right;}
.nego-bubble {background:var(--paper); border:1px solid var(--line); border-radius:4px 16px 16px 16px;
              padding:11px 14px 10px; line-height:1.6; font-size:.95rem; padding-right:58px;}
.me .nego-bubble {background:var(--mine); border-color:var(--mine); color:#FFF; border-radius:16px 4px 16px 16px;}
.nego-place {display:inline-block; margin-top:7px; font-size:.8rem; font-weight:600; padding:2px 9px;
             border-radius:6px; background:#FFF1E8; color:#8A3A14;}
.me .nego-place {background:rgba(255,255,255,.18); color:#FFF;}
.nego-place a {color:inherit;}
.nego-args {margin-top:6px; display:flex; flex-wrap:wrap; gap:4px;}
.nego-arg {font-size:.72rem; padding:1px 7px; border-radius:999px; border:1px solid var(--line); color:var(--muted);}
.me .nego-arg {border-color:rgba(255,255,255,.35); color:rgba(255,255,255,.85);}
.nego-cond {margin-top:6px; font-size:.8rem; opacity:.8;}
.nego-moved {margin-top:7px; font-size:.78rem; padding-top:6px; border-top:1px dashed var(--line); color:var(--seal);}
.me .nego-moved {border-color:rgba(255,255,255,.35); color:#FFE3D6;}
.nego-meta {font-size:.7rem; color:var(--muted); margin:3px 4px 0;}
.me .nego-meta {text-align:right;}
.seal {position:absolute; top:22px; right:8px; width:40px; height:40px; border:2.5px double currentColor;
       border-radius:7px; display:grid; place-items:center; font-family:'Gowun Batang', serif; font-weight:700;
       font-size:.82rem; line-height:1.05; writing-mode:vertical-rl; letter-spacing:.05em; transform:rotate(-9deg);
       background:rgba(255,255,255,.85); opacity:.92;}
.me .seal {background:#FFF;}
.seal.yes {color:var(--seal);} .seal.no {color:var(--ink);} .seal.idea {color:#2F5582;} .seal.rule {color:#9A7416;}
.fresh .seal {animation: stamp .38s cubic-bezier(.3,1.6,.5,1) both;}
@keyframes stamp {from {transform:rotate(-9deg) scale(1.8); opacity:0;} to {transform:rotate(-9deg) scale(1); opacity:.92;}}
@media (prefers-reduced-motion: reduce) {.fresh .seal {animation:none;}}
.nego-judge {margin:16px auto; max-width:30rem; text-align:center; border:1px solid #E6D3A3; background:#FFFBEF;
             border-radius:12px; padding:12px 16px; font-size:.92rem; line-height:1.6;}
.nego-judge b {display:block; font-size:.78rem; color:#9A7416; margin-bottom:4px;}
.nego-typing {color:var(--muted); font-size:.82rem; margin:6px 0 0 48px;}
.nego-typing span {display:inline-block; width:5px; height:5px; margin-left:3px; border-radius:50%;
                   background:var(--muted); animation: blink 1.2s infinite;}
.nego-typing span:nth-child(2) {animation-delay:.2s;} .nego-typing span:nth-child(3) {animation-delay:.4s;}
@keyframes blink {0%,80%,100% {opacity:.2;} 40% {opacity:1;}}
@media (prefers-reduced-motion: reduce) {.nego-typing span {animation:none; opacity:.6;}}
.nego-board {border:1px solid var(--line); border-radius:14px; background:#FFFDFB; padding:10px 14px; margin-bottom:6px;}
.nego-board h4 {margin:0 0 6px; font-size:.85rem; font-weight:600; color:var(--muted);}
.nego-lane {display:grid; grid-template-columns:minmax(0,1fr) auto; gap:4px 10px; align-items:center;
            padding:6px 0; border-top:1px solid #F3EAE2;}
.nego-lane:first-of-type {border-top:none;}
.nego-lane .n {font-weight:600; font-size:.9rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;}
.nego-lane.lead .n::before {content:"선두 "; color:var(--seal); font-size:.75rem; font-weight:700;}
.nego-lane .who {font-size:1.05rem; letter-spacing:-2px; white-space:nowrap;}
.nego-lane .x {font-size:.75rem; color:var(--muted); letter-spacing:0; margin-left:6px;}
.nego-bar {grid-column:1 / -1; height:4px; border-radius:2px; background:#F3EAE2; overflow:hidden;}
.nego-bar i {display:block; height:100%; background:var(--mine); transition:width .4s;}
@media (prefers-reduced-motion: reduce) {.nego-bar i {transition:none;}}
.scene {position:relative; display:grid; grid-template-columns:minmax(0,1fr) 15rem minmax(0,1fr); gap:18px 22px;
        align-items:center; margin:34px 0 10px; padding:34px 24px 26px; border:2.5px solid var(--ink); border-radius:6px; background:#FFFDFA;
        box-shadow:5px 5px 0 rgba(43,43,43,.1);}
.scene .tbl {grid-column:2; align-self:center; justify-self:center; width:14rem; aspect-ratio:1; border-radius:50%;
             display:grid; place-content:center; text-align:center; color:#FFF; line-height:1.35; padding:1.4rem;
             box-sizing:border-box; background:radial-gradient(circle at 38% 32%, #EBC08F, #C98B55 68%, #A86E3F);
             box-shadow:0 10px 0 #8A5530;}
.scene .cap {position:absolute; top:-16px; left:18px; background:var(--ink); color:#FFF; font-weight:800;
             font-size:1.15rem; padding:4px 14px; border-radius:4px;}
.scene .cap small {font-weight:500; font-size:.85rem; opacity:.85; margin-left:6px;}
.tbl .wait {font-size:.95rem; opacity:.9;}
.seat .moved {display:inline-block; margin-top:3px; font-size:.7rem; font-weight:700; color:#FFF;
              background:var(--seal); border-radius:999px; padding:1px 7px;}
[data-testid="stExpander"] summary p {font-size:1.02rem; font-weight:700;}
.tbl .lead {font-size:1.15rem; font-weight:800; word-break:keep-all; margin-top:4px;}
.tbl .lead small {display:block; font-size:.78rem; font-weight:600; opacity:.9;}
.seat {display:flex; align-items:center; gap:12px;}
.seat.l {grid-column:1; flex-direction:row-reverse;}
.seat.r {grid-column:3;}
.seat .who {flex:none; width:4.6rem; text-align:center;}
.seat .face {font-size:3.2rem; line-height:1.05; filter:drop-shadow(0 3px 0 rgba(0,0,0,.12));}
.seat .nm {font-size:.9rem; font-weight:700;}
.seat.me .nm {color:var(--mine);}
.say {position:relative; flex:1; background:#FFF; border:2px solid var(--ink); border-radius:14px;
      padding:11px 50px 12px 14px; font-size:.95rem; line-height:1.6; word-break:keep-all;
      box-shadow:3px 3px 0 rgba(43,43,43,.12);}
.seat.me .say {border-color:var(--mine); box-shadow:3px 3px 0 rgba(184,70,27,.25);}
.say b {color:var(--mine);}
b.pl {color:#8A3A14;} b.pp {color:var(--ink);}
.me .nego-bubble b.pl, .me .nego-bubble b.pp {color:#FFF;}
.say.wait {color:var(--muted); border-style:dashed; padding-right:14px;}
.say .seal {top:-12px; right:-8px; width:36px; height:36px; font-size:.72rem;}
.say::after {content:""; position:absolute; top:calc(50% - 7px); width:14px; height:14px; background:#FFF;
             border:2px solid var(--ink); transform:rotate(45deg);}
.seat.r .say::after {left:-9px; border-top:none; border-right:none;}
.seat.l .say::after {right:-9px; border-bottom:none; border-left:none;}
.seat.me .say::after {border-color:var(--mine);}
.say.wait::after {border-style:dashed;}
</style>
"""
SEALS = {"propose": ("제안", "idea"), "counter_propose": ("절충", "idea"), "support": ("찬성", "yes"),
         "concede": ("양보", "yes"), "object": ("반대", "no"), "veto": ("거부", "no"), "decide": ("판정", "rule")}
BACKS = ("propose", "support", "counter_propose", "concede")


def inject_css() -> None:
    st.markdown(CSS + CHAT_CSS, unsafe_allow_html=True)


def map_link(r: dict, style: str = "") -> str:
    url = r.get("place_url")
    if not url or not url.startswith("http"):
        return ""
    return f' · <a href="{escape(url)}" target="_blank" style="{style}">지도</a>'


def avatar(agent: str, order: list[str]) -> str:
    return "⚖️" if agent == "mediator" else AVATARS[order.index(agent) % len(AVATARS)]


def menu_label(m: dict) -> str:
    return m["name"] + (f" {m['price']:,}원" if m.get("price") else "")


def menu_inputs(key: str, label: str) -> tuple[str, int | None]:
    """메뉴 이름·가격 입력 (가격은 선택)."""
    left, right = st.columns([3, 2])
    name = left.text_input(label, key=f"{key}_name", max_chars=40, placeholder="예: 제육볶음")
    price = right.number_input("가격 (원, 선택)", key=f"{key}_price", min_value=0, max_value=1_000_000,
                               step=500, value=None)
    return name.strip(), None if price is None else int(price)


def candidate_cards(candidates: dict[str, dict], shortlist: list[str]) -> None:
    st.caption("후보 식당 (테두리: 압축 후보)")
    cols = st.columns(3)
    for i, (rid, r) in enumerate(candidates.items()):
        chips = "".join(f'<span class="lunch-chip">{escape(t)}</span>' for t in r["tags"])
        price = f" · 약 {r['price']:,}원" if r.get("price") else ""
        menus = (f'<div class="meta">메뉴: {escape(", ".join(map(menu_label, r["menus"])))}</div>'
                 if r.get("menus") else "")
        cols[i % 3].markdown(
            f'<div class="lunch-card{" short" if rid in shortlist else ""}">'
            f'<div class="name">{escape(r["name"])}</div>'
            f'<div class="meta">{escape(r["category"])} · 도보 {r["walk_min"]}분{price}{map_link(r)}</div>'
            f'{chips}{menus}</div>', unsafe_allow_html=True)


def html(body: str) -> None:
    st.markdown(f'<div class="nego">{body}</div>', unsafe_allow_html=True)


def arg_texts(m, names: dict[str, str]) -> list[str]:
    return [f"{names.get(a.to, a.to)}님 → {a.menu}" if a.kind == "menu" else
            "양보 이력" if a.kind == "fairness" else "다 같이 무난" for a in m.arguments]


def bubble_html(m, names: dict[str, str], order: list[str], candidates: dict[str, dict], me: str | None = None,
                show_score: bool = False, fresh: bool = False, meta: str | None = None) -> str:
    """대리인 발언 하나. 내 대리인은 오른쪽, 예상 만족도는 내 것만 (show_score면 모두)."""
    r = candidates[m.target_restaurant_id]
    if m.agent == "mediator":
        return f'<div class="nego-judge"><b>⚖️ 중재자: {escape(r["name"])}</b>{bold_names(m.reason, names, candidates)}</div>'
    mine = m.agent == me
    seal, tone = SEALS[m.action]
    score = f" · 예상 만족도 {m.score:.1f}" if m.score and (mine or show_score) else ""
    args = "".join(f'<span class="nego-arg">{escape(t)}</span>' for t in arg_texts(m, names))
    who = escape(names.get(m.agent, m.agent))
    return (
        f'<div class="nego-row{" me" if mine else ""}{" fresh" if fresh else ""}">'
        f'<div class="nego-face" aria-hidden="true">{avatar(m.agent, order)}</div><div class="nego-col">'
        f'<div class="nego-who">{who}</div>'
        f'<div class="nego-bubble">{bold_names(m.reason, names, candidates)}'
        f'<div><span class="nego-place">📍 {escape(r["name"])} · 도보 {r["walk_min"]}분{score}{map_link(r)}</span></div>'
        + (f'<div class="nego-args">{args}</div>' if args else "")
        + (f'<div class="nego-cond">조건: {escape(m.concession)}</div>' if m.concession else "")
        + (f'<div class="nego-moved">설득됨 · {escape(m.persuaded_by.replace("; ", " / "))}</div>'
           if m.persuaded_by else "")
        + f'</div><div class="seal {tone}" role="img" aria-label="{seal}">{seal}</div>'
        + (f'<div class="nego-meta">{escape(meta)}</div>' if meta else "")
        + "</div></div>")


def standings(msgs: list, shortlist: list[str]) -> tuple[list[str], dict, dict]:
    """사람마다 가장 최근 입장으로 (지지 많은 순 식당, 식당별 지지자, 식당별 반대 수)."""
    latest = {m.agent: m for m in msgs if m.agent != "mediator"}
    pool = list(dict.fromkeys(shortlist + [m.target_restaurant_id for m in latest.values()]))
    backers = {r: [a for a, m in latest.items() if m.target_restaurant_id == r and m.action in BACKS] for r in pool}
    against = {r: sum(m.target_restaurant_id == r and m.action in ("object", "veto") for m in latest.values())
               for r in pool}
    return sorted(pool, key=lambda r: (-len(backers[r]), against[r])), backers, against


def leader_of(pool: list[str], backers: dict) -> str | None:
    """지지가 가장 많은 곳. 1위가 동점이면 아직 선두가 없다."""
    if not pool or not backers[pool[0]] or (len(pool) > 1 and len(backers[pool[1]]) == len(backers[pool[0]])):
        return None
    return pool[0]


def bold_names(text: str, names: dict[str, str], candidates: dict[str, dict]) -> str:
    """발언을 HTML로: 가게 이름(전체·지점 뺀 이름)과 사람 이름(님 포함)을 굵게. 긴 이름부터 한 번에 바꿔 겹치지 않게."""
    places = {n for r in candidates.values() for n in (r["name"], short_name(r["name"])) if len(n) >= 2}
    people = {n for u, n in names.items() if u != "mediator" and len(n) >= 2}
    kinds = {escape(n): "pl" for n in places} | {escape(n): "pp" for n in people - places}
    if not kinds:
        return escape(text)
    pattern = re.compile("|".join(re.escape(k) + ("(?:님)?" if v == "pp" else "")
                                  for k, v in sorted(kinds.items(), key=lambda kv: -len(kv[0]))))
    return pattern.sub(lambda m: f'<b class="{kinds.get(m.group(0), kinds.get(m.group(0)[:-1], "pp"))}">{m.group(0)}</b>',
                       escape(text))


def short_name(name: str) -> str:
    """'싸움의고수 문정법조타운점' → '싸움의고수' (지점 이름을 뺀다)."""
    words = name.split()
    return " ".join(words[:-1]) if len(words) > 1 and words[-1].endswith("점") else name


def scene_html(rnd: int, msgs: list, order: list[str], names: dict[str, str], candidates: dict[str, dict],
               shortlist: list[str], me: str | None = None, fresh: str | None = None) -> str:
    """한 라운드를 만화 한 칸으로: 가운데 원형 탁자, 양쪽에 시계 방향으로 앉은 동물과 그 옆에 붙은 발언 전문·도장.
    msgs는 이 라운드까지의 발언 전부. 아직 말하지 않은 사람은 '…'."""
    said = {m.agent: m for m in msgs if m.round == rnd and m.agent != "mediator"}
    pool, backers, _ = standings(msgs, shortlist)
    lead = leader_of(pool, backers)
    rows = math.ceil(len(order) / 2)
    center = (f'<div class="lead"><small>지금 선두</small>{escape(short_name(candidates[lead]["name"]))}</div>'
              if lead else '<div class="wait">아직 의견이<br>갈려요</div>')
    seats = []
    for i, u in enumerate(order):
        # 오른쪽 위에서 아래로, 이어서 왼쪽 아래에서 위로 (탁자를 시계 방향으로 둘러앉음)
        side, row = ("r", i + 1) if i < rows else ("l", rows - (i - rows))
        m = said.get(u)
        cls = f'say{" fresh" if u == fresh else ""}'
        if m:
            seal, tone = SEALS[m.action]
            where = short_name(candidates[m.target_restaurant_id]["name"])
            # 발언에 이름이 있으면 두 번 쓰지 않는다. 반대는 대상이 반대하는 곳이라 '○○ 말고'로 붙인다
            head = ("" if where in m.reason else
                    f"<b>{escape(where)}</b> 말고, " if m.action in ("object", "veto") else f"<b>{escape(where)}</b> ")
            say = (f'<div class="{cls}">{head}{bold_names(m.reason, names, candidates)}'
                   f'<span class="seal {tone}" role="img" aria-label="{seal}">{seal}</span></div>')
        else:
            say = f'<div class="{cls} wait">…</div>'
        seats.append(f'<div class="seat {side}{" me" if u == me else ""}" style="grid-row:{row}">'
                     f'<div class="who"><div class="face" aria-hidden="true">{avatar(u, order)}</div>'
                     f'<div class="nm">{escape(names.get(u, u))}</div>'
                     + (f'<span class="moved" title="{escape(m.persuaded_by)}">설득됨</span>' if m and m.persuaded_by else "")
                     + f'</div>{say}</div>')
    cap = f'<div class="cap">{rnd}라운드' + ("<small>각자 제안</small>" if rnd == 1 else "") + "</div>"
    return (f'<div class="scene">{cap}<div class="tbl" style="grid-row:1 / span {rows}" role="img" '
            f'aria-label="{rnd}라운드 탁자">{center}</div>{"".join(seats)}</div>')


def board_html(msgs: list, candidates: dict[str, dict], shortlist: list[str], names: dict[str, str],
               order: list[str], done: bool = False) -> str:
    """테이블 현황: 대리인마다 가장 최근 입장으로, 식당별 지지하는 사람과 반대 수."""
    pool, backers, against = standings(msgs, shortlist)
    pool, lead = pool[:4], leader_of(pool, backers)
    rnd = max((m.round for m in msgs), default=0)
    lanes = "".join(
        f'<div class="nego-lane{" lead" if r == lead else ""}">'
        f'<div class="n">{escape(candidates[r]["name"])}</div>'
        f'<div class="who" title="{escape(", ".join(names.get(a, a) for a in backers[r]))}">'
        f'{"".join(avatar(a, order) for a in backers[r]) or "·"}'
        + (f'<span class="x">반대 {against[r]}</span>' if against[r] else "")
        + f'</div><div class="nego-bar"><i style="width:{100 * len(backers[r]) / max(1, len(order)):.0f}%"></i></div></div>'
        for r in pool)
    title = "최종" if done else f"{rnd}라운드"
    return f'<div class="nego-board"><h4>테이블 현황 · {title}</h4>{lanes}</div>'


def typing_html() -> str:
    return '<div class="nego-typing">다들 생각하는 중<span></span><span></span><span></span></div>'


def predictions_table(data: dict, names: dict[str, str]) -> None:
    """사람 × 후보 식당 예상 만족도 표."""
    users = list(dict.fromkeys(u for u, _ in data["predictions"]))
    rows = [{"": names.get(u, u)} | {r["name"]: data["predictions"][(u, rid)] for rid, r in data["candidates"].items()}
            for u in users]
    st.dataframe(rows, hide_index=True, use_container_width=True)


def transcript(data: dict, names: dict[str, str], details: bool = False, me: str | None = None) -> None:
    """협상 하나를 처음부터 다시 그린다 (api_client.negotiation 결과: GET /negotiations/{id}/detail)."""
    neg = data["negotiation"]
    order = json.loads(neg["participants"])
    msgs = [Message.model_validate_json(r["raw"]) for r in data["messages"]]
    shortlist = json.loads(neg["context"]).get("shortlist", [])
    # 결과가 먼저: 대화는 라운드가 길어 결과가 맨 아래로 밀린다
    if neg["result_restaurant_id"] and msgs:
        res = {"status": neg["status"], "rounds": neg["rounds"], "concessions": data["concessions"],
               "restaurant": data["candidates"][neg["result_restaurant_id"]],
               "backups": [data["candidates"][r] for r in json.loads(neg["context"]).get("backups", [])
                           if r in data["candidates"]]}
        result_card(res, msgs[-1], names)
    elif neg["status"] == "failed":
        st.error("이 협상은 중간에 실패했어요.")
    if msgs:
        html(board_html(msgs, data["candidates"], shortlist, names, order, done=bool(neg["result_restaurant_id"])))
    with st.expander("후보 식당 보기"):
        candidate_cards(data["candidates"], shortlist)
    if details:
        with st.expander("사람별 예상 만족도 (예측 모델 점수 1~5)"):
            predictions_table(data, names)
    for rnd in sorted({m.round for m in msgs}):
        pairs = [(m, row) for m, row in zip(msgs, data["messages"]) if m.round == rnd]
        bubbles = "".join(bubble_html(m, names, order, data["candidates"], me=me, show_score=details,
                                      meta=f"토큰 {row['tokens_in']}/{row['tokens_out']} · {row['latency_ms']}ms"
                                      if details else None) for m, row in pairs)
        if pairs[0][0].agent == "mediator":
            html(bubbles)
            continue
        upto = [m for m in msgs if m.round <= rnd]
        html(scene_html(rnd, upto, order, names, data["candidates"], shortlist, me=me))
        with st.expander(f"{rnd}라운드 대화 자세히"):
            html(bubbles)
    if details:
        st.caption(f"LLM {neg['llm_models']} · 프롬프트 {neg['prompt_version']} · 예측 {neg['predictor_version']}"
                   f" · 총 토큰 {neg['total_tokens']}")


def result_card(res: dict, last_message, names: dict[str, str]) -> None:
    r = res["restaurant"]
    # 판정이면 중재자 이유, 합의면 마지막 발언 대신 요약 한 줄.
    reason = last_message.reason if res["status"] == "decided" else f"모두 {r['name']}에 동의했어요."
    conceded = ", ".join(f"{names[u]} +{p:g}" for u, p in res["concessions"].items()) or "없음"
    st.markdown(
        f'<div class="lunch-result"><div>오늘의 점심 · {STATUS[res["status"]]} · {res["rounds"]}라운드</div>'
        f'<div class="big">{escape(r["name"])}</div>'
        f'<div>{escape(r["category"])} · 도보 {r["walk_min"]}분{map_link(r, "color:white")}</div>'
        f'<div style="margin-top:10px">💬 {escape(reason)}</div>'
        f'<div style="margin-top:6px; opacity:.9">🤝 오늘의 양보: {escape(conceded)}</div></div>',
        unsafe_allow_html=True)
    for i, b in enumerate(res.get("backups", []), start=2):
        st.markdown(f"**{i}순위** {escape(b['name'])} · {escape(b['category'])} · 도보 {b['walk_min']}분"
                    f"{map_link(b)}", unsafe_allow_html=True)
