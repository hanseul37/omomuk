import pytest

from lunch.negotiation.engine import run_negotiation
from lunch.predictor.rule_based import RuleBasedPredictor
from lunch.predictor.shadow import ShadowPredictor
from lunch.storage.db import connect, init_db, load_negotiation, seed

ALL = ["u_jihoon", "u_sua", "u_minho"]


class Fixed:
    version = "fixed-v1"

    def predict(self, user_ids, restaurant_ids, context):
        return {(u, r): 5.0 for u in user_ids for r in restaurant_ids}


class Broken:
    version = "broken-v1"

    def predict(self, *_):
        raise RuntimeError("모델 파일 깨짐")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    conn = connect(tmp_path / "test.db")
    init_db(conn)
    seed(conn)
    yield conn
    conn.close()


def test_shadow_scores_logged_but_not_used(conn):
    rule = RuleBasedPredictor(conn)
    res = run_negotiation(conn, ALL, predictor=ShadowPredictor(rule, Fixed()))
    rows = conn.execute("SELECT role, model_version, predicted_score FROM predictions WHERE negotiation_id = ?",
                        (res["id"],)).fetchall()
    serve = [r for r in rows if r["role"] == "serve"]
    shadow = [r for r in rows if r["role"] == "shadow"]
    assert len(serve) == len(shadow) > 0
    assert {r["model_version"] for r in serve} == {rule.version} and {r["model_version"] for r in shadow} == {"fixed-v1"}
    assert all(r["predicted_score"] == 5.0 for r in shadow) and any(r["predicted_score"] != 5.0 for r in serve)
    # 화면·감시는 협상에 쓴 점수만 본다
    assert len(load_negotiation(conn, res["id"])["predictions"]) == len(serve)


def test_broken_shadow_does_not_stop_negotiation(conn):
    res = run_negotiation(conn, ALL, predictor=ShadowPredictor(RuleBasedPredictor(conn), Broken()))
    assert res["status"] in ("agreed", "decided")
    assert not conn.execute("SELECT COUNT(*) FROM predictions WHERE role = 'shadow'").fetchone()[0]
