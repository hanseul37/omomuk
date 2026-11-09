import json

import pytest

from server.ml.features import FEATURE_VERSION, FEATURES, load_row
from server.ml.train import build_dataset
from server.monitor import feature_skew
from server.simulate import simulate
from conftest import sim_name
from server.storage.db import connect, drop_database, recreate_database


@pytest.fixture(scope="module")
def sim_db():
    db = sim_name()
    simulate(db, days=40, team_size=4, seed_=7)
    yield db
    drop_database(db)


def test_every_prediction_keeps_its_features(sim_db):
    conn = connect(sim_db)
    rows = conn.execute("SELECT features, feature_version, role FROM predictions").fetchall()
    assert rows and all(r["features"] and r["feature_version"] == FEATURE_VERSION and r["role"] == "serve" for r in rows)
    assert set(load_row(rows[0]["features"])) == set(FEATURES)


def test_training_uses_logged_features(sim_db):
    conn = connect(sim_db)
    X, y, _, logged_share = build_dataset(conn, "sim")
    assert len(y) > 0 and logged_share == 1.0  # 다시 계산하지 않고 예측할 때 본 값으로 학습한다


def test_skew_found_when_restaurant_changes(sim_db):
    copy = sim_name()  # 원본을 복사해서 고친다 (다른 테스트가 원본을 같이 쓴다)
    conn = connect(recreate_database(copy, template=sim_db))
    assert feature_skew(conn, "sim")["skew_rate"] == 0.0  # 그대로면 다시 계산해도 같다
    rid = conn.execute("SELECT result_restaurant_id FROM negotiations ORDER BY id DESC").fetchone()[0]
    with conn:  # 예측 뒤에 누가 식당 태그를 고쳤다
        conn.execute("UPDATE restaurants SET tags = ? WHERE id = ?", (json.dumps(["국물", "해장"]), rid))
    skew = feature_skew(conn, "sim")
    assert skew["skew_rate"] > 0 and any(f.startswith("tag_") for f in skew["features"]), skew
