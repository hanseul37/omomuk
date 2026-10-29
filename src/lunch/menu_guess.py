"""AI 추정 메뉴: 카카오는 메뉴를 주지 않고 사람도 입력하지 않으니, 가게 이름·분류로 흔한 메뉴를 LLM이 추정한다.

결과는 data/menu_guess.json에 저장하고 seed가 DB(menu_items, source='guess')에 넣는다.
추정이라 점수에는 절반만 반영하고, 알레르기·호불호·저녁 위주 판단에는 쓰지 않는다 (실제 메뉴만 쓴다).
실행: uv run --env-file .env lunch guess-menus
"""
import json
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from lunch.llm.client import LLMFormatError, chat_json
from lunch.negotiation.agents import render
from lunch.storage.db import MAX_MENU_NAME, data_dir

MAX_ITEMS = 8


class MenuGuess(BaseModel):
    menus: list[str] = Field(min_length=1, max_length=12)


def guess_path() -> Path:
    return data_dir() / "menu_guess.json"


def clean(names: list[str]) -> list[str]:
    out = [" ".join(n.split()) for n in names]
    return list(dict.fromkeys(n for n in out if 0 < len(n) <= MAX_MENU_NAME))[:MAX_ITEMS]


def guess_one(r: dict) -> tuple[list[str], dict]:
    msgs = [{"role": "system", "content": render("menu_guess.md", name=r["name"], category=r["kakao_category"])},
            {"role": "user", "content": "이 가게의 대표 메뉴를 JSON 하나로 출력해."}]
    # mock일 때는 이름에서 찾은 대표 메뉴를 그대로 돌려준다 (테스트·오프라인용).
    fallback = MenuGuess(menus=[d["name"] for d in r.get("dishes") or []] or [r["kakao_category"].split(">")[-1].strip()])
    obj, usage = chat_json("agent", msgs, MenuGuess, mock_obj=fallback)
    return clean(obj.menus), usage


def guess_all(restaurants: list[dict], path: Path, force: bool = False, limit: int | None = None) -> dict[str, list[str]]:
    """점심 후보가 될 수 있는 식당(운영 중, 저녁 위주 아님)만. 이미 추정한 곳은 건너뛴다 (force면 다시)."""
    done = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    todo = [r for r in restaurants if r.get("is_active", True) and "저녁" not in r["tags"]
            and (force or r["id"] not in done)][:limit]
    for i, r in enumerate(todo, 1):
        try:
            done[r["id"]], _ = guess_one(r)
        except LLMFormatError as e:
            print(f"  건너뜀 {r['name']}: {e}", file=sys.stderr)
            continue
        print(f"[{i}/{len(todo)}] {r['name']}: {', '.join(done[r['id']])}", flush=True)
        if i % 20 == 0:  # 중간에 끊겨도 이어서 할 수 있게 자주 저장
            path.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    path.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    return done
