"""재학습 파이프라인 (Prefect): 드리프트 감시·새 데이터 확인 → challenger 학습 → 오프라인·시스템 관문 → champion 승격.

한 번 실행: uv run lunch pipeline run        예약 실행: uv run lunch pipeline serve --cron "0 2 * * *"
실행 기록은 Prefect 화면(uv run prefect server start → http://localhost:4200)과 MLflow 모델 버전 태그에 남는다.
"""
import json
import tempfile
from pathlib import Path

import mlflow
from mlflow import MlflowClient
from prefect import flow, task

from lunch.ml.features import labeled
from lunch.ml.train import CHAMPION, model_name, tracking_uri, train
from lunch.storage.db import ROOT, connect, init_db

TOLERANCE = 0.02  # 시스템 관문: champion보다 이만큼까지 낮아도 같은 것으로 본다 (시뮬레이션 노이즈)


def resolve(db) -> Path:
    return Path(db) if Path(db).is_absolute() else ROOT / db


@task
def new_labels(db: Path, source: str) -> tuple[int, int | None]:
    """(지금 만족도 기록 수, champion을 학습할 때의 기록 수). champion이 없으면 None."""
    conn = connect(db)
    init_db(conn)
    now = len(labeled(conn, source))
    conn.close()
    mlflow.set_tracking_uri(tracking_uri())
    try:
        mv = MlflowClient().get_model_version_by_alias(model_name(source), CHAMPION)
    except Exception:
        return now, None
    return now, int(mv.tags.get("labels", 0))


@task
def monitor(db: Path, source: str, report_dir=None) -> dict:
    from lunch.monitor import check
    return check(db, source, report_dir=report_dir)


@task
def train_challenger(db: Path, source: str, artifact_dir=None) -> dict:
    return train(db, source, artifact_dir=artifact_dir)


@task
def system_gate(source: str, challenger_version: str, days: int, seed: int, team_size: int,
                tolerance: float = TOLERANCE) -> dict:
    """같은 가상 팀·같은 seed로 challenger와 champion(없으면 규칙 기반)을 각각 협상까지 돌려 비교한다.
    real 모델은 숨은 정답 취향이 없어 시뮬레이션할 수 없으므로 건너뛴다."""
    if source != "sim":
        return {"passed": True, "skipped": "real 모델은 시뮬레이션 관문 없음"}
    from lunch.predictor.lgbm import load_champion
    from lunch.simulate import simulate
    import mlflow.lightgbm
    challenger = (mlflow.lightgbm.load_model(f"models:/{model_name(source)}/{challenger_version}"),
                  f"lgbm-{source}-v{challenger_version}")
    try:
        champion = load_champion(source)
    except Exception:
        champion = None  # 없거나 지금 피처와 맞지 않으면 규칙 기반과 비교
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run = lambda name, loaded: simulate(Path(tmp) / f"{name}.db", days=days, team_size=team_size, seed_=seed,
                                            loaded=loaded)
        new, old = run("challenger", challenger), run("champion", champion)
    score = lambda s: {"mean": s["mean"], "min_person": min(s["per_user"].values())}
    new, old = score(new), score(old)
    passed = bool(new["mean"] >= old["mean"] - tolerance and new["min_person"] >= old["min_person"] - tolerance)
    return {"passed": passed, "challenger": new, "baseline": old,
            "baseline_version": champion[1] if champion else "rule"}


@task
def record(source: str, version: str, result: dict, promote: bool) -> None:
    client = MlflowClient()
    client.set_model_version_tag(model_name(source), version, "gate", json.dumps(result, ensure_ascii=False))
    if promote:
        client.set_registered_model_alias(model_name(source), CHAMPION, version)


@flow(name="lunch-retrain", log_prints=True)
def retrain(db: str = "data/sim.db", source: str = "sim", min_new: int = 50, margin: float = 0.0,
            gate_days: int = 120, gate_seed: int = 11, gate_team: int = 6, tolerance: float = TOLERANCE,
            artifact_dir: str | None = None, report_dir: str | None = None) -> dict:
    """status: skipped(새 데이터 부족, 드리프트 없음) | rejected(관문 탈락) | promoted.
    margin: challenger가 이만큼 더 좋아야 통과. 드리프트가 감지되면 새 데이터 양과 상관없이 재학습한다."""
    db = resolve(db)
    now, before = new_labels(db, source)
    drift = monitor(db, source, report_dir)
    if drift["status"] == "checked":
        print(f"감시: 최근 오차 {drift['mae_current']:.3f} vs 기준 {drift['mae_reference']:.3f}, "
              f"분포 변화 {drift['drifted'] or '없음'} → {'재학습 필요' if drift['retrain'] else '정상'}")
    if drift.get("skew", {}).get("skew_rate"):
        print(f"피처 어긋남: 기록값과 다시 계산한 값이 다른 예측 {drift['skew']['skew_rate']:.0%} {drift['skew']['features']}")
    if before is not None and now - before < min_new and not drift["retrain"]:
        print(f"새 만족도 {now - before}건 (기준 {min_new}건) → 재학습 안 함")
        return {"status": "skipped", "labels": now, "champion_labels": before, "monitor": drift}

    m = train_challenger(db, source, artifact_dir)
    version = m["version"]
    best = min(m["rule_mae"], m.get("champion_mae", float("inf")))
    # 지표가 numpy 값이라 MLflow 태그(JSON)에 넣을 수 있게 파이썬 값으로 바꾼다.
    offline = {"passed": bool(m["mae"] + margin < best), "mae": float(m["mae"]), "rule_mae": float(m["rule_mae"]),
               "champion_mae": None if m.get("champion_mae") is None else float(m["champion_mae"])}
    print(f"오프라인 관문: challenger MAE {m['mae']:.3f} vs 기준 {best:.3f} → {'통과' if offline['passed'] else '탈락'}")
    system = (system_gate(source, version, gate_days, gate_seed, gate_team, tolerance) if offline["passed"]
              else {"passed": False, "skipped": "오프라인 관문 탈락"})
    if "challenger" in system:
        print(f"시스템 관문: 평균 {system['challenger']['mean']:.2f} vs {system['baseline']['mean']:.2f}, "
              f"최저 {system['challenger']['min_person']:.2f} vs {system['baseline']['min_person']:.2f} "
              f"→ {'통과' if system['passed'] else '탈락'}")
    promote = offline["passed"] and system["passed"]
    result = {"offline": offline, "system": system, "labels": now, "monitor": drift}
    record(source, version, result, promote)
    print(f"lunch-{source} v{version} {'champion 승격' if promote else '승격 안 함'}")
    return {"status": "promoted" if promote else "rejected", "version": version} | result
