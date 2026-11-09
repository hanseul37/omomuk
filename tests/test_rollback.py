import mlflow
import pytest
from mlflow import MlflowClient

from server.ml.train import CHAMPION
from server.ml.registry import model_name
from server.pipeline import promote_champion, rollback

NAME = lambda: model_name("real")  # 테스트 DB 이름에 따라 정해진다 (registry.model_name)


def test_rollback_follows_previous_champion(mlflow_db):
    mlflow.set_tracking_uri(mlflow_db)  # rollback이 전역 주소를 바꾸므로 테스트마다 새 DB로
    client = MlflowClient()
    client.create_registered_model(NAME())
    for _ in range(3):
        client.create_model_version(NAME(), source="file:///none")
    champion = lambda: str(client.get_model_version_by_alias(NAME(), CHAMPION).version)
    for v in ("1", "2", "3"):
        promote_champion("real", v)
    assert rollback("real") == ("3", "2") and champion() == "2"
    assert client.get_model_version(NAME(), "3").tags["rolled_back"]
    assert rollback("real", to="3") == ("2", "3")  # 고쳐졌으면 버전을 지정해 다시 올린다
    with pytest.raises(ValueError):
        rollback("real", to="9")  # 없는 버전이면 champion을 건드리지 않는다
    assert champion() == "3"


def test_rollback_without_previous_needs_explicit_version(mlflow_db):
    mlflow.set_tracking_uri(mlflow_db)  # rollback이 전역 주소를 바꾸므로 테스트마다 새 DB로
    client = MlflowClient()
    client.create_registered_model(NAME())
    client.create_model_version(NAME(), source="file:///none")
    promote_champion("real", "1")
    promote_champion("real", "1")  # 같은 버전을 다시 올려도 자기 자신을 직전으로 남기지 않는다
    with pytest.raises(ValueError):
        rollback("real")
    assert "rolled_back" not in client.get_model_version(NAME(), "1").tags


def test_demo_db_model_is_kept_apart_from_production(monkeypatch):
    from server.ml.registry import model_name
    monkeypatch.setenv("DATABASE_URL", "postgresql://lunch:x@h:5432/lunch")
    assert model_name("real") == "lunch-real"
    monkeypatch.setenv("DATABASE_URL", "postgresql://lunch:x@h:5432/lunch_demo")
    assert model_name("real") == "lunch-real-demo"  # 운영(lunch)으로 바꾸면 데모 모델은 보이지 않는다
    assert model_name("sim") == "lunch-sim"
