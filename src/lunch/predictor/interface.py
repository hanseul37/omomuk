import sqlite3
from typing import Protocol


class Predictor(Protocol):
    version: str

    def predict(self, user_ids: list[str], restaurant_ids: list[str],
                context: dict) -> dict[tuple[str, str], float]: ...


def get_predictor(conn: sqlite3.Connection) -> Predictor:
    # 4단계에서 ML 모델로 교체할 지점. 협상 코드는 이 함수와 Predictor만 안다.
    from lunch.predictor.rule_based import RuleBasedPredictor
    return RuleBasedPredictor(conn)
