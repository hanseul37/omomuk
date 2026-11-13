"""오늘의 한마디(자유 입력)를 오늘의 취향 답변 형식으로 바꾼다. 말을 이해하는 건 LLM, 점수 계산은 그대로 코드.

"어제 회식해서 해장하고 싶어요" → {"kinds": ["국물"], "kinds_level": "많이"} 처럼 버튼으로 고른 것과 같은 값이 된다.
"""
from typing import Literal

from pydantic import BaseModel, Field

from server.llm.client import chat_json
from server.negotiation.agents import dump, render
from server.preferences import OPTIONS_BY_ID as O


class NoteAnswers(BaseModel):
    kinds: list[Literal[tuple(O["kinds"])]] = []
    kinds_level: Literal[tuple(O["kinds_level"])] | None = None
    tastes: list[Literal[tuple(O["tastes"])]] = []
    tastes_level: Literal[tuple(O["tastes_level"])] | None = None
    amount: Literal[tuple(O["amount"])] | None = None
    avoid: list[Literal[tuple(O["avoid"])]] = []
    avoid_level: Literal[tuple(O["avoid_level"])] | None = None
    walk: Literal[tuple(O["walk"])] | None = None


FIELDS = list(NoteAnswers.model_fields)


class DayInput(NoteAnswers):
    """화면이 저장하는 오늘의 취향. 선택지 밖 값은 협상에서 KeyError를 내므로 저장 전에 막는다.
    화면이 돌려보내는 note_parsed·note_usage는 서버가 다시 채우므로 버린다."""
    character: Literal[tuple(O["character"])] | None = None
    note: str | None = Field(None, max_length=500)
    skip: bool | None = None


def keyword_parse(note: str) -> NoteAnswers:
    """선택지 단어가 글에 그대로 있는 것만 고른다 (mock 응답)."""
    out = {}
    for f in FIELDS:
        hits = [o for o in O[f] if o in note]
        if hits:
            out[f] = hits if isinstance(NoteAnswers.model_fields[f].default, list) else hits[0]
    return NoteAnswers(**out)


def parse_note(note: str) -> tuple[dict, dict]:
    """(해석한 답변, LLM 사용량). 해석한 답변은 값이 있는 항목만."""
    prompt = render("note.md", note=note, options=dump({f: O[f] for f in FIELDS}))
    obj, usage = chat_json("agent", [{"role": "user", "content": prompt}], NoteAnswers, mock_obj=keyword_parse(note),
                           name="한마디 해석")
    # 선택지를 전부 고른 목록은 아무것도 안 고른 것과 같다 (LLM이 근거 없이 채운 경우)
    return {k: v for k, v in obj.model_dump(exclude_defaults=True).items()
            if not (isinstance(v, list) and set(v) == set(O[k]))}, usage


def merge(answers: dict, parsed: dict) -> dict:
    """버튼으로 직접 고른 값이 우선이다. 목록은 합치고, 하나만 고르는 항목은 비어 있을 때만 채운다."""
    out = dict(answers)
    for k, v in parsed.items():
        if isinstance(v, list):
            out[k] = list(dict.fromkeys(out.get(k, []) + v))
        elif not out.get(k):
            out[k] = v
    return out
