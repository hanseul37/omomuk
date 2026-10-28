import sqlite3
from datetime import date

import mlflow
import mlflow.lightgbm

from lunch.ml.features import History, eaten_tags, frame, labeled, load_restaurants
from lunch.ml.train import CHAMPION, model_name, tracking_uri
from lunch.predictor.rule_based import RuleBasedPredictor

MIN_LABELS = 10  # 만족도 기록이 이보다 적은 사람은 규칙 기반 점수를 쓴다


class LGBMPredictor:
    """MLflow 레지스트리의 champion 모델로 예상 만족도(1~5)를 계산한다. source별 모델(lunch-sim, lunch-real)."""

    def __init__(self, conn: sqlite3.Connection, source: str = "real"):
        mlflow.set_tracking_uri(tracking_uri())
        name = model_name(source)
        mv = mlflow.MlflowClient().get_model_version_by_alias(name, CHAMPION)
        self.model = mlflow.lightgbm.load_model(f"models:/{name}@{CHAMPION}")
        self.version = f"lgbm-{source}-v{mv.version}"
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
