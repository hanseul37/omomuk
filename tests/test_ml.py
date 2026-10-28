import math

import pytest
from mlflow import MlflowClient

from lunch.ml import train as ml_train
from lunch.ml.features import History
from lunch.predictor.interface import get_predictor
from lunch.simulate import simulate
from lunch.storage.db import connect


@pytest.fixture
def trained(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    db = tmp_path / "sim.db"
    simulate(db, days=80, team_size=4, seed_=2)
    m = ml_train.train(db, "sim", artifact_dir=tmp_path / "mlruns")
    if not m["promoted"]:  # 작은 데이터라 규칙 기반을 못 이길 수도 있다. 예측기 테스트를 위해 강제로 지정
        MlflowClient().set_registered_model_alias("lunch-sim", ml_train.CHAMPION, m["version"])
    return db, m


def test_history_uses_only_past():
    h = History()
    r = {"id": "r1", "category": "한식", "walk_min": 3, "tags": ["국물"]}
    assert math.isnan(h.row("u", r, {}, {"date": "2026-01-02"}, 3.0)["ur_mean"])
    h.add("u", r, 5, "2026-01-01")
    row = h.row("u", r, {}, {"date": "2026-01-03"}, 3.0)
    assert row["ur_mean"] == 5 and row["ur_n"] == 1 and row["days_since"] == 2 and row["tag_국물"] == 1


def test_train_logs_metrics_and_registers(trained):
    _, m = trained
    assert int(m["version"]) == 1 and m["test_rows"] > 0
    assert {"mae", "rule_mae", "mean_mae"} <= set(m) and m["importance"]


def test_lgbm_predictor_in_range(trained):
    from lunch.predictor.lgbm import LGBMPredictor
    db, _ = trained
    conn = connect(db)
    users = [r[0] for r in conn.execute("SELECT id FROM users")]
    rids = [r[0] for r in conn.execute("SELECT id FROM restaurants WHERE is_active = 1 LIMIT 5")]
    p = LGBMPredictor(conn, "sim")
    scores = p.predict(users, rids, {"date": "2099-01-01", "weekday": "Mon"})
    assert p.version == "lgbm-sim-v1" and len(scores) == len(users) * len(rids)
    assert all(1.0 <= v <= 5.0 for v in scores.values())


def test_ml_falls_back_to_rule_without_real_model(trained, monkeypatch):
    db, _ = trained
    monkeypatch.setenv("LUNCH_PREDICTOR", "ml")
    assert get_predictor(connect(db)).version.startswith("rule")  # lunch-real 모델이 없다
