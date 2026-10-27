"""점심 협상 화면. 실행: uv run --env-file .env streamlit run src/lunch/ui/app.py"""
import json
import secrets

import streamlit as st

from lunch.daily import RUN_AT, run_today, today
from lunch.negotiation.agents import STYLES
from lunch.preferences import NOTE_LABEL, QUESTIONS
from lunch.storage.db import (connect, daily_inputs, init_db, list_negotiations, load_negotiation, load_profile,
                              negotiation_on, pending_feedback, save_daily_input, save_feedback, save_profile, seed)
from lunch.ui import components as ui

st.set_page_config(page_title="점심 협상", page_icon="🍱")
ui.inject_css()

# 화면을 다시 그릴 때마다 새로 연다 (sqlite 연결은 스레드 간 공유 불가).
conn = connect()
init_db(conn)
seed(conn)
names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users ORDER BY name")}
user_ids = list(names)
names["mediator"] = "중재자"
day = today()

# 로그인 대신 이름을 고른다. ?user=<id> 로 즐겨찾기 가능.
NEW = "__new__"
with st.sidebar:
    st.markdown("### 나는")
    current = st.query_params.get("user")
    options = user_ids + [NEW]
    me = st.selectbox("이름", options, index=options.index(current) if current in options else None,
                      format_func=lambda u: "➕ 새 프로필 만들기" if u == NEW else names[u],
                      placeholder="이름을 골라 주세요", label_visibility="collapsed")
    if me and me != NEW:
        st.query_params["user"] = me
    st.caption(f"매일 {RUN_AT}에 오늘 취향을 입력한 사람끼리 자동으로 협상해요.")

st.title("🍱 오늘 점심 뭐 먹지?")
tab_today, tab_result, tab_history, tab_fb, tab_profile = st.tabs(
    ["오늘의 취향", "오늘 결과", "협상 기록", "만족도", "내 프로필"])
logged_in = bool(me) and me != NEW


def ask_login() -> None:
    st.info("왼쪽에서 이름을 고르거나 새 프로필을 만들어 주세요.")


with tab_today:
    inputs = daily_inputs(conn, day)
    done = ", ".join(names.get(u, u) for u in inputs) or "아직 없음"
    st.caption(f"{day} · {RUN_AT} 자동 협상 · 입력 완료: {done}")
    if negotiation_on(conn, day):
        st.warning("오늘 협상은 이미 끝났어요. 지금 입력하면 내일 협상에는 반영되지 않아요.")
    if not logged_in:
        ask_login()
    else:
        prev = inputs.get(me, {})
        with st.form("today"):
            st.markdown(f"**{names[me]}** 님, 오늘은 뭐가 당기세요? 원하는 것만 골라 주세요.")
            answers = {}
            for q in QUESTIONS:
                answers[q["id"]] = st.pills(q["label"], q["options"], key=f"q_{q['id']}",
                                            selection_mode="multi" if q["multi"] else "single",
                                            default=prev.get(q["id"]) or ([] if q["multi"] else None))
            answers["note"] = st.text_input(NOTE_LABEL, value=prev.get("note", ""))
            if st.form_submit_button("저장", type="primary", use_container_width=True):
                save_daily_input(conn, day, me, {k: v for k, v in answers.items() if v})
                st.success("저장했어요. 점심 전까지 언제든 고칠 수 있어요.")

with tab_result:
    neg = negotiation_on(conn, day)
    if st.session_state.pop("celebrate", False):
        st.balloons()
    if neg:
        ui.transcript(load_negotiation(conn, neg["id"]), names)
    else:
        n = len(daily_inputs(conn, day))
        st.info(f"아직 오늘 협상 전이에요. {RUN_AT}에 자동으로 돌아요. (지금 {n}명 입력)")
        if st.button("지금 협상 돌리기", disabled=n < 2, help="2명 이상 입력해야 돌릴 수 있어요" if n < 2 else None):
            live = st.container()

            def on_message(m, s):
                with live:
                    if len(s.history) == 1:
                        ui.candidate_cards(s.candidates, s.shortlist)
                    ui.message_bubble(m, names, list(s.users), s.candidates)

            try:
                with st.spinner("에이전트들이 협상 중..."):
                    res, info = run_today(conn, day, on_message=on_message)
            except Exception as e:
                st.error(f"협상 실패: {e}")
            else:
                st.session_state["celebrate"] = res is not None
                st.rerun()

with tab_history:
    negs = list_negotiations(conn)
    if not negs:
        st.info("아직 협상 기록이 없어요.")
    else:
        pick = st.selectbox(
            "협상", [n["id"] for n in negs],
            format_func=lambda i: next(
                f"#{n['id']} · {json.loads(n['context']).get('date', n['created_at'][:10])} · "
                f"{n['restaurant'] or '-'} · {ui.STATUS.get(n['status'], n['status'])}" for n in negs if n["id"] == i))
        data = load_negotiation(conn, pick)
        when = json.loads(data["negotiation"]["context"]).get("date")
        if when:
            with st.expander("그날 각자 입력한 취향"):
                for u, a in daily_inputs(conn, when).items():
                    st.markdown(f"**{names.get(u, u)}**: " + (", ".join(
                        f"{', '.join(v) if isinstance(v, list) else v}" for v in a.values()) or "(입력 없음)"))
        ui.transcript(data, names, details=True)

with tab_fb:
    if not logged_in:
        ask_login()
    else:
        mine = [p for p in pending_feedback(conn) if me in p["users"]]
        if not mine:
            st.info("입력할 만족도가 없어요.")
        for p in mine:
            with st.form(f"fb_form_{p['id']}"):
                st.markdown(f"**{p['restaurant']}** · {p['created_at'][:10]} (협상 #{p['id']}) 어땠어요?")
                score = st.feedback("stars", key=f"fb_{p['id']}")
                if st.form_submit_button("저장"):
                    if score is None:
                        st.warning("별점을 골라 주세요.")
                    else:
                        save_feedback(conn, p["id"], me, score + 1)  # st.feedback stars는 0~4
                        st.rerun()

with tab_profile:
    if not me:
        ask_login()
    else:
        p = load_profile(conn, me) if me != NEW else None
        tags = sorted({t for r in conn.execute("SELECT tags FROM restaurants") for t in json.loads(r["tags"])})
        cats = [r[0] for r in conn.execute("SELECT DISTINCT category FROM restaurants ORDER BY category")]
        with st.form("profile"):
            name = st.text_input("이름", value=p["name"] if p else "")
            styles = list(STYLES)
            style = st.radio("내 에이전트 성격", styles, index=styles.index(p["negotiation_style"]) if p else 1,
                             format_func=STYLES.get)
            never = st.multiselect("절대 못 먹는 것 (알레르기 등)", sorted(set(tags) | set(cats)), placeholder="없음",
                                   default=(p["hard_constraints"].get("allergies", []) +
                                            p["hard_constraints"].get("never", [])) if p else [])
            like_cats = st.multiselect("평소 좋아하는 음식", cats, placeholder="골라 주세요",
                                       default=p["preferences"].get("categories", []) if p else [])
            like_tastes = st.multiselect("평소 좋아하는 맛·스타일", tags, placeholder="골라 주세요",
                                         default=p["preferences"].get("tastes", []) if p else [])
            c1, c2 = st.columns(2)
            budget = c1.number_input("기본 예산 (원)", 5000, 30000, p["budget"] if p else 12000, step=500)
            walk = c2.slider("기본 도보 (분)", 3, 20, p["max_walk_min"] if p else 10)
            memo = st.text_area("에이전트만 아는 메모 (판단에만 쓰고 발언에는 직접 안 나와요)",
                                value=" / ".join(map(str, p["private"].values())) if p else "")
            if st.form_submit_button("저장", type="primary", use_container_width=True):
                if not name.strip():
                    st.warning("이름을 입력해 주세요.")
                else:
                    uid = me if p else f"u_{secrets.token_hex(4)}"
                    private = {"memo": memo.strip()} if memo.strip() else {}
                    save_profile(conn, uid, name.strip(), style, {"allergies": never, "never": []},
                                 {"categories": like_cats, "tastes": like_tastes}, private, int(budget), walk)
                    st.query_params["user"] = uid
                    st.rerun()
