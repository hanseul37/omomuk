"""아키텍처 구조도 (SVG) → docs/images/architecture.svg

좌표를 직접 정해 그린다 (자동 배치는 빈 공간·교차가 생겨서). 컨테이너가 바뀌면 아래 CARDS·ARROWS를 고치고
`uv run python docs/diagrams/architecture_svg.py`.
"""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "images" / "architecture.svg"
W, H = 1600, 960
FONT = "Pretendard, 'Noto Sans KR', 'Apple SD Gothic Neo', 'Malgun Gothic', sans-serif"
INK, SUB, LINE = "#0F172A", "#475569", "#CBD5E1"
LANES = {  # 이름: (색, 옅은 바탕, y, 높이, 제목, 설명)
    "live": ("#2563EB", "#F1F6FF", 96, 200, "실시간 · 점심 협상", "요청은 큐로, 협상은 워커가 끝까지"),
    "ml": ("#16A34A", "#F0F9F3", 316, 200, "MLOps · 예측 모델", "매일 02:00 감시 → 재학습 → 관문 → shadow"),
    "llm": ("#9333EA", "#F7F1FE", 536, 170, "LLMOps · 추적과 평가", "발언 품질을 숫자로, 나빠지면 CI가 막음"),
    "data": ("#64748B", "#F4F6F9", 726, 190, "저장소", "Alembic이 스키마를 관리"),
}
LX, LW = 236, 1084          # 띠 왼쪽 끝, 너비
CW, CH = 178, 92            # 카드 크기
COL = [276, 490, 704, 918]  # 카드 x (띠 안 4칸)
TECH = {  # 기술 태그 색
    "React": "#149ECA", "nginx": "#009639", "FastAPI": "#009688", "Redis": "#DC382D", "Python": "#3776AB", "LightGBM": "#2E7D32",
    "Prefect": "#024DFD", "Evidently": "#7B61FF", "MLflow": "#0194E2", "Langfuse": "#E11D48", "PostgreSQL": "#336791",
    "MinIO": "#C72E49", "ClickHouse": "#E3B505", "NVIDIA Build": "#76B900", "GitLab CI": "#FC6D26", "Teams": "#5B5FC7",
}


def lane_y(lane: str, card_h: int = CH) -> int:
    _, _, y, h, _, _ = LANES[lane]
    return y + 58 + (h - 58 - card_h) // 2


# (id, 띠, x, 이름, 하는 일(줄바꿈 \n), 기술 태그들, 너비)
CARDS = [
    ("user", None, 40, "팀원 브라우저", "오늘의 취향·한마디\n결과 보기·별점", [], CW),
    ("ui", "live", COL[0], "web", "식권·라운드 장면\n발언을 실시간으로", ["React", "nginx"], CW),
    ("api", "live", COL[1], "api", "협상 등록·진행 조회\nSSE 실시간 스트림", ["FastAPI"], CW),
    ("redis", "live", COL[2], "redis", "협상 작업 큐\n(재시도·워커 여러 개)", ["Redis"], CW),
    ("worker", "live", COL[3], "worker", "후보 선정·라운드 진행\n설득 근거 사실 확인", ["Python"], CW),
    ("scheduler", "ml", COL[0], "scheduler", "11:00 오늘 협상 · 02:00 재학습\n03:00 백업 · 주간 식당 동기화", ["Prefect", "Evidently"], 392),
    ("mlflow", "ml", COL[2], "mlflow", "실험·레지스트리·데이터 지문\nchampion·shadow·롤백", ["MLflow"], CW),
    ("predictor", "ml", COL[3], "predictor", "예상 만족도 1~5\nshadow 점수는 기록만", ["FastAPI", "LightGBM"], CW),
    ("eval", "llm", COL[0], "lunch eval", "고정 케이스 12개 협상\n규칙 대체·안전·심사 점수", ["Python", "GitLab CI"], 392),
    ("langfuse", "llm", COL[3], "langfuse", "협상 = trace 하나\n재시도 이유까지 기록", ["Langfuse"], CW),
    ("teams", None, 1376, "Teams", "협상 결과는 팀에\n실패·이상은 운영자에게", ["Teams"], 190),
    ("postgres", "data", COL[0], "postgres", "lunch(운영) · lunch_sim(가상 팀) · lunch_eval\nmlflow · prefect · langfuse",
     ["PostgreSQL"], 606),
    ("minio", "data", COL[3], "minio", "모델 파일 · DB 백업\nLangfuse 원본 이벤트", ["MinIO"], CW),
    ("clickhouse", "data", 1132, "clickhouse", "Langfuse 조회용\n이벤트 저장", ["ClickHouse"], 150),
    ("nvidia", None, 1376, "NVIDIA Build", "에이전트 발언·한마디 해석\n중재자·심사위원", ["NVIDIA Build"], 190),
]
POS = {}


def card(cid, lane, x, name, desc, techs, w) -> str:
    color = LANES[lane][0] if lane else "#334155"
    y = lane_y(lane) if lane else (lane_y("llm") if cid == "teams" else lane_y("live"))
    POS[cid] = (x, y, w, CH)
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{CH}" rx="12" fill="#fff" stroke="{color}" stroke-width="1.6"/>',
           f'<rect x="{x}" y="{y}" width="5" height="{CH}" rx="2" fill="{color}"/>',
           f'<text x="{x + 16}" y="{y + 24}" font-size="15" font-weight="700" fill="{INK}">{escape(name)}</text>']
    for i, line in enumerate(desc.split("\n")):
        out.append(f'<text x="{x + 16}" y="{y + 44 + i * 16}" font-size="12" fill="{SUB}">{escape(line)}</text>')
    tx = x + 16
    for t in techs:  # 기술 태그
        tw = 14 + len(t) * 6.6
        out.append(f'<rect x="{tx}" y="{y + CH - 22}" width="{tw:.0f}" height="16" rx="8" fill="{TECH[t]}1A"/>'
                   f'<circle cx="{tx + 8}" cy="{y + CH - 14}" r="3" fill="{TECH[t]}"/>'
                   f'<text x="{tx + 14}" y="{y + CH - 10}" font-size="10.5" font-weight="600" fill="{TECH[t]}">{escape(t)}</text>')
        tx += tw + 6
    return "\n".join(out)


def side(cid, s):
    x, y, w, h = POS[cid]
    return {"r": (x + w, y + h / 2), "l": (x, y + h / 2), "t": (x + w / 2, y), "b": (x + w / 2, y + h)}[s]


def arrow(points, color, label="", num=None, dashed=False, label_at=0, dx=0, dy=-8) -> str:
    """points: [(x,y), ...] 직선 꺾은선. label은 label_at번째 선분 가운데 위에."""
    d = "M " + " L ".join(f"{x:.0f} {y:.0f}" for x, y in points)
    dash = ' stroke-dasharray="6 5"' if dashed else ""
    out = [f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2"{dash} marker-end="url(#a-{color[1:]})"/>']
    (x1, y1), (x2, y2) = points[label_at], points[label_at + 1]
    mx, my = (x1 + x2) / 2 + dx, (y1 + y2) / 2 + dy
    if num:
        cx = mx - (8 + len(label) * 6.2 if label else 0)  # 글씨가 있으면 그 왼쪽, 없으면 선 위 가운데
        cy = my - 4 if label else (y1 + y2) / 2 - 14
        out.append(f'<circle cx="{cx}" cy="{cy}" r="9" fill="{color}"/>'
                   f'<text x="{cx}" y="{cy + 4}" font-size="11" font-weight="700" fill="#fff" '
                   f'text-anchor="middle">{num}</text>')
    if label:
        out.append(f'<text x="{mx}" y="{my}" font-size="12" font-weight="600" fill="{color}" text-anchor="middle" '
                   f'paint-order="stroke" stroke="#fff" stroke-width="4">{escape(label)}</text>')
    return "\n".join(out)


def build() -> str:
    parts = [f'<rect width="{W}" height="{H}" fill="#fff"/>',
             f'<text x="40" y="44" font-size="24" font-weight="800" fill="{INK}">점심 협상 에이전트 · 시스템 구조</text>',
             f'<text x="40" y="70" font-size="13" fill="{SUB}">docker compose 한 번으로 뜨는 컨테이너들. 계산은 코드, 말은 LLM.</text>']
    for key, (color, tint, y, h, title, note) in LANES.items():
        parts.append(f'<rect x="{LX}" y="{y}" width="{LW}" height="{h}" rx="16" fill="{tint}" stroke="{color}33"/>'
                     f'<text x="{LX + 20}" y="{y + 30}" font-size="14" font-weight="800" fill="{color}">{escape(title)}</text>'
                     f'<text x="{LX + 20}" y="{y + 48}" font-size="11.5" fill="{SUB}">{escape(note)}</text>')
    # 외부 서비스 띠
    parts.append(f'<rect x="1356" y="96" width="230" height="200" rx="16" fill="#F4F6F9" stroke="#64748B33"/>'
                 f'<text x="1376" y="126" font-size="14" font-weight="800" fill="#64748B">외부</text>')
    for c in CARDS:
        parts.append(card(*c))
    blue, green, purple, gray = (LANES[k][0] for k in ("live", "ml", "llm", "data"))
    wx, wy, ww, wh = POS["worker"]
    parts += [
        arrow([side("user", "r"), side("ui", "l")], blue, "", "1"),
        arrow([side("ui", "r"), side("api", "l")], blue, "", "2"),
        arrow([side("api", "r"), side("redis", "l")], blue, ""),
        arrow([side("redis", "r"), side("worker", "l")], blue, "", "3"),
        arrow([side("worker", "r"), side("nvidia", "l")], purple, "발언 생성", "4", dx=-20),
        arrow([side("worker", "b"), side("predictor", "t")], blue, "예상 만족도", "5", dx=52, dy=4),
        # 11:00 오늘 협상: scheduler 위 → redis 아래 (띠 사이 틈으로)
        arrow([(POS["scheduler"][0] + 330, POS["scheduler"][1]), (POS["scheduler"][0] + 330, 306),
               (side("redis", "b")[0], 306), side("redis", "b")], blue, "11:00 오늘 협상", dashed=True, label_at=0,
              dx=-60, dy=2),
        arrow([(POS["scheduler"][0] + 392, side("mlflow", "l")[1]), side("mlflow", "l")], green, ""),
        arrow([side("mlflow", "r"), side("predictor", "l")], green, "", "7"),
        # 추적: worker 오른쪽 → 띠 오른쪽 틈으로 내려가 langfuse 오른쪽
        arrow([(wx + ww, wy + wh - 18), (1150, wy + wh - 18), (1150, side("langfuse", "r")[1]), side("langfuse", "r")],
              purple, "추적", dashed=True, label_at=1, dx=22),
        arrow([side("eval", "r"), side("langfuse", "l")], purple, "평가 점수·데이터셋", "8"),
    ]
    # 재학습 번호 6: scheduler 카드 안쪽 표시
    sx, sy, sw, _ = POS["scheduler"]
    parts.append(f'<circle cx="{sx + sw - 18}" cy="{sy + 18}" r="9" fill="{green}"/>'
                 f'<text x="{sx + sw - 18}" y="{sy + 22}" font-size="11" font-weight="700" fill="#fff" text-anchor="middle">6</text>'
                 f'<text x="{sx + 200}" y="{sy + 44}" font-size="12" fill="{SUB}">감시 → 학습 → 관문</text>'
                 f'<text x="{sx + 200}" y="{sy + 60}" font-size="12" fill="{SUB}">→ shadow 판정·승격</text>')
    ex, ey, ew, _ = POS["eval"]
    parts.append(f'<text x="{ex + 200}" y="{ey + 44}" font-size="12" fill="{SUB}">프롬프트가 바뀐 커밋마다</text>'
                 f'<text x="{ex + 200}" y="{ey + 60}" font-size="12" fill="{SUB}">기준값보다 나빠지면 CI 실패</text>')
    # 범례
    lx, ly = 1356, 330
    parts.append(f'<text x="{lx}" y="{ly}" font-size="13" font-weight="800" fill="{INK}">흐름</text>')
    steps = [("1", blue, "팀원이 취향을 남기고 별점을 줌"), ("2", blue, "화면은 API로만 읽고 씀, 협상은 큐에 넣음"),
             ("3", blue, "워커가 협상을 끝까지 실행"), ("4", purple, "대리인 발언은 LLM, 검사는 코드"),
             ("5", blue, "점수는 예측 모델이 계산"), ("6", green, "매일 밤 재학습·관문·shadow"),
             ("7", green, "이긴 모델이 champion으로 교체"), ("8", purple, "프롬프트 품질을 평가로 지킴")]
    for i, (n, c, t) in enumerate(steps):
        y = ly + 26 + i * 26
        parts.append(f'<circle cx="{lx + 9}" cy="{y - 4}" r="9" fill="{c}"/>'
                     f'<text x="{lx + 9}" y="{y}" font-size="11" font-weight="700" fill="#fff" text-anchor="middle">{n}</text>'
                     f'<text x="{lx + 26}" y="{y}" font-size="12" fill="{INK}">{escape(t)}</text>')
    markers = "".join(
        f'<marker id="a-{c[1:]}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        f'<path d="M0 0 L10 5 L0 10 z" fill="{c}"/></marker>' for c in (blue, green, purple, gray))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
            f'font-family="{FONT}"><defs>{markers}</defs>\n' + "\n".join(parts) + "\n</svg>\n")


if __name__ == "__main__":
    OUT.write_text(build(), encoding="utf-8")
    print(OUT)
