"""화면 조각. 데이터는 받기만 하고 DB·LLM은 건드리지 않는다."""
import json
import math
import re
from datetime import date, datetime, timedelta, timezone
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
/* 글꼴은 전부 Pretendard (아이콘 글꼴은 건드리지 않게 글자 요소만) */
.stApp p, .stApp label, .stApp button, .stApp input, .stApp textarea, .stApp li, .stApp h1, .stApp h2,
.stApp h3, .stApp h4, .stApp [data-baseweb="tab"], .stApp [data-baseweb="select"] {font-family: Pretendard, sans-serif;}
.stApp h3 {font-size: 1.25rem; font-weight: 800; letter-spacing: -.01em;}
/* 결과는 식권 한 장 */
.ticket {position: relative; background: #FFF; border: 2px solid #2B2B2B; border-radius: 14px; overflow: hidden;
         box-shadow: 5px 5px 0 rgba(43,43,43,.1); margin: 4px 0 16px; font-family: Pretendard, sans-serif;}
.ticket .top {padding: 16px 84px 16px 20px; background: #FFF4EC;}
.ticket .day {font-size: .85rem; color: #7A6F66;}
.ticket .name {font-size: 2rem; font-weight: 800; letter-spacing: -.02em; line-height: 1.25; margin: 2px 0 4px;
               word-break: keep-all;}
.ticket .meta {color: #4A423C;}
.ticket .go {display: inline-block; margin-left: 6px; padding: 2px 12px; border-radius: 999px; background: #FF7A45;
             color: #FFF !important; text-decoration: none; font-size: .82rem; font-weight: 700;}
.ticket .why {margin: 10px 0 0; font-size: .9rem; color: #4A423C; line-height: 1.6;}
.ticket .seal {top: 18px; right: 20px; width: 54px; height: 54px; font-size: 1.05rem; background: #FFF;}
.ticket .seal.yes {color: #C8322B;} .ticket .seal.rule {color: #9A7416;}  /* 식권은 대화방(.nego) 밖이라 색 변수가 없다 */
.ticket .cut {position: relative; border-top: 2px dashed #D9C8BA;}
.ticket .cut::before, .ticket .cut::after {content: ""; position: absolute; top: -12px; width: 22px; height: 22px;
             border-radius: 50%; background: #FFF9F4; border: 2px solid #2B2B2B;}
.ticket .cut::before {left: -13px;} .ticket .cut::after {right: -13px;}
.ticket .rest {padding: 12px 20px 14px; font-size: .92rem;}
.ticket .lbl {font-size: .8rem; color: #7A6F66;}
.ticket ol {margin: 4px 0 0; padding-left: 1.2rem;} .ticket li {margin: 2px 0;}
.ticket .give {margin-top: 8px; font-size: .8rem; color: #7A6F66;}
/* 버튼: 주요 행동만 채운 색, 빠른 선택은 칩 */
[class*="st-key-qa_"] button {border-radius: 999px; border-color: #EADFD5; background: #FFF;}
[class*="st-key-qa_"] button:hover {border-color: #FF7A45; color: #B8461B;}
/* 별점 요청: 위쪽 얇은 띠 */
.st-key-rate_bar {background: #FFF1E6; border-radius: 12px; padding: 8px 14px 4px; margin-bottom: 6px;}
.st-key-rate_bar p {margin: 0;}
/* 앱 바: 사이드바 대신 위에 로고·날짜·나 */
[data-testid="stSidebarCollapsedControl"], header[data-testid="stHeader"] {display: none;}
.block-container {padding-top: 1.6rem; max-width: 60rem;}
.appbar {display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap;}
.appbar .logo {font-size: 1.35rem; font-weight: 800; letter-spacing: -.02em;}
.appbar .date {color: #7A6F66; font-size: .95rem;}
/* 홈: 오늘 참여자가 둘러앉은 탁자, 가운데는 협상까지 남은 시간 */
.home {display: flex; justify-content: center; margin: 4px 0 10px;}
.ring {position: relative; width: min(100%, 23rem); aspect-ratio: 1;}
.htbl {position: absolute; inset: 27%; border-radius: 50%; display: grid; place-content: center; text-align: center;
       color: #FFF; background: radial-gradient(circle at 38% 32%, #EBC08F, #C98B55 68%, #A86E3F);
       box-shadow: 0 9px 0 #8A5530;}
.htbl b {font-size: 2rem; font-weight: 800; letter-spacing: -.02em; line-height: 1.1;}
.htbl span {font-size: .85rem; opacity: .92;}
.hseat {position: absolute; transform: translate(-50%, -50%); width: 4.8rem; text-align: center;}
.hseat .face {font-size: 2.4rem; line-height: 1.05; filter: drop-shadow(0 3px 0 rgba(0,0,0,.12));}
.hseat .nm {font-size: .85rem; font-weight: 700;}
.hseat.me .nm {color: #B8461B;}
.hseat .st {display: inline-block; font-size: .68rem; padding: 0 7px; border-radius: 999px;
            background: #FFE3D2; color: #8A3A14;}
.hseat.out {opacity: .38;}
[class*="st-key-pick_"] button {min-height: 4.6rem; font-size: 1.15rem; border-radius: 14px;}
[class*="st-key-pick_"] button p {font-size: 1.15rem;}
.empty {text-align: center; padding: 36px 16px; color: #7A6F66; line-height: 1.7;}
.empty .ic {font-size: 2.6rem;}
.empty b {display: block; color: #2B2B2B; font-size: 1.05rem;}
.hist {display: grid; grid-template-columns: repeat(auto-fill, minmax(13rem, 1fr)); gap: 10px; margin-bottom: 14px;}
.hist div {background: #FFF; border: 1px solid #EADFD5; border-radius: 12px; padding: 10px 12px;}
.hist small {color: #7A6F66;} .hist b {display: block; margin: 2px 0; font-size: 1rem;}
.hist .failed b {color: #7A6F66; font-weight: 600;}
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
.scene {position:relative; display:grid; grid-template-columns:minmax(0,1fr) 8.5rem minmax(0,1fr); gap:16px 18px;
        align-items:center; margin:34px 0 10px; padding:34px 24px 26px; border:2.5px solid var(--ink); border-radius:6px; background:#FFFDFA;
        box-shadow:5px 5px 0 rgba(43,43,43,.1);}
.scene .tbl {grid-column:2; align-self:center; justify-self:center; width:8.5rem; aspect-ratio:1; border-radius:50%;
             display:grid; place-content:center; text-align:center; color:#FFF; line-height:1.3; padding:.9rem;
             box-sizing:border-box; background:radial-gradient(circle at 38% 32%, #EBC08F, #C98B55 68%, #A86E3F);
             box-shadow:0 10px 0 #8A5530;}
.scene .cap {position:absolute; top:-16px; left:18px; background:var(--ink); color:#FFF; font-weight:800;
             font-size:1.15rem; padding:4px 14px; border-radius:4px;}
.scene .cap small {font-weight:500; font-size:.85rem; opacity:.85; margin-left:6px;}
.tbl .wait {font-size:.95rem; opacity:.9;}
.seat .moved {display:inline-block; margin-top:3px; font-size:.7rem; font-weight:700; color:#FFF;
              background:var(--seal); border-radius:999px; padding:1px 7px;}
[data-testid="stExpander"] summary p {font-size:1.02rem; font-weight:700;}
.tbl .lead {font-size:.98rem; font-weight:800; word-break:keep-all; margin-top:4px;}
.tbl .wait {font-size:.85rem;}
.tbl .lead small {display:block; font-size:.78rem; font-weight:600; opacity:.9;}
.seat {display:flex; align-items:center; gap:12px;}
.seat.l {grid-column:1; flex-direction:row-reverse;}
.seat.r {grid-column:3;}
.seat .who {flex:none; width:3.6rem; text-align:center;}
.seat .face {font-size:2.5rem; line-height:1.05; filter:drop-shadow(0 3px 0 rgba(0,0,0,.12));}
.seat .nm {font-size:.9rem; font-weight:700;}
.seat.me .nm {color:var(--mine);}
.say {position:relative; flex:1; background:#FFF; border:2px solid var(--ink); border-radius:14px;
      padding:11px 34px 12px 14px; font-size:.95rem; line-height:1.6; word-break:keep-all;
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
/* 좁은 화면: 탁자를 위에, 자리는 한 줄씩 (말풍선이 화면 폭을 다 쓰게) */
@media (max-width:700px) {
  .scene {grid-template-columns:minmax(0,1fr); padding:30px 12px 18px;}
  .scene .tbl {grid-column:1; grid-row:auto !important; width:6.5rem;}
  .seat.l, .seat.r {grid-column:1; grid-row:auto !important; flex-direction:row;}
  .seat.l .say::after {left:-9px; right:auto; border:2px solid var(--ink); border-top:none; border-right:none;}
}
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


KST = timezone(timedelta(hours=9))  # 팀 시간 (컨테이너 시계는 UTC)


def day_label(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.month}월 {d.day}일 {'월화수목금토일'[d.weekday()]}요일"


def until_run(run_at: str, now: datetime | None = None) -> str:
    """협상 시각까지 남은 시간. 지났으면 '곧 시작해요'."""
    now = now or datetime.now(KST)
    h, m = map(int, run_at.split(":"))
    left = int((now.replace(hour=h, minute=m, second=0, microsecond=0) - now).total_seconds() // 60)
    if left <= 0:
        return "곧 시작해요"
    return f"{left // 60}시간 {left % 60}분 남음" if left >= 60 else f"{left}분 남음"


def after_lunch(created_at: str, now: datetime | None = None, lunch_end: int = 13) -> bool:
    """별점을 물어도 되나: 협상한 날 13시(팀 시간)가 지났으면. created_at은 UTC 'YYYY-MM-DD HH:MM:SS'."""
    now = now or datetime.now(KST)
    made = datetime.fromisoformat(created_at).replace(tzinfo=timezone.utc).astimezone(KST)
    return now.date() > made.date() or now.hour >= lunch_end


def home_html(people: list[str], names: dict[str, str], inputs: dict[str, dict], me: str | None,
              run_at: str, left: str) -> str:
    """오늘 탁자: 참여자가 둘러앉고(입력했으면 '입력함', 빠지면 흐리게) 가운데 협상까지 남은 시간.
    동물은 협상 화면과 같게 참여자 순서로 고른다."""
    skipped = [u for u, a in inputs.items() if a.get("skip") and u not in people]
    seats, everyone = [], people + skipped
    for i, u in enumerate(everyone):
        a = 2 * math.pi * i / max(1, len(everyone)) - math.pi / 2  # 12시 방향부터 시계 방향
        state = "out" if u in skipped else "in" if u in inputs else "base"
        mark = {"out": "오늘 빠짐", "in": "입력함", "base": ""}[state]
        seats.append(f'<div class="hseat {state}{" me" if u == me else ""}" '
                     f'style="left:{50 + 41 * math.cos(a):.1f}%;top:{50 + 41 * math.sin(a):.1f}%">'
                     f'<div class="face" aria-hidden="true">{AVATARS[i % len(AVATARS)]}</div>'
                     f'<div class="nm">{escape(names.get(u, u))}</div>'
                     + (f'<div class="st">{mark}</div>' if mark else "") + "</div>")
    return (f'<div class="home"><div class="ring" role="img" aria-label="오늘 참여 {len(people)}명">'
            f'<div class="htbl"><b>{escape(run_at)}</b><span>{escape(left)}</span></div>{"".join(seats)}</div></div>')


def empty_html(icon: str, title: str, body: str) -> str:
    return f'<div class="empty"><div class="ic" aria-hidden="true">{icon}</div><b>{escape(title)}</b>{escape(body)}</div>'


def history_html(negs: list[dict]) -> str:
    """최근 협상 카드: 날짜, 식당, 어떻게 정해졌는지."""
    cards = []
    for n in negs:
        day = json.loads(n["context"]).get("date", n["created_at"][:10])
        how = STATUS.get(n["status"], "중간에 멈춤" if n["status"] == "failed" else "진행 중")
        cards.append(f'<div class="{escape(n["status"])}"><small>{escape(day_label(day))}</small>'
                     f'<b>{escape(n["restaurant"] or "결과 없음")}</b><small>{how} · {n["rounds"] or 0}라운드</small></div>')
    return f'<div class="hist">{"".join(cards)}</div>'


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
    st.dataframe(rows, hide_index=True, width="stretch")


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
        result_card(res, msgs[-1], names, json.loads(neg["context"]).get("date") or neg["created_at"][:10])
    elif neg["status"] == "failed":
        st.error("이 협상은 중간에 실패했어요.")
    if msgs and not neg["result_restaurant_id"]:  # 끝난 협상은 식권이 결과를 말해 준다
        html(board_html(msgs, data["candidates"], shortlist, names, order))
    with st.expander("후보 식당 보기"):
        candidate_cards(data["candidates"], shortlist)
    if details:
        with st.expander("사람별 예상 만족도 (예측 모델 점수 1~5)"):
            predictions_table(data, names)
    last = max((m.round for m in msgs if m.agent != "mediator"), default=0)
    for rnd in sorted({m.round for m in msgs}):
        pairs = [(m, row) for m, row in zip(msgs, data["messages"]) if m.round == rnd]
        bubbles = "".join(bubble_html(m, names, order, data["candidates"], me=me, show_score=details,
                                      meta=f"토큰 {row['tokens_in']}/{row['tokens_out']} · {row['latency_ms']}ms"
                                      if details else None) for m, row in pairs)
        if pairs[0][0].agent == "mediator":
            html(bubbles)
            continue
        scene = scene_html(rnd, [m for m in msgs if m.round <= rnd], order, names, data["candidates"], shortlist, me=me)
        if rnd < last:  # 지난 라운드는 접어 둔다: 펼친 마지막 라운드가 지금 상황이다
            with st.expander(f"{rnd}라운드 다시 보기"):
                html(scene + bubbles)
            continue
        html(scene)
        with st.expander(f"{rnd}라운드 대화 자세히"):
            html(bubbles)
    if details:
        st.caption(f"LLM {neg['llm_models']} · 프롬프트 {neg['prompt_version']} · 예측 {neg['predictor_version']}"
                   f" · 총 토큰 {neg['total_tokens']}")


def result_card(res: dict, last_message, names: dict[str, str], day: str) -> None:
    """그날 점심을 식권 한 장으로: 날짜·식당·정해진 방식(도장), 절취선 아래에 다른 후보."""
    r = res["restaurant"]
    seal, tone = ("합의", "yes") if res["status"] == "agreed" else ("판정", "rule")
    # 판정이면 중재자가 쓴 이유를 보여 준다. 합의는 도장이 말해 준다
    why = f'<p class="why">⚖️ {escape(last_message.reason)}</p>' if res["status"] == "decided" else ""
    conceded = ", ".join(f"{names[u]} +{p:g}" for u, p in res["concessions"].items())
    others = "".join(f'<li><b>{escape(b["name"])}</b> {escape(b["category"])} · 도보 {b["walk_min"]}분{map_link(b)}</li>'
                     for b in res.get("backups", []))
    go = (f'<a class="go" href="{escape(r["place_url"])}" target="_blank">지도 열기</a>'
          if str(r.get("place_url", "")).startswith("http") else "")
    st.markdown(
        f'<div class="ticket"><div class="top">'
        f'<div class="day">{escape(day_label(day))} 점심 · {res["rounds"]}라운드</div>'
        f'<div class="name">{escape(r["name"])}</div>'
        f'<div class="meta">{escape(r["category"])} · 도보 {r["walk_min"]}분 {go}</div>{why}'
        f'<span class="seal {tone}" role="img" aria-label="{seal}">{seal}</span></div>'
        + (f'<div class="cut"></div><div class="rest"><div class="lbl">여기가 안 되면</div><ol>{others}</ol>'
           if others else '<div class="rest">')
        + (f'<div class="give">양보 {escape(conceded)}</div>' if conceded else "") + "</div></div>",
        unsafe_allow_html=True)
