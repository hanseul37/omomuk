import json

import pytest
from mlflow import MlflowClient
from prefect.testing.utilities import prefect_test_harness

from lunch.ml.train import CHAMPION
from lunch.pipeline import retrain
from lunch.simulate import simulate
from lunch.storage.db import connect


@pytest.fixture(scope="module", autouse=True)
def prefect_server():
    with prefect_test_harness():  # 임시 Prefect 서버 (SQLite)
        yield


@pytest.fixture
def sim_db(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    db = tmp_path / "sim.db"
    simulate(db, days=150, team_size=4, seed_=2)
    return db, tmp_path


def run(db, tmp, **kw):
    # 20일짜리 시뮬레이션은 흔들림이 커서 시스템 관문 허용 오차를 넓힌다 (승격 경로만 본다).
    return retrain(db=str(db), source="sim", gate_days=20, gate_team=4, artifact_dir=str(tmp / "mlruns"),
                   report_dir=str(tmp / "reports"), **({"tolerance": 1.0} | kw))


def champion():
    return MlflowClient().get_model_version_by_alias("lunch-sim", CHAMPION).version


def test_first_run_promotes_then_skips_without_new_data(sim_db):
    db, tmp = sim_db
    first = run(db, tmp)
    assert first["status"] == "promoted", first  # champion이 없으면 규칙 기반과 비교해 이긴다
    assert champion() == first["version"]
    gate = json.loads(MlflowClient().get_model_version("lunch-sim", first["version"]).tags["gate"])
    assert gate["offline"]["passed"] and gate["system"]["passed"]
    assert run(db, tmp)["status"] == "skipped"  # 새 만족도가 없다


def test_worse_challenger_is_rejected(sim_db):
    db, tmp = sim_db
    first = run(db, tmp)
    second = run(db, tmp, min_new=0, margin=10)  # 기준보다 10점 더 좋아야 하는 불가능한 관문
    assert second["status"] == "rejected" and second["offline"]["champion_mae"] is not None
    assert champion() == first["version"]  # champion은 그대로


def test_drift_triggers_retrain_without_new_data(sim_db):
    db, tmp = sim_db
    run(db, tmp)
    conn = connect(db)
    with conn:  # 최근 20일 만족도가 갑자기 바닥 → 감시가 재학습을 요구한다
        conn.execute("UPDATE feedback SET satisfaction = 1 WHERE negotiation_id IN (SELECT id FROM negotiations "
                     "WHERE substr(created_at, 1, 10) >= (SELECT substr(created_at, 1, 10) FROM negotiations "
                     "ORDER BY created_at DESC LIMIT 1 OFFSET 19))")
    conn.close()
    second = run(db, tmp, min_new=10 ** 9)
    assert second["monitor"]["retrain"] and second["status"] != "skipped", second
