
import mlflow
import mlflow.lightgbm

from lunch.ml.features import FEATURES, FeatureBuilder, frame
from lunch.ml.train import CHAMPION, model_name, tracking_uri
from lunch.storage.pg import PgConnection as Connection

MIN_LABELS = 10  # 만족도 기록이 이보다 적은 사람은 규칙 기반 점수를 쓴다


def alias_version(source: str, alias: str) -> str:
    """레지스트리에서 별칭(champion, shadow)이 가리키는 버전 번호. 없으면 MlflowException."""
    mlflow.set_tracking_uri(tracking_uri())
    return mlflow.MlflowClient().get_model_version_by_alias(model_name(source), alias).version


def champion_version(source: str) -> str:
    return alias_version(source, CHAMPION)


def load_champion(source: str):
    return load_alias(source, CHAMPION)


def load_alias(source: str, alias: str):
    """(모델, 버전 문자열). 별칭이 아니라 버전 번호로 읽어서, 읽는 사이 별칭이 바뀌어도 둘이 어긋나지 않는다."""
    v = alias_version(source, alias)
    model = mlflow.lightgbm.load_model(f"models:/{model_name(source)}/{v}")
    # 피처 코드가 바뀌기 전에 학습한 모델은 입력 컬럼이 달라 예측이 깨진다. 불러올 때 거른다.
    if list(model.feature_name_) != FEATURES:
        raise ValueError(f"lunch-{source} v{v}는 지금 피처 코드와 입력이 달라요. 다시 학습하세요 (lunch train).")
    return model, f"lgbm-{source}-v{v}"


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
        keys = [k for k in keys if self.features.hist.user_count(k[0]) >= MIN_LABELS]
        if keys:
            out |= {k: min(5.0, max(1.0, float(p))) for k, p in zip(keys, self.model.predict(frame([rows[k] for k in keys])))}
        return out
