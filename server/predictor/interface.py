import os
import sys
from typing import Protocol
from server.storage.pg import PgConnection as Connection


class Predictor(Protocol):
    version: str

    def predict(self, user_ids: list[str], restaurant_ids: list[str],
                context: dict) -> dict[tuple[str, str], float]: ...


def get_predictor(conn: Connection) -> Predictor:
    # 협상 코드는 이 함수와 Predictor만 안다. 실제 협상은 실제 데이터로 학습한 모델(lunch-real)만 쓴다.
    kind = os.environ.get("LUNCH_PREDICTOR", "rule")
    if kind == "remote":  # 5단계: 예측 서비스(lunch serve)에 묻는다
        from server.predictor.remote import RemotePredictor
        url = os.environ.get("LUNCH_PREDICTOR_URL", "http://127.0.0.1:8600")
        try:
            return RemotePredictor(conn, url)
        except Exception as e:
            print(f"예측 서비스({url})에 연결하지 못해 규칙 기반으로 대신해요: {e}", file=sys.stderr)
    if kind == "ml":
        from server.predictor.shadow import with_shadow
        try:
            return with_shadow(conn, "real")
        except Exception as e:  # 모델이 없거나 못 읽어도 점심 협상은 돌아야 한다
            print(f"ML 예측기를 못 불러와 규칙 기반으로 대신해요: {e}", file=sys.stderr)
    from server.predictor.rule_based import RuleBasedPredictor
    return RuleBasedPredictor(conn)
