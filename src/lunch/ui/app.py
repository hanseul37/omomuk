"""점심 협상 화면. DB에 직접 붙지 않고 앱 API(lunch api)만 부른다.
실행: uv run lunch api & uv run lunch worker & uv run streamlit run src/lunch/ui/app.py (LUNCH_API_URL, 기본 localhost:8700)"""
import time
from collections import Counter

import streamlit as st

from lunch.daily import RUN_AT, today
from lunch.note import merge
from lunch.preferences import CHARACTER_STYLE, CHARACTERS, DEFAULT_CHARACTER, NOTE_LABEL, POLARIZING, QUESTIONS, describe
from lunch.ui import api_client as api
from lunch.ui import components as ui
from lunch.ui.api_client import ApiError

st.set_page_config(page_title="점심 뭐 먹지", page_icon="🍱", layout="centered")
ui.inject_css()

try:
    names = {u["id"]: u["name"] for u in api.users()}
except ApiError as e:
    st.error(f"{e}. `lunch api`가 떠 있는지 확인해 주세요.")
    st.stop()
user_ids = list(names)
names["mediator"] = "중재자"
day = today()
today_info = api.day(day)
# 동물은 협상 화면과 같게 오늘 참여자 순서로 (빠진 사람은 그 뒤)
seat_order = today_info["participants"] + [u for u in user_ids if u not in today_info["participants"]]
face = {u: ui.AVATARS[i % len(ui.AVATARS)] for i, u in enumerate(seat_order)}

# 로그인 대신 이름을 고른다. ?user=<id> 로 즐겨찾기 가능.
NEW = "__new__"
STYLE_WORD = {"peacemaker": "잘 양보함", "negotiator": "적당히 맞춤", "stubborn": "잘 안 물러섬"}
me = NEW if st.session_state.get("new_profile") else st.query_params.get("user")
me = me if me in user_ids or me == NEW else None
logged_in = me not in (None, NEW)


def pick_user(uid: str | None) -> None:
    st.session_state["new_profile"] = uid == NEW
    if uid and uid != NEW:
        st.query_params["user"] = uid
    else:
        st.query_params.pop("user", None)


# ---------- 앱 바 ----------
bar, who = st.columns([3, 1], vertical_alignment="center")
bar.markdown(f'<div class="appbar"><span class="logo">🍱 점심 뭐 먹지</span>'
             f'<span class="date">{ui.day_label(day)}</span></div>', unsafe_allow_html=True)
if logged_in:
    with who.popover(f"{face[me]} {names[me]}", use_container_width=True):
        for u in user_ids:
            if u != me:
                st.button(f"{face[u]} {names[u]}", key=f"switch_{u}", on_click=pick_user, args=(u,),
                          use_container_width=True)
        st.button("➕ 새 프로필", key="switch_new", on_click=pick_user, args=(NEW,), use_container_width=True)


def rate_now(nid: int, uid: str, key: str) -> None:
    """별을 누르는 즉시 저장한다 (버튼 없이 한 번에)."""
    if (score := st.session_state.get(key)) is not None:
        api.save_feedback(nid, uid, score + 1)  # stars는 0~4
        st.toast("고마워요! 다음 추천에 반영할게요.")


def profile_form(uid: str | None, p: dict | None) -> None:
    all_restaurants = api.restaurants()
    tags = sorted({t for r in all_restaurants for t in r["tags"]}
                  - set(POLARIZING) - {"호불호", "저녁"})  # 호불호 음식은 아래 칸에서 따로 고른다
    hc = (p["hard_constraints"] if p else {}) or {}
    pref = (p["preferences"] if p else {}) or {}
    cats = sorted({r["category"] for r in all_restaurants})
    with st.form("profile"):
        name = st.text_input("이름", value=p["name"] if p else "")
        chars = list(CHARACTERS)
        current = pref.get("character") or DEFAULT_CHARACTER[p["negotiation_style"] if p else "negotiator"]
        character = st.radio("내 에이전트 캐릭터 · 협상에서 이런 말투로 말해요", chars, index=chars.index(current),
                             key="profile_character", format_func=lambda c: f"{c} ({STYLE_WORD[CHARACTER_STYLE[c]]})",
                             captions=[CHARACTERS[c].split(". ")[0] for c in chars])
        never = st.multiselect("절대 못 먹는 것 (알레르기 등)", sorted(set(tags) | set(cats)), placeholder="없음",
                               default=[t for t in hc.get("allergies", []) + hc.get("never", []) if t not in POLARIZING])
        like_cats = st.multiselect("평소 좋아하는 음식", cats, placeholder="골라 주세요", default=pref.get("categories", []))
        like_tastes = st.multiselect("평소 좋아하는 맛·스타일", tags, placeholder="골라 주세요",
                                     default=[t for t in pref.get("tastes", []) if t in tags])
        st.markdown("**호불호 음식** · 모름이면 이런 식당은 점수가 조금 낮아지고, 싫어요면 후보에서 빠져요")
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
                liked = [f for f, v in polar.items() if v == "좋아요"]
                hated = [f for f, v in polar.items() if v == "싫어요"]
                saved_id = api.save_profile(
                    uid if p else None, name=name.strip(), negotiation_style=CHARACTER_STYLE[character],
                    hard_constraints={"allergies": never, "never": hated},
                    preferences={"categories": like_cats, "tastes": like_tastes + liked, "character": character},
                    private={"memo": memo.strip()} if memo.strip() else {})
                pick_user(saved_id)
                st.toast("프로필을 저장했어요.")
                st.rerun()


# ---------- 누구세요? / 새 프로필 ----------
if me is None:
    st.markdown(ui.empty_html("🍱", "누구세요?", "이름을 누르면 시작해요. 다음부터는 이 주소를 즐겨찾기 하면 바로 들어와요."),
                unsafe_allow_html=True)
    cols = st.columns(3)
    for i, u in enumerate(user_ids):
        cols[i % 3].button(f"{face[u]} {names[u]}", key=f"pick_{u}", on_click=pick_user, args=(u,),
                           use_container_width=True)
    cols[len(user_ids) % 3].button("➕ 새 프로필 만들기", on_click=pick_user, args=(NEW,), use_container_width=True)
    st.stop()
if me == NEW:
    st.subheader("새 프로필 만들기")
    st.caption(f"매일 {RUN_AT}에 이 프로필로 협상에 참여해요. 오늘만 다르게 먹고 싶으면 '내 취향'에서 바꾸면 돼요.")
    profile_form(None, None)
    if user_ids:
        st.button("취소", on_click=pick_user, args=(None,))
    st.stop()

# 별점 줄 협상이 있으면 맨 위에서 바로 받는다. 먹은 메뉴는 '별점' 탭에서 적을 수 있다.
pending = [p for p in api.pending_feedback(me) if ui.after_lunch(p["created_at"])]  # 먹기 전엔 묻지 않는다
if pending:
    p = pending[0]
    with st.container(border=True):
        st.markdown(f"**{p['restaurant']}** ({ui.day_label(p['created_at'][:10])}) 어땠어요? 별을 누르면 바로 저장돼요.")
        st.feedback("stars", key=f"quick_fb_{p['id']}", on_change=rate_now, args=(p["id"], me, f"quick_fb_{p['id']}"))
tab_home, tab_mine, tab_history, tab_fb, tab_profile = st.tabs(["오늘", "내 취향", "기록", "별점", "프로필"])
inputs = today_info["inputs"]
prev = inputs.get(me, {})
history = api.past_inputs(me, day)


def quick_save(answers: dict, msg: str, where: str = "home") -> None:
    api.save_input(day, me, answers)
    for q in QUESTIONS:  # 취향 칸들이 새로 저장한 값으로 다시 그려지게
        st.session_state.pop(f"q_{q['id']}", None)
    st.session_state[f"{where}_msg"] = msg  # 누른 탭에 알린다
    st.rerun()


def queued_negotiation(payload: dict) -> None:
    """API에 협상을 맡기고(워커가 실행), 진행 상황을 1초마다 받아 탁자 장면을 다시 그린다.
    화면을 닫거나 새로고침해도 협상은 워커에서 끝까지 간다."""
    try:
        job = api.start(payload)
    except ApiError as e:
        st.error(f"협상을 맡기지 못했어요: {e}")
        return
    view, typing = st.empty(), st.empty()
    typing.markdown(f'<div class="nego">{ui.typing_html()}</div>', unsafe_allow_html=True)
    shown = -1
    while True:
        s = api.job(job)
        if (nid := s.get("negotiation_id")) is not None:
            data = api.negotiation(nid)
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


# ---------- 오늘 ----------
with tab_home:
    done = today_info["negotiation_id"]
    if st.session_state.pop("celebrate", False):
        st.balloons()
    if msg := st.session_state.pop("home_msg", None):
        st.success(msg)
    if done:
        ui.transcript(api.negotiation(done), names, me=me)
    else:
        people = today_info["participants"]
        st.markdown(ui.home_html(people, names, inputs, me, RUN_AT, ui.until_run(RUN_AT)), unsafe_allow_html=True)
        if prev.get("skip"):
            st.info("오늘은 빠지기로 했어요.")
            if st.button("다시 참여할게요", use_container_width=True):
                quick_save({}, "다시 참여해요. 평소 프로필로 협상해요.")
        else:
            st.caption(f"{RUN_AT}에 {len(people)}명이 함께 협상해요. 아무것도 안 해도 평소 프로필로 참여하고, "
                       "오늘 당기는 게 있으면 '내 취향'에 남겨 주세요.")
            c1, c2, c3 = st.columns(3)
            if c1.button("🙆 아무거나 좋아요", use_container_width=True, help="평소 프로필로 참여해요"):
                quick_save({}, "좋아요! 평소 프로필로 협상해요.")
            if c2.button("🔁 어제처럼", use_container_width=True, disabled=not history,
                         help="지난번에 입력한 취향을 그대로 써요" if history else "지난 입력이 없어요"):
                quick_save({k: v for k, v in history[0].items() if k not in ("note", "note_parsed", "note_usage")},
                           "지난번 취향을 그대로 넣었어요.")
            if c3.button("🙅 오늘 빠져요", use_container_width=True):
                quick_save({"skip": True}, "오늘은 빠질게요. 협상에 참여하지 않아요.")
        if st.button("기다리지 않고 지금 협상하기", disabled=len(people) < 2,
                     help="2명 이상 참여해야 돌릴 수 있어요" if len(people) < 2 else None):
            queued_negotiation({"date": day})

    # 테스트용: 오늘 이미 돌았거나 입력이 2명 미만이어도, 고른 사람들로 바로 협상한다 (입력한 사람은 그 취향을 쓴다).
    with st.expander("🧪 테스트 협상"):
        picked = st.multiselect("참여자", user_ids, default=user_ids, format_func=names.get, key="test_users")
        if st.button("테스트 협상 돌리기", type="primary", disabled=len(picked) < 2):
            queued_negotiation({"users": picked, "date": day, "force": True})

# ---------- 내 취향 ----------
with tab_mine:
    if today_info["negotiation_id"]:
        st.info("오늘 협상은 끝났어요. 여기서 고친 취향은 오늘 결과에 반영되지 않아요.")
    if prev.get("skip"):
        st.info("오늘은 빠지기로 했어요. '오늘' 탭에서 다시 참여할 수 있어요.")
    else:
        # 자주 고른 선택지를 앞에 둔다 (종류·맛·피할 음식만, 강도·태도는 순서가 의미라 그대로).
        counts = Counter((qid, o) for a in history for qid in ("kinds", "tastes", "avoid") for o in a.get(qid, []))
        # 캐릭터는 프로필 기본값을 그날만 바꾸는 칸이라, 지금 기본값을 라벨에 보여 준다.
        mine = api.profile(me) or {}
        base = ((mine.get("preferences") or {}).get("character")
                or DEFAULT_CHARACTER.get(mine.get("negotiation_style"), "실속파"))
        labels = {"character": f"오늘만 바꿀 캐릭터 · 비우면 프로필 기본값({base})"}
        main = ("kinds", "tastes", "walk")  # 대부분은 이것만 고른다. 나머지는 접어 둔다

        def pills(q: dict):
            opts = sorted(q["options"], key=lambda o: -counts[(q["id"], o)])
            return st.pills(labels.get(q["id"], q["label"]), opts, key=f"q_{q['id']}",
                            selection_mode="multi" if q["multi"] else "single",
                            default=prev.get(q["id"]) or ([] if q["multi"] else None))

        with st.form("today"):
            st.markdown(f"**{names[me]}** 님, 오늘은 뭐가 당기세요? 고르지 않은 건 평소 프로필대로 해요.")
            answers = {"note": st.text_input(NOTE_LABEL, value=prev.get("note", ""))}
            for q in QUESTIONS:
                if q["id"] in main:
                    answers[q["id"]] = pills(q)
            with st.expander("더 자세히 · 양, 피할 음식, 오늘 캐릭터"):
                for q in QUESTIONS:
                    if q["id"] not in main:
                        answers[q["id"]] = pills(q)
            if st.form_submit_button("저장", type="primary", use_container_width=True):
                saved, note = {k: v for k, v in answers.items() if v}, answers["note"].strip()
                if note and note == prev.get("note"):  # 같은 한마디면 다시 해석하지 않는다 (고친 선택을 지킨다)
                    saved |= {k: prev[k] for k in ("note_parsed", "note_usage") if k in prev}
                elif note:
                    try:
                        with st.spinner("한마디를 읽는 중..."):
                            parsed, usage = api.parse_note(note)
                    except ApiError as e:  # 해석 실패해도 글은 에이전트에게 그대로 전달된다
                        st.session_state["today_warn"] = f"{e}. 글은 에이전트에게 그대로 전달돼요."
                    else:
                        saved = merge(saved, parsed) | {"note_parsed": parsed, "note_usage": usage}
                        quick_save(saved, f"한마디를 이렇게 이해했어요: {describe(parsed)}. 취향 칸에 반영했으니 "
                                          "다르면 고쳐서 다시 저장해 주세요." if parsed else
                                   "한마디에서 고를 만한 취향은 못 찾았어요. 글은 에이전트에게 그대로 전달돼요.", "mine")
                api.save_input(day, me, saved)
                st.toast("저장했어요.")
                st.success(f"저장했어요. {RUN_AT} 전까지 언제든 고칠 수 있어요.")
        if msg := st.session_state.pop("mine_msg", None):
            st.success(msg)
        if warn := st.session_state.pop("today_warn", None):
            st.warning(warn)

# ---------- 기록 ----------
with tab_history:
    negs = api.negotiations()
    if not negs:
        st.markdown(ui.empty_html("📜", "아직 협상 기록이 없어요", f"매일 {RUN_AT}에 협상하면 여기에 쌓여요."),
                    unsafe_allow_html=True)
    else:
        st.markdown(ui.history_html(negs[:6]), unsafe_allow_html=True)
        pick = st.selectbox(
            "협상", [n["id"] for n in negs],
            format_func=lambda i: next(
                f"{ui.day_label(n['created_at'][:10])} · {n['restaurant'] or '결과 없음'}" for n in negs if n["id"] == i))
        ui.transcript(api.negotiation(pick), names, details=True, me=me)

# ---------- 별점 ----------
with tab_fb:
    menus = api.menus()
    if not pending:
        st.markdown(ui.empty_html("⭐", "남길 별점이 없어요",
                                  "점심을 먹고 나면 여기서 별점을 남겨 주세요. 별점이 쌓일수록 추천이 내 입맛에 맞춰져요."),
                    unsafe_allow_html=True)
    for p in pending:
        known = menus.get(p["rid"], [])
        with st.form(f"fb_form_{p['id']}"):
            st.markdown(f"**{p['restaurant']}** · {ui.day_label(p['created_at'][:10])} 어땠어요?")
            score = st.feedback("stars", key=f"fb_{p['id']}")
            picked = st.selectbox("무엇을 드셨나요? (선택)", [m["id"] for m in known], index=None,
                                  format_func=lambda i: ui.menu_label(next(m for m in known if m["id"] == i)),
                                  placeholder="메뉴판에서 고르기" if known else "아직 등록된 메뉴가 없어요",
                                  key=f"fb_menu_{p['id']}")
            new_name, new_price = ui.menu_inputs(f"fb_new_{p['id']}", "목록에 없으면 직접 입력")
            if st.form_submit_button("별점 저장"):
                if score is None:
                    st.warning("별점을 골라 주세요.")
                else:
                    try:
                        menu_id = api.add_menu(p["rid"], new_name, new_price, me) if new_name else picked
                    except ApiError as e:
                        st.warning(str(e))
                    else:
                        api.save_feedback(p["id"], me, score + 1, menu_item_id=menu_id)  # stars는 0~4
                        st.toast("별점을 저장했어요.")
                        st.rerun()

    # 먹은 날이 아니어도 아는 메뉴를 넣을 수 있다. 메뉴판이 가 본 곳에만 쌓이는 쏠림을 줄인다.
    with st.expander("🍽️ 아는 식당 메뉴·휴무 추가하기"):
        rows = [r for r in api.restaurants() if r["is_active"]]
        rid = st.selectbox("식당", [r["id"] for r in rows], index=None, placeholder="식당 이름으로 검색",
                           format_func=lambda i: next(f"{r['name']} · {r['category']} · 도보 {r['walk_min']}분"
                                                      for r in rows if r["id"] == i))
        if rid:
            st.caption("등록된 메뉴: " + (", ".join(map(ui.menu_label, menus.get(rid, []))) or "없음"))
            with st.form("menu_add", clear_on_submit=True):
                name, price = ui.menu_inputs("menu_add", "메뉴")
                if st.form_submit_button("메뉴 추가"):
                    try:
                        api.add_menu(rid, name, price, me)
                    except ApiError as e:
                        st.warning(str(e))
                    else:
                        st.success(f"{name} 추가했어요.")
            r = next(r for r in rows if r["id"] == rid)
            with st.form("closed_weekdays"):
                days = st.multiselect("정기 휴무", range(7), default=r["closed_weekdays"],
                                      format_func=lambda d: "월화수목금토일"[d] + "요일",
                                      help="그 요일에는 협상 후보에서 빠져요")
                if st.form_submit_button("휴무 저장"):
                    api.set_closed_weekdays(rid, days)
                    st.success("저장했어요.")

# ---------- 프로필 ----------
with tab_profile:
    profile_form(me, api.profile(me))
