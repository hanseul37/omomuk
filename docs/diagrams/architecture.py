"""아키텍처 구조도 (diagrams). docker-compose.yml의 컨테이너와 흐름을 그린다 → docs/images/architecture.png

그리기 (Graphviz·한글 글꼴을 컨테이너 안에서 쓴다. Git Bash에서는 앞에 MSYS_NO_PATHCONV=1):
  docker run --rm -v "$(pwd -W)":/work -w /work python:3.13-slim sh -c \\
    "apt-get update -qq && apt-get install -y -qq graphviz fonts-noto-cjk && pip install -q diagrams && python docs/diagrams/architecture.py"
"""
from pathlib import Path

from diagrams import Cluster, Diagram, Edge
from diagrams.custom import Custom
from diagrams.onprem.ci import GitlabCI
from diagrams.onprem.client import Users
from diagrams.onprem.database import ClickHouse, PostgreSQL
from diagrams.onprem.inmemory import Redis
from diagrams.onprem.mlops import Mlflow
from diagrams.programming.framework import FastAPI
from diagrams.programming.language import Python

HERE = Path(__file__).parent
ICON = {n: str(HERE / "icons" / f"{n}.png") for n in ("streamlit", "prefect", "minio", "nvidia", "langfuse")}
FONT = "Noto Sans CJK KR"
LIVE, ML, LLM, DATA = "#2563EB", "#16A34A", "#9333EA", "#64748B"  # 실시간 / MLOps / LLMOps / 저장


def edge(color: str, label: str = "", **kw) -> Edge:
    return Edge(color=color, label=label, fontcolor=color, fontname=FONT, fontsize="11", penwidth="1.6", **kw)


def cluster(label: str, color: str):
    return Cluster(label, graph_attr={"fontname": FONT, "fontsize": "14", "fontcolor": color, "color": color,
                                      "bgcolor": color + "0F", "style": "rounded", "penwidth": "1.5", "margin": "18"})


with Diagram("", filename=str(HERE.parent / "images" / "architecture"), show=False, direction="LR", outformat="png",
             graph_attr={"fontname": FONT, "pad": "0.4", "nodesep": "0.7", "ranksep": "1.1", "splines": "spline",
                         "bgcolor": "white", "dpi": "130", "compound": "true"},
             node_attr={"fontname": FONT, "fontsize": "12"}):
    team = Users("팀원 브라우저")

    with Cluster("docker compose", graph_attr={"fontname": FONT, "fontsize": "16", "style": "rounded,dashed",
                                               "color": "#94A3B8", "bgcolor": "white", "margin": "24"}):
        with cluster("실시간: 점심 협상", LIVE):
            ui = Custom("ui\n원형 탁자 화면", ICON["streamlit"])
            api = FastAPI("api\n협상 등록·진행 조회")
            queue = Redis("redis\n협상 큐")
            worker = Python("worker\n협상 엔진\n후보·라운드·설득 검증")
            predictor = FastAPI("predictor\nchampion + shadow")

        with cluster("MLOps: 예측 모델", ML):
            scheduler = Custom("scheduler\n11:00 협상 · 02:00 재학습\n감시(Evidently)·관문·shadow", ICON["prefect"])
            mlflow = Mlflow("mlflow\n실험·레지스트리")
            minio = Custom("minio\n모델 파일", ICON["minio"])

        with cluster("LLMOps: 추적·평가", LLM):
            langfuse = Custom("langfuse\ntrace · 평가 데이터셋", ICON["langfuse"])
            clickhouse = ClickHouse("clickhouse")

        with cluster("저장소", DATA):
            pg = PostgreSQL("postgres\nlunch · lunch_sim\nmlflow · prefect · langfuse")

    with cluster("외부 서비스", DATA):
        nvidia = Custom("NVIDIA Build\nLLM", ICON["nvidia"])
        ci = GitlabCI("GitLab CI\n테스트 · lunch eval 관문")

    team >> edge(LIVE, "취향·한마디·별점") >> ui
    ui >> edge(LIVE, "협상 요청") >> api >> edge(LIVE) >> queue >> edge(LIVE) >> worker
    worker >> edge(LIVE, "예상 만족도") >> predictor
    worker >> edge(LLM, "발언") >> nvidia
    worker >> edge(LLM, "추적", style="dashed") >> langfuse
    langfuse >> edge(LLM) >> clickhouse
    scheduler >> edge(LIVE, "오늘 협상") >> queue
    scheduler >> edge(ML, "학습·관문·승격") >> mlflow
    mlflow >> edge(ML) >> minio
    mlflow >> edge(ML, "champion·shadow") >> predictor
    # 영역마다 선 하나로 (영역 테두리에서 나가게)
    worker >> edge(DATA, "프로필·발언·예측·별점", ltail="cluster_실시간: 점심 협상") >> pg
    mlflow >> edge(DATA, "실험·예약 기록", style="dotted", ltail="cluster_MLOps: 예측 모델") >> pg
    langfuse >> edge(DATA, style="dotted", ltail="cluster_LLMOps: 추적·평가") >> pg
    ci >> edge(LLM, "프롬프트 바뀌면", style="dashed") >> nvidia
