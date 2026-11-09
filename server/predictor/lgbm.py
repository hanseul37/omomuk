
from server.ml.features import FeatureBuilder, frame
from server.ml.registry import CHAMPION, alias_version, load_alias  # noqa: F401 (service·shadow가 여기서 가져간다)
from server.ml.train import served_scores
from server.storage.pg import PgConnection as Connection


def load_champion(source: str):
    return load_alias(source, CHAMPION)


class LGBMPredictor:
    """MLflow 레지스트리의 champion 모델로 예상 만족도(1~5)를 계산한다. source별 모델(lunch-sim, lunch-real).
    loaded=(모델, 버전)을 넘기면 레지스트리에서 다시 읽지 않는다 (예측 서버가 모델을 한 번만 읽고 요청마다 쓴다)."""

    def __init__(self, conn: Connection, source: str = "real", loaded=None):
        self.model, self.version = loaded or load_champion(source)
        self.conn, self.source = conn, source
        self.features = FeatureBuilder(conn, source)  # 협상 엔진도 이걸로 예측 당시 피처를 기록한다

    def predict(self, user_ids, restaurant_ids, context):
        out = self.features.rule.predict(user_ids, restaurant_ids, context)
        keys = [(u, r) for u in user_ids for r in restaurant_ids]
        rows = self.features.rows(user_ids, restaurant_ids, context, rule_scores=out)
        if keys:
            out |= dict(zip(keys, served_scores(self.model, frame([rows[k] for k in keys]))))
        return out
