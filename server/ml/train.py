"""만족도 모델 학습: 피처 생성 → 날짜순 80/20 분할 → LightGBM → MLflow 기록·등록.

source별로 모델 이름이 따로다 (lunch-sim, lunch-real). 가상 데이터로 배운 모델이 실제 협상에 섞이지 않게 한다.
champion 승격은 여기서 하지 않는다. 재학습 파이프라인(pipeline.py)이 관문을 통과한 모델만 올린다.
"""
import json
import math
from collections import defaultdict
from itertools import combinations, groupby
from pathlib import Path

import lightgbm as lgb
import mlflow
import mlflow.lightgbm

from server.ml import registry
from server.ml.registry import CHAMPION, model_name, tracking_uri  # noqa: F401 (예전 import 경로)
from server.ml.features import FEATURE_VERSION, FEATURES, History, eaten_tags, frame, labeled, load_restaurants, load_row
from server.predictor.rule_based import RuleBasedPredictor
from server.storage.db import ROOT, connect, db_name, init_db
from server.storage.pg import PgConnection as Connection

EXPERIMENT = "lunch-satisfaction"
PARAMS = {"n_estimators": 300, "learning_rate": 0.05, "num_leaves": 15, "min_child_samples": 20,
          "subsample": 0.8, "subsample_freq": 1, "colsample_bytree": 0.8, "verbose": -1}


def day_inputs(conn: Connection, day: str) -> dict[str, dict]:
    return {r[0]: json.loads(r[1]) for r in conn.execute("SELECT user_id, answers FROM daily_inputs WHERE date = ?", (day,))}


def logged_features(conn: Connection) -> dict[tuple[int, str, str], dict]:
    """(협상, 사람, 결과 식당) → 예측할 때 기록한 피처. 피처 목록이 지금과 같은 것만."""
    return {(r[0], r[1], r[2]): load_row(r[3]) for r in conn.execute(
        "SELECT p.negotiation_id, p.user_id, p.restaurant_id, p.features FROM predictions p "
        "JOIN negotiations n ON n.id = p.negotiation_id AND n.result_restaurant_id = p.restaurant_id "
        "WHERE p.role = 'serve' AND p.features IS NOT NULL AND p.feature_version = ?", (FEATURE_VERSION,))}


def build_dataset(conn: Connection, source: str):
    """(X, y, days, 기록된 피처를 쓴 비율). 예측할 때 기록한 피처가 있으면 그대로 쓰고 (training-serving skew 방지),
    없는 예전 기록만 그 전날까지의 기록으로 다시 계산한다. 그날 만족도는 다음 날부터 반영한다."""
    restaurants = load_restaurants(conn)
    rule = RuleBasedPredictor(conn)
    hist = History()
    logged = logged_features(conn)
    rows, ys, days, used = [], [], [], 0
    for day, day_rows in groupby(labeled(conn, source), key=lambda r: r["day"]):
        day_rows = list(day_rows)
        answers = day_inputs(conn, day)
        for nid, neg_rows in groupby(day_rows, key=lambda r: r["nid"]):
            neg_rows = list(neg_rows)
            context = json.loads(neg_rows[0]["context"]) | {"date": day}
            notes = {r[0]: r[1] for r in conn.execute("SELECT user_id, note FROM daily_notes WHERE negotiation_id = ?",
                                                      (nid,))}
            rid = neg_rows[0]["rid"]
            missing = [r["user_id"] for r in neg_rows if (nid, r["user_id"], rid) not in logged]
            scores = rule.predict(missing, [rid], context | {"notes": notes, "answers": answers}) if missing else {}
            for r in neg_rows:
                if (key := (nid, r["user_id"], rid)) in logged:
                    rows.append(logged[key])
                    used += 1
                else:
                    rows.append(hist.row(r["user_id"], restaurants[rid], answers.get(r["user_id"], {}), context,
                                         scores[(r["user_id"], rid)]))
                ys.append(r["satisfaction"])
                days.append(day)
        for r in day_rows:
            hist.add(r["user_id"], restaurants[r["rid"]], r["satisfaction"], day, eaten_tags(r))
    return frame(rows), ys, days, used / max(1, len(ys))


MIN_LABELS = 10  # 만족도 기록이 이보다 적은 사람은 모델 대신 규칙 기반 점수를 쓴다


def served_scores(model, X) -> list[float]:
    """협상에 실제로 쓰는 점수: 모델 점수를 1~5로 자르고, 기록이 MIN_LABELS 미만인 사람은 규칙 점수.
    예측(LGBMPredictor)과 관문 채점이 같은 함수를 써야 관문이 실제 협상에 쓰일 점수를 잰다."""
    model_scores = model.predict(X)
    return [float(rule) if n < MIN_LABELS else min(5.0, max(1.0, float(p)))
            for p, rule, n in zip(model_scores, X["rule_score"], X["u_n"])]


def mae(a, b) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def rmse(a, b) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))


def pair_accuracy(users, actual, pred) -> float | None:
    """순서 맞히기: 사람별로 별점이 다른 두 끼를 짝지어, 예측 순서가 실제 순서와 맞은 비율 (예측이 같으면 반만).
    0.5는 순서를 모르는 수준, 1.0은 전부 맞힘. 별점을 후하게·짜게 주는 사람 차이가 섞이지 않게 같은 사람 안에서만 비교한다.
    짝이 하나도 없으면 None."""
    by = defaultdict(list)
    for u, t, p in zip(users, actual, pred):
        by[u].append((t, p))
    hit = n = 0
    for rows in by.values():
        for (t1, p1), (t2, p2) in combinations(rows, 2):
            if t1 == t2:
                continue
            n += 1
            hit += 0.5 if p1 == p2 else float((t1 > t2) == (p1 > p2))
    return hit / n if n else None


MIN_ROWS = 50  # 만족도 기록이 이보다 적으면 학습하지 않는다


def train(db="lunch_sim", source: str = "sim", artifact_dir=None, min_rows: int = MIN_ROWS, test_from: str | None = None) -> dict:
    """test_from: 평가 구간 시작일 (없으면 날짜순 뒤 20%). 드리프트 뒤에는 바뀐 뒤 구간 안에서 나눠야
    새 분포로 채점된다. 뒤 20%에 옛 분포가 섞이면 새 분포를 잘 배운 모델이 오히려 진다."""
    conn = connect(db)
    init_db(conn)  # 예전 DB에도 메뉴 테이블·컬럼을 만든다
    X, y, days, logged_share = build_dataset(conn, source)
    conn.close()
    if len(y) < min_rows:
        raise ValueError(f"만족도 기록이 {len(y)}건이라 학습하지 않았어요 ({min_rows}건 이상 필요).")
    # 날짜순 분할: 뒤 20% 날짜를 평가용으로 남긴다 (같은 날 기록이 학습·평가로 갈라지지 않게).
    cut = test_from or sorted(set(days))[int(len(set(days)) * 0.8)]
    train_idx = [i for i, d in enumerate(days) if d < cut]
    test_idx = [i for i, d in enumerate(days) if d >= cut]
    Xtr, Xte = X.iloc[train_idx], X.iloc[test_idx]
    ytr, yte = [y[i] for i in train_idx], [y[i] for i in test_idx]

    model = lgb.LGBMRegressor(**PARAMS, random_state=0)
    model.fit(Xtr, ytr, categorical_feature=[c for c in FEATURES if str(X[c].dtype) == "category"])
    pred = served_scores(model, Xte)
    rule = list(Xte["rule_score"])
    mean = sum(ytr) / len(ytr)
    metrics = {"mae": mae(pred, yte), "rmse": rmse(pred, yte), "rule_mae": mae(rule, yte),
               "rule_rmse": rmse(rule, yte), "mean_mae": mae([mean] * len(yte), yte),
               "train_rows": len(ytr), "test_rows": len(yte), "logged_feature_share": logged_share}
    users = list(Xte["user_id"])
    pairs = {"pair_acc": pair_accuracy(users, yte, pred), "rule_pair_acc": pair_accuracy(users, yte, rule)}
    metrics |= {k: v for k, v in pairs.items() if v is not None}

    mlflow.set_tracking_uri(tracking_uri())
    champion = champion_on(source, Xte)  # 같은 평가 구간에서 현재 champion도 잰다 (오프라인 관문용)
    if champion:
        metrics |= {"champion_mae": mae(champion[1], yte), "champion_version": int(champion[0])}
        if (cp := pair_accuracy(users, yte, champion[1])) is not None:
            metrics["champion_pair_acc"] = cp
    exp = mlflow.get_experiment_by_name(EXPERIMENT)
    # MLflow 서버(http)를 쓰면 모델 파일은 서버가 정한 저장소(MinIO/S3)로 간다. DB에 바로 붙을 때만 폴더를 정한다.
    local = not tracking_uri().startswith("http")
    exp_id = exp.experiment_id if exp else mlflow.create_experiment(
        EXPERIMENT, artifact_location=Path(artifact_dir or ROOT / "mlruns").resolve().as_uri() if local else None)
    with mlflow.start_run(experiment_id=exp_id) as run:
        mlflow.set_tags({"source": source, "db": db_name(db), "test_from": cut})
        mlflow.log_params(PARAMS)
        mlflow.log_metrics(metrics)
        importance = dict(sorted(zip(FEATURES, map(int, model.feature_importances_)), key=lambda kv: -kv[1]))
        mlflow.log_dict(importance, "feature_importance.json")
        data = log_datasets(X.assign(satisfaction=y, day=days), train_idx, test_idx, f"{db_name(db)}-{source}")
        info = mlflow.lightgbm.log_model(model, name="model", registered_model_name=model_name(source))
    version = info.registered_model_version
    # 모델 버전 → 학습 데이터: 지문이 같으면 같은 데이터로 학습한 것이다 (재학습이 실제로 새 데이터를 봤는지, 롤백 근거)
    registry.tag(source, version, "train_data", json.dumps(data["training"]))
    # 다음 재학습 때 "새 데이터가 얼마나 쌓였나"를 이 값과 비교한다.
    registry.tag(source, version, "labels", str(len(y)))
    return metrics | {"version": version, "labels": len(y), "run_id": run.info.run_id, "importance": importance,
                      "data": data}


def log_datasets(df, train_idx: list[int], test_idx: list[int], name: str) -> dict:
    """학습·평가 데이터를 MLflow 데이터셋으로 남긴다 (지문·행 수·스키마, 화면의 Datasets).
    데이터 자체는 Postgres에 있고(매일 백업), 여기엔 어떤 행으로 학습했는지 증명할 지문과 날짜 범위만 둔다."""
    out = {}
    for context, idx in (("training", train_idx), ("evaluation", test_idx)):
        part = df.iloc[idx]
        ds = mlflow.data.from_pandas(part, name=f"{name}-{context}", targets="satisfaction")
        mlflow.log_input(ds, context=context)
        out[context] = {"digest": ds.digest, "rows": len(part), "from": min(part["day"]), "to": max(part["day"])}
    return out


def champion_on(source: str, X) -> tuple[str, list[float]] | None:
    """(champion 버전, X에 대한 예측). champion이 없거나 지금 피처와 맞지 않으면 None."""
    try:
        model, version = registry.load_alias(source, CHAMPION)
    except Exception:
        return None
    return registry.version_number(version), served_scores(model, X)
