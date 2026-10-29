"""화면 조각. 데이터는 받기만 하고 DB·LLM은 건드리지 않는다."""
import json
from html import escape

import streamlit as st

from lunch.negotiation.protocol import Message

ACTIONS = {"propose": "제안", "support": "찬성", "object": "반대", "counter_propose": "절충안",
           "concede": "양보", "veto": "거부권", "decide": "판정"}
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


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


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


def message_bubble(m, names: dict[str, str], order: list[str], candidates: dict[str, dict],
                   meta: str | None = None) -> None:
    with st.chat_message("assistant", avatar=avatar(m.agent, order)):
        score = f" · 예상 만족도 {m.score:.1f}/5" if m.score else ""
        st.markdown(f"**{names.get(m.agent, m.agent)}** · R{m.round} · {ACTIONS[m.action]} → "
                    f"**{candidates[m.target_restaurant_id]['name']}**{score}")
        st.text(m.reason)
        if m.concession:
            st.caption(f"양보 조건: {m.concession}")
        if m.arguments:
            from lunch.negotiation.persuasion import label
            st.caption(f"근거: {label(m, names)}")
        if m.persuaded_by:
            st.caption(f"✅ 설득됨 ← {m.persuaded_by}")
        if meta:
            st.caption(meta)


def predictions_table(data: dict, names: dict[str, str]) -> None:
    """사람 × 후보 식당 예상 만족도 표."""
    users = list(dict.fromkeys(u for u, _ in data["predictions"]))
    rows = [{"": names.get(u, u)} | {r["name"]: data["predictions"][(u, rid)] for rid, r in data["candidates"].items()}
            for u in users]
    st.dataframe(rows, hide_index=True, use_container_width=True)


def transcript(data: dict, names: dict[str, str], details: bool = False) -> None:
    """DB에 남은 협상 하나를 처음부터 다시 그린다 (lunch.storage.db.load_negotiation 결과)."""
    neg = data["negotiation"]
    order = json.loads(neg["participants"])
    msgs = [Message.model_validate_json(r["raw"]) for r in data["messages"]]
    shortlist = json.loads(neg["context"]).get("shortlist", [])
    candidate_cards(data["candidates"], shortlist)
    if details:
        with st.expander("사람별 예상 만족도 (예측 모델 점수 1~5)"):
            predictions_table(data, names)
    for m, row in zip(msgs, data["messages"]):
        meta = (f"토큰 {row['tokens_in']}/{row['tokens_out']} · {row['latency_ms']}ms" if details else None)
        message_bubble(m, names, order, data["candidates"], meta)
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
