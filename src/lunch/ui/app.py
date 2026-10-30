"""점심 협상 화면. 실행: uv run --env-file .env streamlit run src/lunch/ui/app.py"""
import json
import os
import secrets
from collections import Counter

import streamlit as st

from lunch.daily import RUN_AT, participants, run_today, today
from lunch.negotiation.engine import run_negotiation
from lunch.note import merge, parse_note
from lunch.preferences import CHARACTER_STYLE, CHARACTERS, DEFAULT_CHARACTER, NOTE_LABEL, POLARIZING, QUESTIONS, describe
from lunch.storage.db import (add_menu_item, connect, daily_inputs, init_db, list_negotiations, load_negotiation,
                              load_profile, menus_by_restaurant, negotiation_on, past_inputs, pending_feedback,
                              save_daily_input, save_feedback, save_profile, seed)
from lunch.ui import components as ui

st.set_page_config(page_title="점심 협상", page_icon="🍱", layout="wide")
ui.inject_css()

# 화면을 다시 그릴 때마다 새로 연다 (연결 하나를 여러 스레드가 같이 쓰지 않게).
conn = connect()
init_db(conn)
seed(conn)
names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users ORDER BY name")}
user_ids = list(names)
names["mediator"] = "중재자"
day = today()

# 로그인 대신 이름을 고른다. ?user=<id> 로 즐겨찾기 가능.
NEW = "__new__"
API_URL = os.environ.get("LUNCH_API_URL", "").rstrip("/")  # 있으면 협상을 API·워커에 맡긴다 (docker compose)
STYLE_WORD = {"peacemaker": "잘 양보함", "negotiator": "적당히 맞춤", "stubborn": "잘 안 물러섬"}
with st.sidebar:
    st.markdown("### 나는")
    current = st.query_params.get("user")
    options = user_ids + [NEW]
    me = st.selectbox("이름", options, index=options.index(current) if current in options else None,
                      format_func=lambda u: "➕ 새 프로필 만들기" if u == NEW else names[u],
                      placeholder="이름을 골라 주세요", label_visibility="collapsed")
    if me and me != NEW:
        st.query_params["user"] = me
    st.caption(f"매일 {RUN_AT}에 자동으로 협상해요. 입력을 안 해도 평소 프로필로 참여하고, "
               "'오늘 빠져요'를 누른 날만 빠져요.")

st.title("🍱 오늘 점심 뭐 먹지?")


def rate_now(nid: int, uid: str, key: str) -> None:
    """별을 누르는 즉시 저장한다 (버튼 없이 한 번에)."""
    if (score := st.session_state.get(key)) is not None:
        c = connect()
        save_feedback(c, nid, uid, score + 1)  # stars는 0~4
        c.close()
        st.toast("고마워요! 다음 추천에 반영할게요.")


# 별점 줄 협상이 있으면 맨 위에서 바로 받는다. 먹은 메뉴는 '만족도' 탭에서 적을 수 있다.
if me and me != NEW and (todo := [p for p in pending_feedback(conn) if me in p["users"]]):
    p = todo[0]
    st.markdown(f"**{p['restaurant']}** ({p['created_at'][:10]}) 어땠어요? 별을 누르면 바로 저장돼요.")
    st.feedback("stars", key=f"quick_fb_{p['id']}", on_change=rate_now, args=(p["id"], me, f"quick_fb_{p['id']}"))
tab_today, tab_result, tab_history, tab_fb, tab_profile = st.tabs(
    ["오늘의 취향", "오늘 결과", "협상 기록", "만족도", "내 프로필"])
logged_in = bool(me) and me != NEW


def ask_login() -> None:
    st.info("왼쪽에서 이름을 고르거나 새 프로필을 만들어 주세요.")


with tab_today:
    inputs = daily_inputs(conn, day)
    people, _ = participants(conn, day)
    skipped = [u for u, a in inputs.items() if a.get("skip")]
    st.caption(f"{day} · {RUN_AT} 자동 협상 · 참여 {len(people)}명 · 입력 {len(inputs) - len(skipped)}명"
               + (f" · 빠짐: {', '.join(names.get(u, u) for u in skipped)}" if skipped else ""))
    if negotiation_on(conn, day):
        st.warning("오늘 협상은 이미 끝났어요. 지금 입력하면 내일 협상에는 반영되지 않아요.")
    if not logged_in:
        ask_login()
    else:
        prev = inputs.get(me, {})
        history = past_inputs(conn, me, day)

        def quick_save(answers: dict, msg: str) -> None:
            save_daily_input(conn, day, me, answers)
            for q in QUESTIONS:  # 아래 칸들이 새로 저장한 값으로 다시 그려지게
                st.session_state.pop(f"q_{q['id']}", None)
            st.session_state["today_msg"] = msg
            st.rerun()

        if msg := st.session_state.pop("today_msg", None):
            st.success(msg)
        if prev.get("skip"):
            st.info("오늘은 빠지는 걸로 되어 있어요.")
            if st.button("다시 참여할게요", use_container_width=True):
                quick_save({}, "다시 참여해요. 평소 프로필로 협상해요.")
        else:
            c1, c2, c3 = st.columns(3)
            if c1.button("🙆 아무거나 좋아요", use_container_width=True, help="평소 프로필로 참여해요"):
                quick_save({}, "좋아요! 평소 프로필로 협상해요.")
            if c2.button("🔁 어제처럼", use_container_width=True, disabled=not history,
                         help="지난번에 입력한 취향을 그대로 써요" if history else "지난 입력이 없어요"):
                quick_save({k: v for k, v in history[0].items() if k not in ("note", "note_parsed", "note_usage")},
                           "지난번 취향을 그대로 넣었어요.")
            if c3.button("🙅 오늘 빠져요", use_container_width=True):
                quick_save({"skip": True}, "오늘은 빠질게요. 협상에 참여하지 않아요.")

            # 자주 고른 선택지를 앞에 둔다 (종류·맛·피할 음식만, 강도·태도는 순서가 의미라 그대로).
            counts = Counter((qid, o) for a in history for qid in ("kinds", "tastes", "avoid") for o in a.get(qid, []))
            # 캐릭터는 프로필 기본값을 그날만 바꾸는 칸이라, 지금 기본값을 라벨에 보여 준다.
            mine = load_profile(conn, me) or {}
            base = ((mine.get("preferences") or {}).get("character")
                    or DEFAULT_CHARACTER.get(mine.get("negotiation_style"), "실속파"))
            labels = {"character": f"오늘만 바꿀 캐릭터 · 비우면 프로필 기본값({base})"}
            with st.form("today"):
                st.markdown(f"**{names[me]}** 님, 오늘은 뭐가 당기세요? 원하는 것만 골라 주세요. 안 골라도 참여해요.")
                answers = {}
                for q in QUESTIONS:
                    opts = sorted(q["options"], key=lambda o: -counts[(q["id"], o)])
                    answers[q["id"]] = st.pills(labels.get(q["id"], q["label"]), opts, key=f"q_{q['id']}",
                                                selection_mode="multi" if q["multi"] else "single",
                                                default=prev.get(q["id"]) or ([] if q["multi"] else None))
                answers["note"] = st.text_input(NOTE_LABEL, value=prev.get("note", ""))
                if st.form_submit_button("저장", type="primary", use_container_width=True):
                    saved, note = {k: v for k, v in answers.items() if v}, answers["note"].strip()
                    if note and note == prev.get("note"):  # 같은 한마디면 다시 해석하지 않는다 (고친 선택을 지킨다)
                        saved |= {k: prev[k] for k in ("note_parsed", "note_usage") if k in prev}
                    elif note:
                        try:
                            with st.spinner("한마디를 읽는 중..."):
                                parsed, usage = parse_note(note)
                        except Exception as e:  # 해석 실패해도 글은 에이전트에게 그대로 전달된다
                            st.session_state["today_warn"] = f"한마디를 해석하지 못했어요 ({e}). 글은 에이전트에게 그대로 전달돼요."
                        else:
                            saved = merge(saved, parsed) | {"note_parsed": parsed, "note_usage": usage}
                            quick_save(saved, f"한마디를 이렇게 이해했어요: {describe(parsed)}. 위 선택에 반영했으니 "
                                              "다르면 고쳐서 다시 저장해 주세요." if parsed else
                                       "한마디에서 고를 만한 취향은 못 찾았어요. 글은 에이전트에게 그대로 전달돼요.")
                    save_daily_input(conn, day, me, saved)
                    st.success("저장했어요. 점심 전까지 언제든 고칠 수 있어요.")
            if warn := st.session_state.pop("today_warn", None):
                st.warning(warn)

def live_negotiation(run) -> None:
    """협상을 돌리면서 발언을 하나씩 대화방에 올리고 현황판을 갱신한다. 끝나면 화면을 다시 그린다."""
    board, chat, typing = st.empty(), st.container(), st.empty()
    seen, rounds = [], {}
    typing.markdown(f'<div class="nego">{ui.typing_html()}</div>', unsafe_allow_html=True)

    def on_message(m, s):
        seen.append(m)
        order = list(s.users)
        board.markdown(f'<div class="nego">{ui.board_html(seen, s.candidates, s.shortlist, names, order)}</div>',
                       unsafe_allow_html=True)
        bubble = ui.bubble_html(m, names, order, s.candidates, me=me, fresh=True)
        if m.agent == "mediator":
            with chat:
                ui.html(bubble)
            return
        if m.round not in rounds:  # 라운드마다 탁자 그림 하나, 그 아래 대화 자세히
            with chat:
                rounds[m.round] = (st.empty(), st.expander(f"{m.round}라운드 대화 자세히"))
        scene, detail = rounds[m.round]
        scene.markdown(f'<div class="nego">{ui.scene_html(m.round, seen, order, names, s.candidates, s.shortlist, me=me, fresh=m.agent)}</div>',
                       unsafe_allow_html=True)
        with detail:
            ui.html(bubble)

    try:
        res = run(on_message)
    except Exception as e:
        typing.empty()
        st.error(f"협상 실패: {e}")
    else:
        st.session_state["celebrate"] = res is not None
        st.rerun()


def queued_negotiation(payload: dict) -> None:
    """API에 협상을 맡기고(워커가 실행), 진행 상황을 1초마다 받아 탁자 장면을 다시 그린다.
    화면을 닫거나 새로고침해도 협상은 워커에서 끝까지 간다."""
    import time

    import httpx
    try:
        job = httpx.post(f"{API_URL}/negotiations", json=payload, timeout=10).raise_for_status().json()["job_id"]
    except httpx.HTTPError as e:
        st.error(f"협상을 맡기지 못했어요: {e}")
        return
    view, typing = st.empty(), st.empty()
    typing.markdown(f'<div class="nego">{ui.typing_html()}</div>', unsafe_allow_html=True)
    shown = -1
    while True:
        s = httpx.get(f"{API_URL}/jobs/{job}", timeout=10).json()
        if (nid := s.get("negotiation_id")) is not None:
            data = load_negotiation(conn, nid)
            if data["messages"] and len(data["messages"]) != shown:  # 새 발언이 왔을 때만 다시 그린다
                shown = len(data["messages"])
                with view.container():
                    ui.transcript(data, names, me=me)
        if s["status"] in ("finished", "failed", "stopped", "canceled"):
            typing.empty()
            if s["status"] != "finished":
                st.error(f"협상 실패: {s.get('message') or s['status']}")
            elif s.get("message"):
                st.info(s["message"])
            else:
                st.session_state["celebrate"] = True
                st.rerun()
            return
        time.sleep(1)


with tab_result:
    neg = negotiation_on(conn, day)
    if st.session_state.pop("celebrate", False):
        st.balloons()
    if neg:
        ui.transcript(load_negotiation(conn, neg["id"]), names, me=me)
    else:
        n = len(participants(conn, day)[0])
        st.info(f"아직 오늘 협상 전이에요. {RUN_AT}에 자동으로 돌아요. (지금 참여 {n}명)")
        if st.button("지금 협상 돌리기", disabled=n < 2, help="2명 이상 참여해야 돌릴 수 있어요" if n < 2 else None):
            if API_URL:
                queued_negotiation({"date": day})
            else:
                live_negotiation(lambda cb: run_today(conn, day, on_message=cb)[0])

    # 테스트용: 오늘 이미 돌았거나 입력이 2명 미만이어도, 고른 사람들로 바로 협상한다 (입력한 사람은 그 취향을 쓴다).
    with st.expander("🧪 테스트 협상", expanded=not neg):
        picked = st.multiselect("참여자", user_ids, default=user_ids, format_func=names.get, key="test_users")
        if st.button("테스트 협상 돌리기", type="primary", disabled=len(picked) < 2):
            inputs = daily_inputs(conn, day)
            if API_URL:
                queued_negotiation({"users": picked, "date": day, "force": True})
            else:
                live_negotiation(lambda cb: run_negotiation(
                    conn, picked, answers={u: inputs[u] for u in picked if u in inputs}, context={"date": day},
                    on_message=cb))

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
        ui.transcript(load_negotiation(conn, pick), names, details=True, me=me)

with tab_fb:
    if not logged_in:
        ask_login()
    else:
        mine = [p for p in pending_feedback(conn) if me in p["users"]]
        menus = menus_by_restaurant(conn)
        if not mine:
            st.info("입력할 만족도가 없어요.")
        for p in mine:
            known = menus.get(p["rid"], [])
            with st.form(f"fb_form_{p['id']}"):
                st.markdown(f"**{p['restaurant']}** · {p['created_at'][:10]} (협상 #{p['id']}) 어땠어요?")
                score = st.feedback("stars", key=f"fb_{p['id']}")
                picked = st.selectbox("무엇을 드셨나요? (선택)", [m["id"] for m in known], index=None,
                                      format_func=lambda i: ui.menu_label(next(m for m in known if m["id"] == i)),
                                      placeholder="메뉴판에서 고르기" if known else "아직 등록된 메뉴가 없어요",
                                      key=f"fb_menu_{p['id']}")
                new_name, new_price = ui.menu_inputs(f"fb_new_{p['id']}", "목록에 없으면 직접 입력")
                if st.form_submit_button("저장"):
                    if score is None:
                        st.warning("별점을 골라 주세요.")
                    else:
                        try:
                            menu_id = add_menu_item(conn, p["rid"], new_name, new_price, me) if new_name else picked
                        except ValueError as e:
                            st.warning(str(e))
                        else:
                            save_feedback(conn, p["id"], me, score + 1, menu_item_id=menu_id)  # stars는 0~4
                            st.rerun()

        # 먹은 날이 아니어도 아는 메뉴를 넣을 수 있다. 메뉴판이 가 본 곳에만 쌓이는 쏠림을 줄인다.
        with st.expander("🍽️ 아는 식당 메뉴 추가하기"):
            rows = conn.execute("SELECT id, name, category, walk_min FROM restaurants WHERE is_active = 1 "
                                "ORDER BY walk_min, name").fetchall()
            rid = st.selectbox("식당", [r["id"] for r in rows], index=None, placeholder="식당 이름으로 검색",
                               format_func=lambda i: next(f"{r['name']} · {r['category']} · 도보 {r['walk_min']}분"
                                                          for r in rows if r["id"] == i))
            if rid:
                st.caption("등록된 메뉴: " + (", ".join(map(ui.menu_label, menus.get(rid, []))) or "없음"))
                with st.form("menu_add", clear_on_submit=True):
                    name, price = ui.menu_inputs("menu_add", "메뉴")
                    if st.form_submit_button("추가"):
                        try:
                            add_menu_item(conn, rid, name, price, me)
                        except ValueError as e:
                            st.warning(str(e))
                        else:
                            st.success(f"{name} 추가했어요.")

with tab_profile:
    if not me:
        ask_login()
    else:
        p = load_profile(conn, me) if me != NEW else None
        tags = sorted({t for r in conn.execute("SELECT tags FROM restaurants") for t in json.loads(r["tags"])}
                      - set(POLARIZING) - {"호불호", "저녁"})  # 호불호 음식은 아래 칸에서 따로 고른다
        hc = (p["hard_constraints"] if p else {}) or {}
        pref = (p["preferences"] if p else {}) or {}
        cats = [r[0] for r in conn.execute("SELECT DISTINCT category FROM restaurants ORDER BY category")]
        with st.form("profile"):
            name = st.text_input("이름", value=p["name"] if p else "")
            chars = list(CHARACTERS)
            current = pref.get("character") or DEFAULT_CHARACTER[p["negotiation_style"] if p else "negotiator"]
            character = st.selectbox("내 에이전트 캐릭터 (매일 적용, 오늘의 취향에서 그날만 바꿀 수 있어요)", chars,
                                     index=chars.index(current), key="profile_character",
                                     format_func=lambda c: f"{c} · {STYLE_WORD[CHARACTER_STYLE[c]]} · {CHARACTERS[c]}")
            never = st.multiselect("절대 못 먹는 것 (알레르기 등)", sorted(set(tags) | set(cats)), placeholder="없음",
                                   default=[t for t in hc.get("allergies", []) + hc.get("never", [])
                                            if t not in POLARIZING])
            like_cats = st.multiselect("평소 좋아하는 음식", cats, placeholder="골라 주세요",
                                       default=pref.get("categories", []))
            like_tastes = st.multiselect("평소 좋아하는 맛·스타일", tags, placeholder="골라 주세요",
                                         default=[t for t in pref.get("tastes", []) if t in tags])
            st.markdown("**호불호 음식** (모름이면 이런 식당은 점수가 조금 낮아지고, 싫어요면 후보에서 빠져요)")
            polar = {}
            for food in POLARIZING:
                now = ("좋아요" if food in pref.get("tastes", []) else
                       "싫어요" if food in hc.get("allergies", []) + hc.get("never", []) else "모름")
                polar[food] = st.radio(food, ["좋아요", "모름", "싫어요"], index=["좋아요", "모름", "싫어요"].index(now),
                                       horizontal=True, key=f"polar_{food}")
            memo = st.text_area("에이전트만 아는 메모 (판단에만 쓰고 발언에는 직접 안 나와요)",
                                value=" / ".join(map(str, p["private"].values())) if p else "")
            if st.form_submit_button("저장", type="primary", use_container_width=True):
                if not name.strip():
                    st.warning("이름을 입력해 주세요.")
                else:
                    uid = me if p else f"u_{secrets.token_hex(4)}"
                    private = {"memo": memo.strip()} if memo.strip() else {}
                    liked = [f for f, v in polar.items() if v == "좋아요"]
                    hated = [f for f, v in polar.items() if v == "싫어요"]
                    save_profile(conn, uid, name.strip(), CHARACTER_STYLE[character], {"allergies": never, "never": hated},
                                 {"categories": like_cats, "tastes": like_tastes + liked, "character": character}, private)
                    st.query_params["user"] = uid
                    st.rerun()
