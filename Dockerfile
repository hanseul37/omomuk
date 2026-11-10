# 앱 이미지 하나: api, worker, predictor, scheduler, mlflow, prefect-server가 실행 명령만 다르게 쓴다. 화면은 web/Dockerfile.
FROM python:3.13-slim

# LightGBM이 OpenMP(libgomp)를 쓴다. postgresql-client는 DB 백업(pg_dump·pg_restore, 서버와 같은 17)
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 curl postgresql-client-17     && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /uvx /bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 \
    MLFLOW_DISABLE_AGENT_HINT=1 PREFECT_SERVER_ANALYTICS_ENABLED=false PATH="/app/.venv/bin:$PATH"

# 의존성 먼저 (코드만 바뀌면 이 층은 캐시를 쓴다)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY server ./server
COPY prompts ./prompts
# 식당은 팀을 만들 때 카카오에서 가져온다 (data/restaurants.json은 저장소에 없고 이미지에도 넣지 않는다)
RUN uv sync --locked --no-dev

EXPOSE 8700 8600 5000 4200
