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
.scene {position:relative; width:100%; max-width:34rem; margin:4.5rem auto 2.5rem; aspect-ratio:1 / .86;
        container-type:inline-size;}
.scene .tbl {position:absolute; left:50%; top:52%; width:30%; aspect-ratio:1; transform:translate(-50%,-50%); box-sizing:border-box;
             border-radius:50%; background:radial-gradient(circle at 38% 32%, #EBC08F, #C98B55 68%, #A86E3F);
             box-shadow:0 2.2cqw 0 #8A5530; display:grid; place-content:center; text-align:center; color:#FFF;
             padding:9%; line-height:1.3;}
.tbl .r {font-size:2.6cqw; opacity:.9;}
.tbl .lead {font-size:3.6cqw; font-weight:800; word-break:keep-all; margin-top:.6cqw;}
.tbl .lead small {display:block; font-size:2.5cqw; font-weight:600; opacity:.9;}
.seat {position:absolute; width:16cqw; transform:translate(-50%,-50%); text-align:center;}
.seat .face {font-size:9cqw; line-height:1.05; filter:drop-shadow(0 .6cqw 0 rgba(0,0,0,.12));}
.seat .nm {font-size:max(11px, 2.8cqw); font-weight:700; color:var(--ink);}
.seat.me .nm {color:var(--mine);}
.seat .bulb {position:absolute; top:-1cqw; right:0; font-size:4cqw;}
.say {position:absolute; left:50%; transform:translateX(-50%); width:36cqw; background:#FFF; border:2px solid var(--ink);
      border-radius:3cqw; padding:1.6cqw 5.6cqw 1.6cqw 2.2cqw; font-size:max(11px, 3cqw); line-height:1.45; text-align:left; word-break:keep-all;
      box-shadow:.8cqw .8cqw 0 rgba(43,43,43,.12);}
.say b {color:var(--mine);}
.say.up {bottom:calc(100% + 2.4cqw);} .say.down {top:calc(100% + 2.4cqw);}
.say::after {content:""; position:absolute; left:calc(50% - 1.4cqw); width:2.8cqw; height:2.8cqw; background:#FFF;
             border:2px solid var(--ink); transform:rotate(45deg);}
.say.up::after {bottom:-1.6cqw; border-top:none; border-left:none;}
.say.down::after {top:-1.6cqw; border-bottom:none; border-right:none;}
.say.wait {color:var(--muted); text-align:center; border-style:dashed;}
.say .seal {top:-3cqw; right:-2.6cqw; width:7cqw; height:7cqw; font-size:2.4cqw; border-width:.5cqw;}
</style>
"""
SEALS = {"propose": ("제안", "idea"), "counter_propose": ("절충", "idea"), "support": ("찬성", "yes"),
         "concede": ("양보", "yes"), "object": ("반대", "no"), "veto": ("거부", "no"), "decide": ("판정", "rule")}
BACKS = ("propose", "support", "counter_propose", "concede")
SENTENCE = re.compile(r"(?<=[.!?])\s+")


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
        return f'<div class="nego-judge"><b>⚖️ 중재자: {escape(r["name"])}</b>{escape(m.reason)}</div>'
    mine = m.agent == me
    seal, tone = SEALS[m.action]
    score = f" · 예상 만족도 {m.score:.1f}" if m.score and (mine or show_score) else ""
    args = "".join(f'<span class="nego-arg">{escape(t)}</span>' for t in arg_texts(m, names))
    who = escape(names.get(m.agent, m.agent))
    return (
        f'<div class="nego-row{" me" if mine else ""}{" fresh" if fresh else ""}">'
        f'<div class="nego-face" aria-hidden="true">{avatar(m.agent, order)}</div><div class="nego-col">'
        f'<div class="nego-who">{who}</div>'
        f'<div class="nego-bubble">{escape(m.reason)}'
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


def short_name(name: str) -> str:
    """'싸움의고수 문정법조타운점' → '싸움의고수' (지점 이름을 뺀다)."""
    words = name.split()
    return " ".join(words[:-1]) if len(words) > 1 and words[-1].endswith("점") else name


def gist(text: str, n: int = 34) -> str:
    first = SENTENCE.split(text.strip())[0]
    return first if len(first) <= n else first[:n - 1] + "…"


def scene_html(rnd: int, msgs: list, order: list[str], names: dict[str, str], candidates: dict[str, dict],
               shortlist: list[str], me: str | None = None, fresh: str | None = None) -> str:
    """한 라운드를 원형 탁자 그림으로: 둘러앉은 동물마다 이번 라운드 한마디(말풍선)와 도장, 가운데는 지금 선두.
    msgs는 이 라운드까지의 발언 전부. 아직 말하지 않은 사람은 '…'."""
    said = {m.agent: m for m in msgs if m.round == rnd and m.agent != "mediator"}
    pool, backers, _ = standings(msgs, shortlist)
    lead = pool[0] if pool and backers[pool[0]] else None
    center = (f'<div class="r">{rnd}라운드</div>'
              + (f'<div class="lead"><small>지금 선두</small>{escape(short_name(candidates[lead]["name"]))}</div>'
                 if lead else ""))
    seats = []
    for i, u in enumerate(order):
        a = math.radians(-90 + 360 * i / len(order))
        x, y = 50 + 31 * math.cos(a), 52 + 27 * math.sin(a)
        m = said.get(u)
        if m:
            seal, tone = SEALS[m.action]
            where = short_name(candidates[m.target_restaurant_id]["name"])
            head = "" if where in m.reason else f"<b>{escape(where)}</b> "  # 발언에 이름이 있으면 두 번 쓰지 않는다
            bubble = (f'<div class="say {"up" if math.sin(a) < 0.3 else "down"}{" fresh" if u == fresh else ""}">'
                      f'{head}{escape(gist(m.reason))}'
                      f'<span class="seal {tone}" role="img" aria-label="{seal}">{seal}</span></div>')
        else:
            bubble = f'<div class="say {"up" if math.sin(a) < 0.3 else "down"} wait">…</div>'
        seats.append(
            f'<div class="seat{" me" if u == me else ""}" style="left:{x:.1f}%;top:{y:.1f}%">'
            + (f'<span class="bulb" title="설득됨">💡</span>' if m and m.persuaded_by else "")
            + f'<div class="face" aria-hidden="true">{avatar(u, order)}</div>'
            f'<div class="nm">{escape(names.get(u, u))}</div>{bubble}</div>')
    return f'<div class="scene" role="img" aria-label="{rnd}라운드 탁자"><div class="tbl">{center}</div>{"".join(seats)}</div>'


def board_html(msgs: list, candidates: dict[str, dict], shortlist: list[str], names: dict[str, str],
               order: list[str], done: bool = False) -> str:
    """테이블 현황: 대리인마다 가장 최근 입장으로, 식당별 지지하는 사람과 반대 수."""
    pool, backers, against = standings(msgs, shortlist)
    pool = pool[:4]
    rnd = max((m.round for m in msgs), default=0)
    lanes = "".join(
        f'<div class="nego-lane{" lead" if i == 0 and backers[r] else ""}">'
        f'<div class="n">{escape(candidates[r]["name"])}</div>'
        f'<div class="who" title="{escape(", ".join(names.get(a, a) for a in backers[r]))}">'
        f'{"".join(avatar(a, order) for a in backers[r]) or "·"}'
        + (f'<span class="x">반대 {against[r]}</span>' if against[r] else "")
        + f'</div><div class="nego-bar"><i style="width:{100 * len(backers[r]) / max(1, len(order)):.0f}%"></i></div></div>'
        for i, r in enumerate(pool))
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
    """DB에 남은 협상 하나를 처음부터 다시 그린다 (lunch.storage.db.load_negotiation 결과)."""
    neg = data["negotiation"]
    order = json.loads(neg["participants"])
    msgs = [Message.model_validate_json(r["raw"]) for r in data["messages"]]
    shortlist = json.loads(neg["context"]).get("shortlist", [])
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
    if neg["result_restaurant_id"] and msgs:
        res = {"status": neg["status"], "rounds": neg["rounds"], "concessions": data["concessions"],
               "restaurant": data["candidates"][neg["result_restaurant_id"]],
               "backups": [data["candidates"][r] for r in json.loads(neg["context"]).get("backups", [])
                           if r in data["candidates"]]}
        result_card(res, msgs[-1], names)
    elif neg["status"] == "failed":
        st.error("이 협상은 중간에 실패했어요.")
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
