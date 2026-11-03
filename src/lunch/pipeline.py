"""재학습 파이프라인 (Prefect): shadow 판정 → 드리프트 감시·새 데이터 확인 → challenger 학습 → 오프라인·시스템 관문 → champion 승격.

한 번 실행: uv run lunch pipeline run        예약 실행: uv run lunch pipeline serve --cron "0 2 * * *"
실행 기록은 Prefect 화면(uv run prefect server start → http://localhost:4200)과 MLflow 모델 버전 태그에 남는다.
"""
import json
import uuid

import mlflow
from mlflow import MlflowClient
from prefect import flow, task

from lunch.ml.features import labeled
from lunch.ml.train import CHAMPION, model_name, tracking_uri, train
from lunch.storage.db import connect, drop_database, init_db

SHADOW_MIN = 30   # shadow를 판정하려면 실제 별점이 이만큼 쌓여야 한다
TOLERANCE = 0.02  # 시스템 관문: champion보다 이만큼까지 낮아도 같은 것으로 본다 (시뮬레이션 노이즈)
# 가장 낮은 사람의 평균은 사람별 표본이 적어 크게 흔들린다. 크게 무너진 모델만 막고 최종 판정은 shadow가 실제 별점으로 한다.
MIN_PERSON_TOLERANCE = 0.3
# 드리프트가 감지되면 바뀐 뒤 별점이 이만큼 쌓일 때까지 재학습을 미룬다. 앞 절반으로 배우고 뒤 절반으로 champion과 같이 채점한다.
# 감지 직후(약 20일 치)에 바로 재학습하면 새 분포 데이터가 시험 문제로만 쓰여 배울 것이 없다 (docs/troubleshooting.md 11번).
DRIFT_MIN_LABELS = 150
# 드리프트 재학습의 시스템 관문: 가상 팀은 취향이 바뀌지 않았으니 비교가 아니라 큰 붕괴만 막는다.
DRIFT_TOLERANCE = 0.3


@task
def new_labels(db: str, source: str) -> tuple[int, int | None]:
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
def monitor(db: str, source: str, report_dir=None) -> dict:
    from lunch.monitor import check
    return check(db, source, report_dir=report_dir)


@task
def train_challenger(db: str, source: str, artifact_dir=None, test_from: str | None = None) -> dict:
    return train(db, source, artifact_dir=artifact_dir, test_from=test_from)


def drift_since(source: str) -> str | None:
    """감지된 드리프트의 시작일. 재학습을 기다리는 동안 레지스트리 모델 태그에 남긴다 (파이프라인은 실행마다 상태가 없다)."""
    try:
        return MlflowClient().get_registered_model(model_name(source)).tags.get("drift_since")
    except Exception:
        return None


def set_drift_since(source: str, day: str | None) -> None:
    client = MlflowClient()
    if day:
        client.set_registered_model_tag(model_name(source), "drift_since", day)
    else:
        client.delete_registered_model_tag(model_name(source), "drift_since")


@task
def post_drift_days(db: str, source: str, since: str) -> list[str]:
    """바뀐 뒤 별점들의 날짜 (별점 하나에 하나)."""
    conn = connect(db)
    days = [r["day"] for r in labeled(conn, source) if r["day"] >= since]
    conn.close()
    return days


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
    tag = uuid.uuid4().hex[:8]  # 임시 데이터베이스 두 개에서 같은 가상 팀으로 돌리고 지운다
    names = {"challenger": f"lunch_gate_{tag}_new", "champion": f"lunch_gate_{tag}_old"}
    try:
        run = lambda name, loaded: simulate(names[name], days=days, team_size=team_size, seed_=seed, loaded=loaded)
        new, old = run("challenger", challenger), run("champion", champion)
    finally:
        for n in names.values():
            drop_database(n)
    score = lambda s: {"mean": s["mean"], "min_person": min(s["per_user"].values())}
    new, old = score(new), score(old)
    passed = bool(new["mean"] >= old["mean"] - tolerance
                  and new["min_person"] >= old["min_person"] - max(tolerance, MIN_PERSON_TOLERANCE))
    return {"passed": passed, "challenger": new, "baseline": old,
            "baseline_version": champion[1] if champion else "rule"}


@task
def shadow_review(db: str, source: str, min_labels: int = SHADOW_MIN, margin: float = 0.0) -> dict:
    """shadow 모델이 실제 협상에서 champion보다 별점을 더 잘 맞혔나. 같은 협상·사람·결과 식당의 두 점수를 비교한다.
    이기면 champion으로 승격, 지면 shadow를 내린다. 별점이 덜 쌓였으면 기다린다."""
    mlflow.set_tracking_uri(tracking_uri())
    client, name = MlflowClient(), model_name(source)
    try:
        version = client.get_model_version_by_alias(name, "shadow").version
    except Exception:
        return {"status": "none"}
    conn = connect(db)
    rows = conn.execute(
        "SELECT s.predicted_score AS shadow, c.predicted_score AS serve, f.satisfaction AS y FROM predictions s "
        "JOIN predictions c ON c.negotiation_id = s.negotiation_id AND c.user_id = s.user_id "
        "AND c.restaurant_id = s.restaurant_id AND c.role = 'serve' "
        "JOIN negotiations n ON n.id = s.negotiation_id AND n.result_restaurant_id = s.restaurant_id "
        "JOIN feedback f ON f.negotiation_id = s.negotiation_id AND f.user_id = s.user_id "
        "WHERE s.role = 'shadow' AND s.model_version = ?", (f"lgbm-{source}-v{version}",)).fetchall()
    conn.close()
    if len(rows) < min_labels:
        print(f"shadow v{version}: 실제 별점 {len(rows)}건 (판정에 {min_labels}건 필요) → 기다림")
        return {"status": "waiting", "version": version, "labels": len(rows)}
    mae_shadow = sum(abs(r["shadow"] - r["y"]) for r in rows) / len(rows)
    mae_serve = sum(abs(r["serve"] - r["y"]) for r in rows) / len(rows)
    won = mae_shadow + margin < mae_serve
    result = {"status": "promoted" if won else "dropped", "version": version, "labels": len(rows),
              "mae_shadow": mae_shadow, "mae_champion": mae_serve}
    client.set_model_version_tag(name, version, "shadow_review", json.dumps(result))
    client.delete_registered_model_alias(name, "shadow")
    if won:
        promote_champion(source, version)
    print(f"shadow v{version}: 실제 별점 {len(rows)}건, MAE {mae_shadow:.3f} vs champion {mae_serve:.3f} → "
          f"{'champion 승격' if won else '내림'}")
    return result


def promote_champion(source: str, version: str) -> None:
    """champion을 바꾸면서 직전 champion을 새 버전 태그(previous_champion)에 남긴다. 롤백이 이걸 따라간다."""
    client, name = MlflowClient(), model_name(source)
    try:
        previous = str(client.get_model_version_by_alias(name, CHAMPION).version)
    except Exception:
        previous = None  # 첫 champion
    if previous and previous != str(version):
        client.set_model_version_tag(name, version, "previous_champion", previous)
    client.set_registered_model_alias(name, CHAMPION, version)


def rollback(source: str, to: str | None = None) -> tuple[str, str]:
    """champion을 직전 champion(또는 to 버전)으로 되돌리고 (지금 버전, 바뀐 버전)을 돌려준다.
    예측 서비스는 30초 안에 바뀐 별칭을 읽는다."""
    from datetime import datetime, timezone
    mlflow.set_tracking_uri(tracking_uri())
    client, name = MlflowClient(), model_name(source)
    try:
        current = client.get_model_version_by_alias(name, CHAMPION)
    except Exception:
        raise ValueError(f"{name}에 champion이 없어요")
    version = str(current.version)
    target = to or current.tags.get("previous_champion")
    if not target:
        raise ValueError(f"v{version} 앞의 champion 기록이 없어요. --to로 버전을 지정해 주세요")
    if target == version:
        raise ValueError(f"v{target}가 이미 champion이에요")
    try:
        client.get_model_version(name, target)
    except Exception:
        raise ValueError(f"{name} v{target}가 없어요")
    client.set_model_version_tag(name, version, "rolled_back", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    client.set_registered_model_alias(name, CHAMPION, target)
    return version, target


def champion_exists(source: str) -> bool:
    try:
        MlflowClient().get_model_version_by_alias(model_name(source), CHAMPION)
        return True
    except Exception:
        return False


@task
def record(source: str, version: str, result: dict, promote: bool, alias: str = CHAMPION) -> None:
    client = MlflowClient()
    client.set_model_version_tag(model_name(source), version, "gate", json.dumps(result, ensure_ascii=False))
    if promote and alias == CHAMPION:
        promote_champion(source, version)
    elif promote:
        client.set_registered_model_alias(model_name(source), alias, version)


@flow(name="lunch-retrain", log_prints=True)
def retrain(db: str = "lunch_sim", source: str = "sim", min_new: int = 50, margin: float = 0.0,
            gate_days: int = 120, gate_seed: int = 11, gate_team: int = 6, tolerance: float = TOLERANCE,
            artifact_dir: str | None = None, report_dir: str | None = None, shadow: bool = True,
            shadow_min: int = SHADOW_MIN, drift_aware: bool = True, drift_min: int = DRIFT_MIN_LABELS) -> dict:
    """status: skipped(새 데이터 부족, 드리프트 없음) | waiting(드리프트 뒤 데이터 모으는 중) | rejected(관문 탈락)
    | shadow(관문 통과, 실제 별점으로 판정 대기) | promoted(첫 모델이거나 shadow=False). margin: challenger가 이만큼 더 좋아야 통과.
    드리프트가 감지되면 바뀐 뒤 별점이 drift_min건 쌓일 때 재학습하고, 바뀐 뒤 구간 안에서 학습·채점을 나눈다.
    drift_aware=False면 예전처럼 감지 즉시 평소 관문으로 재학습한다 (비교 실험용). 먼저 대기 중인 shadow를 판정한다."""
    review = shadow_review(db, source, shadow_min)
    now, before = new_labels(db, source)
    drift = monitor(db, source, report_dir)
    if drift["status"] == "checked":
        print(f"감시: 최근 오차 {drift['mae_current']:.3f} vs 기준 {drift['mae_reference']:.3f}, "
              f"분포 변화 {drift['drifted'] or '없음'} → {'재학습 필요' if drift['retrain'] else '정상'}")
    if drift.get("skew", {}).get("skew_rate"):
        print(f"피처 어긋남: 기록값과 다시 계산한 값이 다른 예측 {drift['skew']['skew_rate']:.0%} {drift['skew']['features']}")
    since = drift_since(source) if drift_aware and before is not None else None
    if drift_aware and before is not None and drift.get("retrain") and not since:
        since = drift["current_from"]
        set_drift_since(source, since)
    test_from = None
    if since:
        days = post_drift_days(db, source, since)
        if len(days) < drift_min:
            print(f"드리프트({since}~) 뒤 별점 {len(days)}건 (기준 {drift_min}건) → 새 분포 데이터를 더 모은 뒤 재학습")
            return {"status": "waiting", "labels": now, "drift_since": since, "monitor": drift,
                    "shadow_review": review}
        uniq = sorted(set(days))
        test_from = uniq[len(uniq) // 2]
        print(f"드리프트({since}~) 뒤 별점 {len(days)}건: {test_from} 전까지 학습, 이후로 champion과 같이 채점")
    elif before is not None and now - before < min_new and not drift["retrain"]:
        print(f"새 만족도 {now - before}건 (기준 {min_new}건) → 재학습 안 함")
        return {"status": "skipped", "labels": now, "champion_labels": before, "monitor": drift,
                "shadow_review": review}

    m = train_challenger(db, source, artifact_dir, test_from)
    version = m["version"]
    best = min(m["rule_mae"], m.get("champion_mae", float("inf")))
    # 지표가 numpy 값이라 MLflow 태그(JSON)에 넣을 수 있게 파이썬 값으로 바꾼다.
    offline = {"passed": bool(m["mae"] + margin < best), "mae": float(m["mae"]), "rule_mae": float(m["rule_mae"]),
               "champion_mae": None if m.get("champion_mae") is None else float(m["champion_mae"])}
    print(f"오프라인 관문: challenger MAE {m['mae']:.3f} vs 기준 {best:.3f} → {'통과' if offline['passed'] else '탈락'}")
    system = (system_gate(source, version, gate_days, gate_seed, gate_team, DRIFT_TOLERANCE if since else tolerance)
              if offline["passed"] else {"passed": False, "skipped": "오프라인 관문 탈락"})
    if "challenger" in system:
        print(f"시스템 관문: 평균 {system['challenger']['mean']:.2f} vs {system['baseline']['mean']:.2f}, "
              f"최저 {system['challenger']['min_person']:.2f} vs {system['baseline']['min_person']:.2f} "
              f"→ {'통과' if system['passed'] else '탈락'}")
    passed = offline["passed"] and system["passed"]
    has_champion = review.get("status") == "promoted" or champion_exists(source)
    # champion이 이미 있으면 바로 바꾸지 않고 shadow로 실제 협상에서 먼저 비교한다. 첫 모델은 비교 대상이 없어 바로 올린다.
    alias = "shadow" if shadow and has_champion else CHAMPION
    result = {"offline": offline, "system": system, "labels": now, "monitor": drift} | ({"drift_since": since} if since else {})
    record(source, version, result, passed, alias)
    if since:  # 한 번 시도했으면 평소 흐름으로. 드리프트가 남아 있으면 감시가 다시 잡는다
        set_drift_since(source, None)
    status = ("shadow" if alias == "shadow" else "promoted") if passed else "rejected"
    print(f"lunch-{source} v{version} " + {"shadow": "shadow 배포 (실제 별점으로 판정 대기)",
                                            "promoted": "champion 승격", "rejected": "승격 안 함"}[status])
    return {"status": status, "version": version, "shadow_review": review} | result
