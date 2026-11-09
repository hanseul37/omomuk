import pytest

from server.monitor import check
from server.simulate import simulate
from conftest import sim_name
from server.storage.db import connect, drop_database


@pytest.fixture(scope="module")
def sim_db():
    db = sim_name()
    simulate(db, days=100, team_size=4, seed_=5)
    yield db
    drop_database(db)


def test_no_drift_on_steady_data(sim_db, tmp_path):
    r = check(sim_db, current_days=20, reference_days=60, report_dir=tmp_path, log=False)
    assert r["status"] == "checked" and not r["retrain"], r
    assert (tmp_path / f"drift-sim-{r['as_of']}.html").exists()


def test_detects_satisfaction_drop(sim_db, tmp_path):
    conn = connect(sim_db)
    with conn:  # 최근 20일 동안 갑자기 모두 불만족 → 예측 오차가 커진다
        conn.execute("UPDATE feedback SET satisfaction = 1 WHERE negotiation_id IN (SELECT id FROM negotiations "
                     "WHERE substr(created_at, 1, 10) >= (SELECT substr(created_at, 1, 10) FROM negotiations "
                     "ORDER BY created_at DESC LIMIT 1 OFFSET 19))")
    conn.close()
    r = check(sim_db, current_days=20, reference_days=60, report_dir=tmp_path, log=False)
    assert r["retrain"] and r["mae_up"] and "satisfaction" in r["drifted"], r


def test_too_little_history(tmp_path):
    db = sim_name()
    simulate(db, days=12, team_size=3, seed_=1)
    assert check(db, report_dir=tmp_path, log=False)["status"] == "insufficient"


def test_drift_metrics_and_compare_table():
    """정책 비교 성적: 변화 뒤 평균 오차, 교체까지 걸린 날, 교체 뒤 오차, 변화 전 잘못된 경보."""
    from server.monitor import compare_table, drift_metrics
    checks = [{"day": "2026-01-05", "status": "promoted", "mae_current": None, "retrain": False},
              {"day": "2026-02-02", "status": "skipped", "mae_current": 0.5, "retrain": True},   # 잘못된 경보
              {"day": "2026-03-02", "status": "waiting", "mae_current": 0.9, "retrain": True},
              {"day": "2026-03-30", "status": "skipped", "mae_current": 0.8, "retrain": True,
               "shadow_review": {"status": "promoted"}},                                          # 바뀐 날
              {"day": "2026-04-27", "status": "skipped", "mae_current": 0.6, "retrain": False}]
    m = drift_metrics({"drift_day": "2026-02-16", "checks": checks})
    assert m == {"post_mae": pytest.approx(0.7667, abs=1e-3), "days_to_swap": 42, "after_swap_mae": 0.6,
                 "false_alarms": 1}
    never = drift_metrics({"drift_day": "2026-02-16", "checks": checks[:3]})
    assert never["days_to_swap"] is None and never["after_swap_mae"] is None
    table = compare_table({"commit": "abc", "ran_at": "x", "every": 20, "seeds": [1],
                           "rows": [{"policy": "baseline", "seed": 1, **never}, {"policy": "drift_aware", "seed": 1, **m}]})
    assert "교체 안 됨 → 42" in table and "교체 1/1" in table


def test_llm_quality_counts_real_llm_turns_only(database, monkeypatch):
    from server.monitor import llm_alerts, llm_quality
    from server.negotiation.engine import run_negotiation
    from server.storage.db import seed
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect()
    seed(conn)
    nid = run_negotiation(conn, ["u_jihoon", "u_sua", "u_minho"], context={"date": "2026-11-02"})["id"]
    assert llm_quality(conn)["turns"] == 0  # mock 발언은 LLM 품질에 넣지 않는다
    ids = [r["id"] for r in conn.execute("SELECT id FROM messages WHERE negotiation_id = ? ORDER BY id", (nid,))][:5]
    with conn:  # 실제 LLM이었다고 치고: 첫 시도 통과 2, 재시도 1, 형식 실패 1, API 실패 1
        for mid, (attempts, fallback, v) in zip(ids, [(1, None, None), (1, None, None), (3, None, None),
                                                      (5, "format", "repeat"), (0, "api", None)]):
            conn.execute("UPDATE messages SET attempts = ?, fallback = ?, violation = ? WHERE id = ?",
                         (attempts, fallback, v, mid))
    q = llm_quality(conn, negotiation_id=nid)
    conn.close()
    assert q["turns"] == 5 and q["fallback_rate"] == 0.25 and q["api_error_rate"] == 0.2
    assert q["first_pass_rate"] == 0.5 and q["avg_attempts"] == 2.5 and q["violations"] == {"repeat": 1}
    assert len(llm_alerts(q)) == 2  # 대체 25% > 15%, API 실패 20% > 10%
