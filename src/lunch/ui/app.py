"""점심 협상 화면. 실행: uv run --env-file .env streamlit run src/lunch/ui/app.py"""
import streamlit as st

from lunch.negotiation.engine import run_negotiation
from lunch.storage.db import connect, init_db, pending_feedback, save_feedback, seed
from lunch.ui import components as ui

st.set_page_config(page_title="점심 협상", page_icon="🍱")
ui.inject_css()

# 화면을 다시 그릴 때마다 새로 연다 (sqlite 연결은 스레드 간 공유 불가).
conn = connect()
init_db(conn)
if conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 0:
    seed(conn)
names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users ORDER BY name")}
names["mediator"] = "중재자"
user_ids = [u for u in names if u != "mediator"]

st.title("🍱 오늘 점심 뭐 먹지?")
tab_neg, tab_fb = st.tabs(["협상", "만족도"])


def show_transcript(t: dict) -> None:
    ui.candidate_cards(t["candidates"], t["shortlist"])
    for m in t["messages"]:
        ui.message_bubble(m, names, t["order"], t["candidates"])


with tab_neg:
    with st.form("start"):
        picked = st.multiselect("참여자", user_ids, default=user_ids, format_func=names.get)
        notes = {u: st.text_input(f"{names[u]}의 오늘의 한마디", key=f"note_{u}", placeholder="선택")
                 for u in user_ids}
        weather = st.selectbox("날씨", ["", "맑음", "흐림", "비", "눈"], format_func=lambda w: w or "모름")
        start = st.form_submit_button("협상 시작", type="primary", use_container_width=True)

    if start:
        if len(picked) < 2:
            st.warning("참여자를 두 명 이상 골라 주세요.")
        else:
            t = {"messages": [], "order": picked}
            cards, theater = st.container(), st.container()

            def on_message(m, s):
                if not t["messages"]:
                    t["candidates"], t["shortlist"] = s.candidates, list(s.shortlist)
                    with cards:
                        ui.candidate_cards(s.candidates, s.shortlist)
                t["messages"].append(m)
                with theater:
                    ui.message_bubble(m, names, picked, s.candidates)

            try:
                with st.spinner("에이전트들이 협상 중..."):
                    t["result"] = run_negotiation(conn, picked, {u: notes[u] for u in picked if notes[u]},
                                                  {"weather": weather} if weather else {}, on_message=on_message)
                st.session_state["last"] = t
            except Exception as e:
                st.session_state.pop("last", None)
                st.error(f"협상 실패: {e}")
            else:
                ui.result_card(t["result"], t["messages"][-1], names)
                st.balloons()
    elif "last" in st.session_state:
        t = st.session_state["last"]
        show_transcript(t)
        ui.result_card(t["result"], t["messages"][-1], names)

with tab_fb:
    pending = pending_feedback(conn)
    if not pending:
        st.info("입력할 만족도가 없어요.")
    for p in pending:
        with st.form(f"fb_{p['id']}"):
            st.markdown(f"**{p['restaurant']}** · {p['created_at'][:16]} (협상 #{p['id']})")
            scores = {u: st.radio(names[u], [1, 2, 3, 4, 5], index=None, horizontal=True,
                                  format_func=lambda n: "⭐" * n, key=f"fb_{p['id']}_{u}")
                      for u in p["users"]}
            if st.form_submit_button("저장"):
                saved = [u for u, v in scores.items() if v is not None]
                for u in saved:
                    save_feedback(conn, p["id"], u, scores[u])
                if saved:
                    st.success(f"저장했어요: {', '.join(names[u] for u in saved)}")
                    st.rerun()
                else:
                    st.warning("별점을 하나 이상 골라 주세요.")
