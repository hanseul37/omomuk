import pytest

from lunch.monitor import check
from lunch.simulate import simulate
from conftest import sim_name
from lunch.storage.db import connect, drop_database


@pytest.fixture(scope="module")
def sim_db():
    db = sim_name()
    simulate(db, days=80, team_size=4, seed_=5)
    yield db
    drop_database(db)


def test_no_drift_on_steady_data(sim_db, tmp_path):
    r = check(sim_db, current_days=15, reference_days=40, report_dir=tmp_path, log=False)
    assert r["status"] == "checked" and not r["retrain"], r
    assert (tmp_path / f"drift-sim-{r['as_of']}.html").exists()


def test_detects_satisfaction_drop(sim_db, tmp_path):
    conn = connect(sim_db)
    with conn:  # 최근 15일 동안 갑자기 모두 불만족 → 예측 오차가 커진다
        conn.execute("UPDATE feedback SET satisfaction = 1 WHERE negotiation_id IN (SELECT id FROM negotiations "
                     "WHERE substr(created_at, 1, 10) >= (SELECT substr(created_at, 1, 10) FROM negotiations "
                     "ORDER BY created_at DESC LIMIT 1 OFFSET 14))")
    conn.close()
    r = check(sim_db, current_days=15, reference_days=40, report_dir=tmp_path, log=False)
    assert r["retrain"] and r["mae_up"] and "satisfaction" in r["drifted"], r


def test_too_little_history(tmp_path):
    db = sim_name()
    simulate(db, days=12, team_size=3, seed_=1)
    assert check(db, report_dir=tmp_path, log=False)["status"] == "insufficient"
