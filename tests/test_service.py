import httpx
import pytest
from fastapi.testclient import TestClient
from mlflow import MlflowClient

from lunch.ml import train as ml_train
from lunch.predictor.interface import get_predictor
from lunch.predictor.remote import RemotePredictor
from lunch.service import create_app
from lunch.simulate import simulate
from lunch.storage.db import connect


@pytest.fixture
def two_models(tmp_path, monkeypatch):
    """서로 다른 가상 데이터로 lunch-sim v1, v2를 등록한다. 서비스 DB는 첫 번째 시뮬레이션."""
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    dbs = [tmp_path / "a.db", tmp_path / "b.db"]
    versions = []
    for db, seed in zip(dbs, (2, 5)):
        simulate(db, days=80, team_size=4, seed_=seed)
        versions.append(ml_train.train(db, "sim", artifact_dir=tmp_path / "mlruns")["version"])
    monkeypatch.setenv("LUNCH_DB_PATH", str(dbs[0]))
    return dbs[0], versions


def ask(client, db):
    conn = connect(db)
    users = [r[0] for r in conn.execute("SELECT id FROM users")]
    rids = [r[0] for r in conn.execute("SELECT id FROM restaurants WHERE is_active = 1 LIMIT 4")]
    conn.close()
    resp = client.post("/predict", json={"user_ids": users, "restaurant_ids": rids,
                                         "context": {"date": "2099-01-01", "weekday": "Mon"}})
    assert resp.status_code == 200
    return resp.json()


def test_switching_champion_changes_predictions_without_restart(two_models):
    db, (v1, v2) = two_models
    registry = MlflowClient()
    registry.set_registered_model_alias("lunch-sim", ml_train.CHAMPION, v1)
    client = TestClient(create_app("sim", check_every=0))
    first = ask(client, db)
    assert first["model_version"] == f"lgbm-sim-v{v1}"
    registry.set_registered_model_alias("lunch-sim", ml_train.CHAMPION, v2)  # 레지스트리에서만 바꾼다
    second = ask(client, db)
    assert second["model_version"] == f"lgbm-sim-v{v2}"
    assert [p["score"] for p in first["predictions"]] != [p["score"] for p in second["predictions"]]


def test_rule_when_no_champion(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    db = tmp_path / "a.db"
    simulate(db, days=5, team_size=3, seed_=1)
    monkeypatch.setenv("LUNCH_DB_PATH", str(db))
    client = TestClient(create_app("real", check_every=0))
    assert client.get("/health").json()["model_version"].startswith("rule")
    assert all(1 <= p["score"] <= 5 for p in ask(client, db)["predictions"])


def test_remote_predictor_uses_service_and_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    db = tmp_path / "a.db"
    simulate(db, days=5, team_size=3, seed_=1)
    monkeypatch.setenv("LUNCH_DB_PATH", str(db))
    conn = connect(db)
    users = [r[0] for r in conn.execute("SELECT id FROM users")]
    rids = [r[0] for r in conn.execute("SELECT id FROM restaurants WHERE is_active = 1 LIMIT 3")]
    remote = RemotePredictor(conn, "http://test", client=TestClient(create_app("real", check_every=0)))
    scores = remote.predict(users, rids, {})
    assert len(scores) == len(users) * len(rids) and remote.version.startswith("rule")

    def down(request):
        raise httpx.ConnectError("down")
    remote.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(down))
    assert remote.predict(users, rids, {}) == remote.rule.predict(users, rids, {})  # 서버가 죽어도 협상은 돈다

    monkeypatch.setenv("LUNCH_PREDICTOR", "remote")
    monkeypatch.setenv("LUNCH_PREDICTOR_URL", "http://127.0.0.1:1")  # 아무도 듣지 않는 포트
    assert get_predictor(conn).version.startswith("rule")


def test_incompatible_champion_is_rejected(two_models):
    import lightgbm as lgb
    import mlflow
    import mlflow.lightgbm
    import pandas as pd
    db, (v1, _) = two_models
    registry = MlflowClient()
    registry.set_registered_model_alias("lunch-sim", ml_train.CHAMPION, v1)
    client = TestClient(create_app("sim", check_every=0))
    assert ask(client, db)["model_version"] == f"lgbm-sim-v{v1}"
    old = lgb.LGBMRegressor(n_estimators=2, verbose=-1).fit(pd.DataFrame({"a": range(20)}), list(range(20)))
    exp = mlflow.get_experiment_by_name(ml_train.EXPERIMENT).experiment_id  # 아티팩트를 tmp에 둔다
    with mlflow.start_run(experiment_id=exp):  # 예전 피처로 학습한 모델이 champion이 된 상황
        bad = mlflow.lightgbm.log_model(old, name="model", registered_model_name="lunch-sim").registered_model_version
    registry.set_registered_model_alias("lunch-sim", ml_train.CHAMPION, bad)
    assert ask(client, db)["model_version"] == f"lgbm-sim-v{v1}"  # 깨지지 않고 이전 모델로 답한다


def test_shadow_scores_returned_and_passed_through_remote(two_models):
    db, (v1, v2) = two_models
    registry = MlflowClient()
    registry.set_registered_model_alias("lunch-sim", ml_train.CHAMPION, v1)
    client = TestClient(create_app("sim", check_every=0))
    assert ask(client, db)["shadow"] is None  # shadow 별칭이 없으면 champion만
    registry.set_registered_model_alias("lunch-sim", "shadow", v2)
    out = ask(client, db)
    assert out["model_version"] == f"lgbm-sim-v{v1}" and out["shadow"]["model_version"] == f"lgbm-sim-v{v2}"
    conn = connect(db)
    remote = RemotePredictor(conn, "http://test", client=client)
    users = [r[0] for r in conn.execute("SELECT id FROM users")]
    rids = [r[0] for r in conn.execute("SELECT id FROM restaurants WHERE is_active = 1 LIMIT 2")]
    remote.predict(users, rids, {"date": "2099-01-01"})
    assert remote.last_shadow[0] == f"lgbm-sim-v{v2}" and len(remote.last_shadow[1]) == len(users) * len(rids)
    registry.delete_registered_model_alias("lunch-sim", "shadow")
    assert ask(client, db)["shadow"] is None  # 별칭을 내리면 바로 shadow 점수도 멈춘다
