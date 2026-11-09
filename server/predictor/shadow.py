"""shadow 배포: 협상은 champion 점수로 하고, shadow 모델 점수는 같은 요청에 대해 계산해서 기록만 한다.
실제 별점이 쌓이면 재학습 파이프라인(shadow_review)이 둘 중 누가 더 맞혔는지 보고 승격하거나 내린다."""
import sys

from server.ml.registry import SHADOW
from server.predictor.lgbm import LGBMPredictor, load_alias


class ShadowPredictor:
    def __init__(self, serving, shadow):
        self.serving, self.shadow = serving, shadow
        self.features = getattr(serving, "features", None)  # 협상 엔진이 예측 당시 피처를 기록할 때 같이 쓴다
        self.last_shadow = None

    @property
    def version(self) -> str:
        return self.serving.version

    def predict(self, user_ids, restaurant_ids, context):
        out = self.serving.predict(user_ids, restaurant_ids, context)
        try:
            self.last_shadow = (self.shadow.version, self.shadow.predict(user_ids, restaurant_ids, context))
        except Exception as e:  # shadow가 실패해도 협상은 champion으로 계속한다
            print(f"shadow 예측 실패, 기록하지 않아요: {e}", file=sys.stderr)
            self.last_shadow = None
        return out


def with_shadow(conn, source: str, champion=None):
    """champion 예측기에, 레지스트리에 shadow 별칭이 있으면 그 모델을 붙인다."""
    serving = LGBMPredictor(conn, source, loaded=champion)
    try:
        return ShadowPredictor(serving, LGBMPredictor(conn, source, loaded=load_alias(source, SHADOW)))
    except Exception:  # shadow가 없거나 지금 피처와 안 맞으면 champion만
        return serving
