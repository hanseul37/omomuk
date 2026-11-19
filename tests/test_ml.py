import math

import pytest
from mlflow import MlflowClient

from server.ml import train as ml_train
from server.ml.features import History
from server.ml.validate import DataCheckError, champion_training_data
from server.predictor.interface import get_predictor
from server.simulate import simulate
from conftest import sim_name
from server.storage.db import connect


@pytest.fixture
def trained(tmp_path, monkeypatch, mlflow_db):
    db = sim_name()
    simulate(db, days=80, team_size=4, seed_=2)
    m = ml_train.train(db, "sim", artifact_dir=tmp_path / "mlruns", report_dir=tmp_path)
    MlflowClient().set_registered_model_alias("lunch-sim", ml_train.CHAMPION, m["version"])  # 승격은 파이프라인 몫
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
    tr, ev = m["data"]["training"], m["data"]["evaluation"]
    assert tr["rows"] == m["train_rows"] and ev["rows"] == m["test_rows"] and tr["to"] < ev["from"]  # 날짜순 분할
    run = MlflowClient().get_run(m["run_id"])
    assert {d.dataset.digest for d in run.inputs.dataset_inputs} == {tr["digest"], ev["digest"]}
    assert tr["digest"] in MlflowClient().get_model_version("lunch-sim", m["version"]).tags["train_data"]


def test_same_data_gives_same_fingerprint(trained, tmp_path):
    db, m = trained
    again = ml_train.train(db, "sim", artifact_dir=tmp_path / "mlruns", report_dir=tmp_path)
    assert again["data"] == m["data"]  # 데이터가 그대로면 지문도 같다: 재학습이 새 데이터를 봤는지 이걸로 안다
    # champion이 학습한 표를 다시 꺼낼 수 있고, 다음 학습의 데이터 검사가 그 표를 기준으로 빈 값 비율을 비교한다
    table = champion_training_data("sim")
    assert len(table) == m["train_rows"] + m["test_rows"] and "satisfaction" in table
    assert MlflowClient().get_run(m["run_id"]).data.tags["data_check_reference"] == "False"  # 첫 모델은 기준 없음
    assert MlflowClient().get_run(again["run_id"]).data.tags["data_check_reference"] == "True"


def test_broken_table_stops_training(trained, tmp_path, monkeypatch):
    db, _ = trained
    real = ml_train.build_dataset

    def broken(conn, source):  # 피처 계산이 고장 나 한 칸이 통째로 비고, 걷는 시간이 음수가 된 상황
        X, y, days, share = real(conn, source)
        return X.assign(u_mean=float("nan"), walk_min=-X["walk_min"]), y, days, share
    monkeypatch.setattr(ml_train, "build_dataset", broken)
    with pytest.raises(DataCheckError, match="u_mean.*walk_min|walk_min.*u_mean"):
        ml_train.train(db, "sim", artifact_dir=tmp_path / "mlruns", report_dir=tmp_path)
    assert len(MlflowClient().search_model_versions("name='lunch-sim'")) == 1  # 새 모델을 만들지 않았다
    assert list(tmp_path.glob("data-check-sim-*.html"))  # 무엇이 걸렸는지 리포트가 남는다


def test_tune_picks_params_without_seeing_test_days(trained, tmp_path, monkeypatch):
    db, m = trained
    seen = []
    real_tune = ml_train.tune_params
    monkeypatch.setattr(ml_train, "tune_params", lambda X, y, days, trials: seen.append(days) or real_tune(X, y, days, trials))
    t = ml_train.train(db, "sim", artifact_dir=tmp_path / "mlruns", tune=5, report_dir=tmp_path)
    assert max(seen[0]) < m["data"]["evaluation"]["from"]  # 튜닝은 평가 구간(관문)을 보지 않는다
    assert t["tune_trials"] == 5 and t["tune_val_mae"] <= t["tune_val_mae_default"]  # 첫 시도가 기본 설정이라 그보다 나쁘지 않다
    assert MlflowClient().get_run(t["run_id"]).data.params["num_leaves"] == str(t["params"]["num_leaves"])


def test_pair_accuracy_compares_order_within_each_person():
    users = ["a", "a", "a", "b", "b"]
    actual = [5, 3, 4, 2, 2]  # b는 별점이 같아 짝이 없다
    assert ml_train.pair_accuracy(users, actual, [4.5, 3.0, 4.0, 1, 5]) == 1.0  # a의 세 짝 모두 순서가 맞음
    assert ml_train.pair_accuracy(users, actual, [4.0, 4.5, 3.0, 1, 5]) == 1 / 3  # (5,4)만 맞음
    assert ml_train.pair_accuracy(users, actual, [4.0, 4.0, 4.0, 1, 5]) == 0.5  # 예측이 같으면 반만
    assert ml_train.pair_accuracy(["a"], [5], [4]) is None


def test_train_logs_order_metrics(trained):
    _, m = trained
    assert 0.5 < m["pair_acc"] <= 1 and 0 <= m["rule_pair_acc"] <= 1  # 가상 팀에서 모델은 순서를 동전 던지기보다 잘 맞힌다


def test_gate_scores_like_serving(monkeypatch):
    import pandas as pd

    class Model:  # 모델은 늘 4.9, 범위 밖이면 잘린다
        def predict(self, X):
            return [4.9, 7.0, 4.9]
    X = pd.DataFrame({"rule_score": [2.0, 3.0, 3.5], "u_n": [0, 12, 10]})
    assert ml_train.served_scores(Model(), X) == [4.9, 5.0, 4.9]  # 기록이 없는 새 사람도 모델 점수
    monkeypatch.setattr(ml_train, "MIN_LABELS", 10)
    # 기준을 올리면 기록이 적은 사람은 협상에서 규칙 점수를 쓰므로 관문도 규칙 점수(2.0)로 채점한다
    assert ml_train.served_scores(Model(), X) == [2.0, 5.0, 4.9]


def test_lgbm_predictor_in_range(trained):
    from server.predictor.lgbm import LGBMPredictor
    db, _ = trained
    conn = connect(db)
    users = [r[0] for r in conn.execute("SELECT id FROM users")]
    rids = [r[0] for r in conn.execute("SELECT restaurant_id FROM team_restaurants WHERE is_active = 1 ORDER BY restaurant_id LIMIT 5")]
    p = LGBMPredictor(conn, "sim")
    scores = p.predict(users, rids, {"date": "2099-01-01", "weekday": "Mon"})
    assert p.version == "lgbm-sim-v1" and len(scores) == len(users) * len(rids)
    assert all(1.0 <= v <= 5.0 for v in scores.values())


def test_ml_falls_back_to_rule_without_real_model(trained, monkeypatch):
    db, _ = trained
    monkeypatch.setenv("LUNCH_PREDICTOR", "ml")
    assert get_predictor(connect(db)).version.startswith("rule")  # lunch-real 모델이 없다
