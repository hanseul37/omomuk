"""5단계 예측 서비스: predict()를 HTTP로 제공한다. 실행: uv run --env-file .env lunch serve

MLflow 레지스트리의 champion 별칭을 주기적으로 확인해서, 별칭이 다른 버전을 가리키면 새 모델을 읽는다.
그래서 레지스트리에서 champion만 바꾸면 협상 코드·서버 재시작 없이 예측이 바뀐다.
"""
import os
import sys
import threading
import time

from fastapi import FastAPI
from pydantic import BaseModel

from server.ml.registry import CHAMPION, SHADOW
from server.predictor.rule_based import RuleBasedPredictor
from server.storage.db import connect, init_db


class PredictIn(BaseModel):
    user_ids: list[str]
    restaurant_ids: list[str]
    context: dict = {}


class Score(BaseModel):
    user_id: str
    restaurant_id: str
    score: float


class ShadowOut(BaseModel):
    model_version: str
    predictions: list[Score]


class PredictOut(BaseModel):
    model_version: str
    predictions: list[Score]
    shadow: ShadowOut | None = None  # shadow 모델이 있으면 같은 요청의 점수 (협상엔 쓰지 않음)


class ModelHolder:
    """별칭(champion, shadow) 모델을 한 번 읽어 두고, check_every초마다 별칭이 바뀌었는지 본다. 없으면 None."""

    def __init__(self, source: str, check_every: float, alias: str = CHAMPION):
        self.source, self.check_every, self.alias = source, check_every, alias
        self.loaded, self.version, self.rejected, self.checked = None, None, None, -float("inf")
        self.lock = threading.Lock()

    def get(self):
        from server.predictor.lgbm import alias_version, load_alias
        with self.lock:
            if time.monotonic() - self.checked >= self.check_every:
                self.checked = time.monotonic()
                v = None
                try:
                    v = alias_version(self.source, self.alias)
                    if v not in (self.version, self.rejected):
                        self.loaded = load_alias(self.source, self.alias)
                        self.version = v
                        print(f"{self.alias} 모델 lunch-{self.source} v{v} 로드", file=sys.stderr)
                except Exception as e:  # 레지스트리를 못 읽거나 쓸 수 없는 모델이면 이전 모델(없으면 규칙 기반)로 계속 답한다
                    if v is None and self.alias != CHAMPION:  # shadow 별칭이 내려갔으면 더는 shadow 점수를 내지 않는다
                        self.loaded, self.version = None, None
                        return None
                    self.rejected = v  # 같은 버전을 매번 다시 읽지 않는다
                    kept = f"lunch-{self.source} v{self.version}" if self.loaded else "규칙 기반"
                    print(f"새 champion을 쓰지 않고 {kept}(으)로 답해요: {e}", file=sys.stderr)
            return self.loaded


def create_app(source: str | None = None, check_every: float | None = None) -> FastAPI:
    source = source or os.environ.get("LUNCH_MODEL_SOURCE", "real")
    every = float(os.environ.get("LUNCH_MODEL_CHECK_SEC", "30")) if check_every is None else check_every
    holder, shadow_holder = ModelHolder(source, every), ModelHolder(source, every, alias=SHADOW)
    app = FastAPI(title="lunch predictor")

    def predictor(conn):
        from server.predictor.lgbm import LGBMPredictor
        loaded = holder.get()
        # 요청마다 DB를 새로 연다 (연결 하나를 여러 스레드가 같이 쓰지 않게). 프로필·메뉴판·만족도도 최신으로 읽힌다.
        return LGBMPredictor(conn, source, loaded=loaded) if loaded else RuleBasedPredictor(conn)

    @app.get("/health")
    def health():
        conn = connect()
        try:
            return {"status": "ok", "source": source, "model_version": predictor(conn).version}
        finally:
            conn.close()

    @app.post("/predict", response_model=PredictOut)
    def predict(req: PredictIn):
        conn = connect()
        try:
            init_db(conn)
            p = predictor(conn)
            scores = p.predict(req.user_ids, req.restaurant_ids, req.context)
            shadow = None
            if (sh := shadow_holder.get()) and holder.get():  # champion이 있을 때만 비교 의미가 있다
                from server.predictor.lgbm import LGBMPredictor
                sp = LGBMPredictor(conn, source, loaded=sh)
                shadow = ShadowOut(model_version=sp.version, predictions=[
                    Score(user_id=u, restaurant_id=r, score=s)
                    for (u, r), s in sp.predict(req.user_ids, req.restaurant_ids, req.context).items()])
        finally:
            conn.close()
        return PredictOut(model_version=p.version, shadow=shadow, predictions=[
            Score(user_id=u, restaurant_id=r, score=s) for (u, r), s in scores.items()])

    return app
