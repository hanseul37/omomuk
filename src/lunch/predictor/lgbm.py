import sqlite3
from datetime import date

import mlflow
import mlflow.lightgbm

from lunch.ml.features import FEATURES, History, eaten_tags, frame, labeled, load_restaurants
from lunch.ml.train import CHAMPION, model_name, tracking_uri
from lunch.predictor.rule_based import RuleBasedPredictor

MIN_LABELS = 10  # 만족도 기록이 이보다 적은 사람은 규칙 기반 점수를 쓴다


def champion_version(source: str) -> str:
    """레지스트리에서 지금 champion 별칭이 가리키는 버전 번호. 없으면 MlflowException."""
    mlflow.set_tracking_uri(tracking_uri())
    return mlflow.MlflowClient().get_model_version_by_alias(model_name(source), CHAMPION).version


def load_champion(source: str):
    """(모델, 버전 문자열). 별칭이 아니라 버전 번호로 읽어서, 읽는 사이 별칭이 바뀌어도 둘이 어긋나지 않는다."""
    v = champion_version(source)
    model = mlflow.lightgbm.load_model(f"models:/{model_name(source)}/{v}")
    # 피처 코드가 바뀌기 전에 학습한 모델은 입력 컬럼이 달라 예측이 깨진다. 불러올 때 거른다.
    if list(model.feature_name_) != FEATURES:
        raise ValueError(f"lunch-{source} v{v}는 지금 피처 코드와 입력이 달라요. 다시 학습하세요 (lunch train).")
    return model, f"lgbm-{source}-v{v}"


class LGBMPredictor:
    """MLflow 레지스트리의 champion 모델로 예상 만족도(1~5)를 계산한다. source별 모델(lunch-sim, lunch-real).
    loaded=(모델, 버전)을 넘기면 레지스트리에서 다시 읽지 않는다 (예측 서버가 모델을 한 번만 읽고 요청마다 쓴다)."""

    def __init__(self, conn: sqlite3.Connection, source: str = "real", loaded=None):
        self.model, self.version = loaded or load_champion(source)
        self.conn, self.source = conn, source
        self.rule = RuleBasedPredictor(conn)
        self.restaurants = load_restaurants(conn)
        self.hist, self.upto = History(), ""

    def _sync(self, as_of: str) -> None:
        """as_of 전날까지의 만족도를 History에 넣는다. 날짜가 앞으로만 가면 새로 생긴 기록만 더한다."""
        if as_of < self.upto:
            self.hist, self.upto = History(), ""
        for r in labeled(self.conn, self.source, before=as_of, since=self.upto):
            self.hist.add(r["user_id"], self.restaurants[r["rid"]], r["satisfaction"], r["day"], eaten_tags(r))
        self.upto = as_of

    def predict(self, user_ids, restaurant_ids, context):
        out = self.rule.predict(user_ids, restaurant_ids, context)
        self._sync(context.get("date") or date.today().isoformat())
        answers = context.get("answers", {})
        keys = [(u, r) for u in user_ids if self.hist.user_count(u) >= MIN_LABELS for r in restaurant_ids]
        if keys:
            rows = [self.hist.row(u, self.restaurants[r], answers.get(u, {}), context, out[(u, r)]) for u, r in keys]
            out |= {k: min(5.0, max(1.0, float(p))) for k, p in zip(keys, self.model.predict(frame(rows)))}
        return out
