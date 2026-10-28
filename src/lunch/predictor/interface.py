import os
import sqlite3
import sys
from typing import Protocol


class Predictor(Protocol):
    version: str

    def predict(self, user_ids: list[str], restaurant_ids: list[str],
                context: dict) -> dict[tuple[str, str], float]: ...


def get_predictor(conn: sqlite3.Connection) -> Predictor:
    # 협상 코드는 이 함수와 Predictor만 안다. 실제 협상은 실제 데이터로 학습한 모델(lunch-real)만 쓴다.
    if os.environ.get("LUNCH_PREDICTOR", "rule") == "ml":
        from lunch.predictor.lgbm import LGBMPredictor
        try:
            return LGBMPredictor(conn, "real")
        except Exception as e:  # 모델이 없거나 못 읽어도 점심 협상은 돌아야 한다
            print(f"ML 예측기를 못 불러와 규칙 기반으로 대신해요: {e}", file=sys.stderr)
    from lunch.predictor.rule_based import RuleBasedPredictor
    return RuleBasedPredictor(conn)
