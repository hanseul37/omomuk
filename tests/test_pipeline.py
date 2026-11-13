import json

import pytest
from mlflow import MlflowClient
from prefect.testing.utilities import prefect_test_harness

from server.ml.train import CHAMPION
from server.pipeline import retrain
from server.simulate import simulate
from conftest import sim_name
from server.storage.db import connect


@pytest.fixture(scope="module", autouse=True)
def prefect_server():
    with prefect_test_harness():  # 임시 Prefect 서버 (SQLite)
        yield


@pytest.fixture
def sim_db(tmp_path, monkeypatch, mlflow_db):
    db = sim_name()
    simulate(db, days=150, team_size=4, seed_=2)
    return db, tmp_path


def run(db, tmp, **kw):
    # 20일짜리 시뮬레이션은 흔들림이 커서 시스템 관문 허용 오차를 넓힌다 (승격 경로만 본다).
    return retrain(db=str(db), source="sim", gate_days=20, gate_team=4, artifact_dir=str(tmp / "mlruns"),
                   report_dir=str(tmp / "reports"), **({"tolerance": 1.0} | kw))


def champion():
    return MlflowClient().get_model_version_by_alias("lunch-sim", CHAMPION).version


def test_too_few_ratings_skips_instead_of_failing(database, mlflow_db, tmp_path):
    from server.storage.db import seed
    conn = connect()
    seed(conn)
    conn.close()
    r = retrain(db=database, source="real", artifact_dir=str(tmp_path / "mlruns"), report_dir=str(tmp_path / "reports"))
    assert r["status"] == "skipped" and r["labels"] == 0  # 실사용 초기: 매일 밤 실패 알림 대신 건너뜀


def test_first_run_promotes_then_skips_without_new_data(sim_db):
    db, tmp = sim_db
    first = run(db, tmp)
    assert first["status"] == "promoted", first  # champion이 없으면 규칙 기반과 비교해 이긴다
    assert champion() == first["version"]
    gate = json.loads(MlflowClient().get_model_version("lunch-sim", first["version"]).tags["gate"])
    assert gate["offline"]["passed"] and gate["system"]["passed"]
    # 새 만족도가 없다. 작은 가상 팀은 감시가 가끔 잘못 울리는데, 그때도 재학습하지 않고 새 데이터를 기다린다
    assert run(db, tmp)["status"] in ("skipped", "waiting")


def test_worse_challenger_is_rejected(sim_db):
    db, tmp = sim_db
    first = run(db, tmp)
    # 기준보다 10점 더 좋아야 하는 불가능한 관문 (드리프트 대기와 상관없이 오프라인 관문만 본다)
    second = run(db, tmp, min_new=0, margin=10, drift_aware=False)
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
    # 바뀐 뒤 별점이 아직 적다 → 재학습하지 않고 새 분포 데이터를 모은다 (시작일은 레지스트리 태그에)
    assert second["monitor"]["retrain"] and second["status"] == "waiting" and second["drift_since"], second
    third = run(db, tmp, min_new=10 ** 9, drift_min=10)  # 충분히 쌓였다 → 바뀐 뒤 구간 안에서 학습·채점
    assert third["status"] in ("shadow", "rejected") and third["drift_since"] == second["drift_since"], third
    assert "drift_since" not in MlflowClient().get_registered_model("lunch-sim").tags  # 한 번 시도하면 평소 흐름으로


def test_challenger_goes_to_shadow_then_wins_on_real_ratings(sim_db):
    from server.pipeline import shadow_review
    db, tmp = sim_db
    first = run(db, tmp)
    second = run(db, tmp, min_new=0, margin=-10, drift_aware=False)  # 관문은 무조건 통과
    assert second["status"] == "shadow" and champion() == first["version"]  # champion은 아직 그대로
    v = second["version"]
    third = run(db, tmp, min_new=0, margin=-10, drift_aware=False)  # 판정 전에는 새 모델로 덮지 않는다
    assert third["status"] == "skipped" and str(third["shadow_review"]["version"]) == str(v), third
    conn = connect(db)
    with conn:  # shadow가 실제 별점을 정확히 맞혔다고 치고 기록한다
        conn.execute(
            "INSERT INTO predictions (negotiation_id, user_id, restaurant_id, predicted_score, model_version, role) "
            "SELECT f.negotiation_id, f.user_id, n.result_restaurant_id, f.satisfaction, ?, 'shadow' FROM feedback f "
            "JOIN negotiations n ON n.id = f.negotiation_id", (f"lgbm-sim-v{v}",))
    conn.close()
    review = shadow_review(db, "sim", min_labels=5)
    assert review["status"] == "promoted" and champion() == v
    assert shadow_review(db, "sim")["status"] == "none"  # shadow 별칭은 내려갔다
