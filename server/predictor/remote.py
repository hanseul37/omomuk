import sys

import httpx

from server.predictor.rule_based import RuleBasedPredictor
from server.storage.pg import PgConnection as Connection


class RemotePredictor:
    """예측 서비스(lunch serve)에 HTTP로 묻는다. 서버가 응답하지 않으면 규칙 기반으로 대신한다 (점심 협상은 돌아야 한다)."""

    def __init__(self, conn: Connection, url: str, client: httpx.Client | None = None):
        self.client = client or httpx.Client(base_url=url, timeout=10)
        self.rule = RuleBasedPredictor(conn)
        resp = self.client.get("/health")
        resp.raise_for_status()
        self.version = resp.json()["model_version"]
        self.last_shadow = None

    def predict(self, user_ids, restaurant_ids, context):
        try:
            resp = self.client.post("/predict", json={"user_ids": list(user_ids),
                                                      "restaurant_ids": list(restaurant_ids), "context": context})
            resp.raise_for_status()
        except httpx.HTTPError as e:
            print(f"예측 서비스 오류, 규칙 기반으로 대신해요: {e}", file=sys.stderr)
            self.version, self.last_shadow = self.rule.version, None
            return self.rule.predict(user_ids, restaurant_ids, context)
        data = resp.json()
        self.version = data["model_version"]
        sh = data.get("shadow")
        self.last_shadow = (sh["model_version"], {(p["user_id"], p["restaurant_id"]): p["score"]
                                                  for p in sh["predictions"]}) if sh else None
        return {(p["user_id"], p["restaurant_id"]): p["score"] for p in data["predictions"]}
