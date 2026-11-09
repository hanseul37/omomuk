"""모델 레지스트리(MLflow): 별칭(champion·shadow), 버전 태그, 버전 이름은 여기서만 다룬다.
함수마다 주소를 직접 맞춰서, 앞 단계가 전역 주소를 정해 줬는지에 기대지 않는다.

  모델 이름   lunch-{source}           (lunch-real, lunch-sim)
  버전 이름   lgbm-{source}-v{n}       predictions.model_version에 남는 값
  별칭       champion(협상에 씀), shadow(나란히 기록만)
  버전 태그   labels, train_data, gate, shadow_review, previous_champion, rolled_back
  모델 태그   drift_since (드리프트 뒤 재학습을 기다리는 중)
"""
import os
from datetime import datetime, timezone

import mlflow
import mlflow.lightgbm
from mlflow import MlflowClient

CHAMPION, SHADOW = "champion", "shadow"


def model_name(source: str) -> str:
    """실제 팀 모델 이름은 앱이 보는 DB(DATABASE_URL)를 따른다: lunch → lunch-real, lunch_demo → lunch-real-demo.
    데모 데이터로 학습한 모델이 운영(lunch)으로 바꾼 뒤에도 champion으로 남지 않게 한다."""
    from server.storage.db import db_name
    if source == "real" and (db := db_name()) != "lunch":
        return f"lunch-real-{db.removeprefix('lunch_')}"
    return f"lunch-{source}"


def tracking_uri() -> str:
    return os.environ.get("MLFLOW_TRACKING_URI") or "http://localhost:5050"  # docker compose의 mlflow


def client() -> MlflowClient:
    mlflow.set_tracking_uri(tracking_uri())
    return MlflowClient()


def version_name(source: str, version) -> str:
    return f"lgbm-{model_name(source).removeprefix('lunch-')}-v{version}"  # lgbm-real-v3, 데모는 lgbm-real-demo-v3


def version_number(name: str) -> str:
    return name.rsplit("v", 1)[1]


def alias_version(source: str, alias: str) -> str:
    """별칭이 가리키는 버전 번호. 없으면 MlflowException."""
    return str(client().get_model_version_by_alias(model_name(source), alias).version)


def has_alias(source: str, alias: str) -> bool:
    try:
        alias_version(source, alias)
        return True
    except Exception:
        return False


def load(source: str, version) -> tuple[object, str]:
    """(모델, 버전 이름). 피처 코드가 바뀌기 전에 학습한 모델은 입력 컬럼이 달라 예측이 깨지므로 여기서 거른다."""
    from server.ml.features import FEATURES
    client()
    model = mlflow.lightgbm.load_model(f"models:/{model_name(source)}/{version}")
    if list(model.feature_name_) != FEATURES:
        raise ValueError(f"lunch-{source} v{version}는 지금 피처 코드와 입력이 달라요. 다시 학습하세요 (lunch train).")
    return model, version_name(source, version)


def load_alias(source: str, alias: str):
    """별칭이 아니라 버전 번호로 읽어서, 읽는 사이 별칭이 바뀌어도 모델과 이름이 어긋나지 않는다."""
    return load(source, alias_version(source, alias))


def version_tags(source: str, version) -> dict:
    return client().get_model_version(model_name(source), str(version)).tags


def tag(source: str, version, key: str, value: str) -> None:
    client().set_model_version_tag(model_name(source), str(version), key, value)


def set_alias(source: str, alias: str, version) -> None:
    client().set_registered_model_alias(model_name(source), alias, str(version))


def drop_alias(source: str, alias: str) -> None:
    client().delete_registered_model_alias(model_name(source), alias)


def promote_champion(source: str, version) -> None:
    """champion을 바꾸면서 직전 champion을 새 버전 태그(previous_champion)에 남긴다. 롤백이 이걸 따라간다."""
    version = str(version)
    previous = alias_version(source, CHAMPION) if has_alias(source, CHAMPION) else None
    if previous and previous != version:
        tag(source, version, "previous_champion", previous)
    set_alias(source, CHAMPION, version)


def rollback(source: str, to: str | None = None) -> tuple[str, str]:
    """champion을 직전 champion(또는 to 버전)으로 되돌리고 (지금 버전, 바뀐 버전)을 돌려준다.
    예측 서비스는 30초 안에 바뀐 별칭을 읽는다."""
    if not has_alias(source, CHAMPION):
        raise ValueError(f"{model_name(source)}에 champion이 없어요")
    version = alias_version(source, CHAMPION)
    target = to or version_tags(source, version).get("previous_champion")
    if not target:
        raise ValueError(f"v{version} 앞의 champion 기록이 없어요. --to로 버전을 지정해 주세요")
    if target == version:
        raise ValueError(f"v{target}가 이미 champion이에요")
    try:
        version_tags(source, target)
    except Exception:
        raise ValueError(f"{model_name(source)} v{target}가 없어요")
    tag(source, version, "rolled_back", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    set_alias(source, CHAMPION, target)
    return version, target


def drift_since(source: str) -> str | None:
    """감지된 드리프트의 시작일. 재학습을 기다리는 동안 레지스트리 모델 태그에 남긴다 (파이프라인은 실행마다 상태가 없다)."""
    try:
        return client().get_registered_model(model_name(source)).tags.get("drift_since")
    except Exception:
        return None


def set_drift_since(source: str, day: str | None) -> None:
    c = client()
    if day:
        c.set_registered_model_tag(model_name(source), "drift_since", day)
    else:
        c.delete_registered_model_tag(model_name(source), "drift_since")
