"""7단계 모니터링: 최근 구간의 예측 오차(예상 만족도 vs 실제 별점)와 입력 분포를 바로 앞 기준 구간과 비교한다.

오차가 크게 늘었거나 잔차 분포가 바뀌면 retrain=True. 재학습 파이프라인(pipeline.py)이 이 값을 보고
새 데이터 양과 상관없이 재학습한다. 분포 비교와 HTML 리포트는 Evidently, 수치는 MLflow(lunch-monitoring)에 남는다.

  uv run lunch monitor check                  지금 DB 점검 → data/reports/drift-<날짜>.html
  uv run lunch monitor experiment             드리프트 주입 실험 → data/reports/drift_experiment/
"""
import json
import os
import shutil
import warnings
from pathlib import Path

import mlflow
import pandas as pd

from lunch.preferences import wanted_tags
from lunch.storage.db import ROOT, connect, init_db

MAE_RATIO = 1.25   # 최근 오차가 기준 구간의 이 배수를 넘으면 재학습
TRIGGER_COLUMNS = {"residual", "satisfaction"}  # 이 열의 분포가 바뀌면 재학습 (나머지 입력 드리프트는 기록만)
COLUMNS = ["weather", "category", "walk_min", "has_input", "wanted_n", "predicted", "satisfaction", "residual"]


def window_frame(conn, source: str, since: str = "", before: str = "9999") -> pd.DataFrame:
    """결과 식당에 대한 (예측, 실제 별점)과 그날 입력. 하루·사람당 한 행."""
    rows = conn.execute(
        "SELECT substr(n.created_at, 1, 10) AS day, f.user_id, f.satisfaction, p.predicted_score, p.model_version, "
        "n.context, r.category, r.walk_min, d.answers FROM feedback f "
        "JOIN negotiations n ON n.id = f.negotiation_id "
        "JOIN predictions p ON p.negotiation_id = f.negotiation_id AND p.user_id = f.user_id "
        "AND p.restaurant_id = n.result_restaurant_id "
        "JOIN restaurants r ON r.id = n.result_restaurant_id "
        "LEFT JOIN daily_inputs d ON d.date = substr(n.created_at, 1, 10) AND d.user_id = f.user_id "
        "WHERE f.source = ? AND substr(n.created_at, 1, 10) >= ? AND substr(n.created_at, 1, 10) < ? "
        "ORDER BY day", (source, since, before)).fetchall()
    out = []
    for r in rows:
        answers = json.loads(r["answers"]) if r["answers"] else {}
        out.append({"day": r["day"], "user_id": r["user_id"], "model_version": r["model_version"],
                    "weather": json.loads(r["context"] or "{}").get("weather", ""), "category": r["category"],
                    "walk_min": r["walk_min"], "has_input": int(bool(answers)), "wanted_n": len(wanted_tags(answers)),
                    "predicted": r["predicted_score"], "satisfaction": r["satisfaction"],
                    "residual": r["satisfaction"] - r["predicted_score"]})
    return pd.DataFrame(out, columns=["day", "user_id", "model_version"] + COLUMNS)


def drifted_columns(snapshot) -> list[str]:
    """Evidently 결과에서 분포가 바뀐 열. p-value 방식은 값이 기준보다 작을 때, 거리 방식은 클 때 바뀐 것이다."""
    out = []
    for m in snapshot.dict()["metrics"]:
        cfg = m["config"]
        if cfg["type"].endswith("ValueDrift"):
            p_value = "p_value" in cfg["method"]
            if (m["value"] < cfg["threshold"]) if p_value else (m["value"] >= cfg["threshold"]):
                out.append(cfg["column"])
    return out


def check(db, source: str = "sim", current_days: int = 20, reference_days: int = 60, as_of: str | None = None,
          report_dir=None, log: bool = True) -> dict:
    """최근 current_days(협상한 날 기준)와 그 앞 reference_days를 비교한다.
    기준 구간은 지금 모델이 예측한 날만 쓴다. 모델이 바뀐 직후의 오차 변화는 드리프트가 아니다."""
    conn = connect(db)
    init_db(conn)
    df = window_frame(conn, source, before=as_of or "9999")
    conn.close()
    days = sorted(df["day"].unique())
    if len(days) < current_days:
        return {"retrain": False, "status": "insufficient", "days": len(days)}
    cur_from = days[-current_days]
    cur = df[df["day"] >= cur_from]
    model = cur["model_version"].iloc[-1]
    ref_days = sorted(df[(df["day"] < cur_from) & (df["model_version"] == model)]["day"].unique())[-reference_days:]
    if len(ref_days) < 10:
        return {"retrain": False, "status": "insufficient", "days": len(days), "model": model}
    ref_from = ref_days[0]
    ref = df[df["day"].isin(ref_days) & (df["model_version"] == model)]
    mae_cur, mae_ref = cur["residual"].abs().mean(), ref["residual"].abs().mean()

    from evidently import Report
    from evidently.presets import DataDriftPreset
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        snapshot = Report([DataDriftPreset()]).run(current_data=cur[COLUMNS], reference_data=ref[COLUMNS])
    drifted = drifted_columns(snapshot)
    mae_up = bool(mae_cur > mae_ref * MAE_RATIO)
    # 잔차·별점 분포 변화도 오차가 나빠진 경우에만 재학습 사유로 본다.
    result = {"retrain": mae_up or bool(TRIGGER_COLUMNS & set(drifted) and mae_cur > mae_ref), "status": "checked",
              "as_of": days[-1], "current_from": cur_from, "reference_from": ref_from,
              "mae_current": float(mae_cur), "mae_reference": float(mae_ref), "mae_up": mae_up,
              "drifted": drifted, "model": model}
    out = Path(report_dir or ROOT / "data" / "reports")
    out.mkdir(parents=True, exist_ok=True)
    snapshot.save_html(str(out / f"drift-{source}-{days[-1]}.html"))
    result["report"] = str(out / f"drift-{source}-{days[-1]}.html")
    if log:
        from lunch.ml.train import tracking_uri
        mlflow.set_tracking_uri(tracking_uri())
        mlflow.set_experiment("lunch-monitoring")
        with mlflow.start_run(run_name=f"{source}-{days[-1]}"):
            mlflow.set_tags({"source": source, "as_of": days[-1], "drifted": ",".join(drifted),
                             "retrain": str(result["retrain"])})
            mlflow.log_metrics({"mae_current": result["mae_current"], "mae_reference": result["mae_reference"],
                                "drifted_columns": len(drifted)})
    return result


def experiment(out_dir=None, days: int = 400, warmup: int = 120, drift_at: int = 220, every: int = 20,
               seed_: int = 3, team_size: int = 6) -> dict:
    """드리프트 주입 실험: 가상 팀을 돌리다 warmup일에 첫 모델을 올리고, drift_at일에 숨은 취향을 바꾼다.
    every일마다 재학습 파이프라인(감시 포함)을 돌려 감지→재학습→복구를 기록한다. MLflow도 실험 폴더에 따로 둔다."""
    out = Path(out_dir or ROOT / "data" / "reports" / "drift_experiment")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    os.environ["MLFLOW_TRACKING_URI"] = f"sqlite:///{(out / 'mlflow.db').as_posix()}"  # 실제 레지스트리와 섞지 않는다
    from lunch.pipeline import retrain
    from lunch.predictor.lgbm import load_champion
    from lunch.simulate import simulate

    db, log = out / "sim.db", []

    def hook(conn, i, day):
        if i < warmup:
            return None
        res = retrain(db=str(db), source="sim", min_new=10 ** 9, gate_days=60, artifact_dir=str(out / "mlruns"),
                      report_dir=str(out / "reports"))
        m = res.get("monitor", {})
        log.append({"i": i, "day": day, "status": res["status"], "version": res.get("version"),
                    "mae_current": m.get("mae_current"), "mae_reference": m.get("mae_reference"),
                    "drifted": m.get("drifted", []), "retrain": m.get("retrain"),
                    "offline": res.get("offline"), "system": res.get("system")})
        return load_champion("sim") if res["status"] == "promoted" else None

    summary = simulate(db, days=days, team_size=team_size, seed_=seed_, drift_at=drift_at, hook=hook, every=every)
    conn = connect(db)
    df = window_frame(conn, "sim")
    conn.close()
    all_days = sorted(df["day"].unique())
    result = {"summary": summary, "drift_day": all_days[drift_at] if drift_at < len(all_days) else None,
              "checks": log}
    (out / "log.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    plot(df, result, out / "drift_experiment.png")
    return result


def plot(df: pd.DataFrame, result: dict, path: Path) -> None:
    """날짜별 예측 오차(20일 이동 평균)와 드리프트 주입·감지·승격 시점."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Malgun Gothic", "DejaVu Sans"]  # Windows 한글 글꼴, 없으면 기본
    daily = df.assign(err=df["residual"].abs()).groupby("day")["err"].mean()
    x = pd.to_datetime(daily.index)
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(x, daily.rolling(20, min_periods=5).mean(), color="#3b6ea5", label="예측 오차 (MAE, 20일 이동 평균)")
    if result["drift_day"]:
        ax.axvline(pd.to_datetime(result["drift_day"]), color="#c0392b", ls="--", label="취향 변화 주입")
    for c in result["checks"]:
        if c["retrain"]:
            ax.axvline(pd.to_datetime(c["day"]), color="#e67e22", alpha=0.4, lw=1)
        if c["status"] == "promoted":
            ax.scatter(pd.to_datetime(c["day"]), daily.rolling(20, min_periods=5).mean().get(c["day"], None) or 0,
                       color="#27ae60", zorder=3, s=40)
    ax.plot([], [], color="#e67e22", alpha=0.4, label="드리프트 감지")
    ax.scatter([], [], color="#27ae60", label="새 모델 승격")
    ax.set_ylabel("MAE (별점)")
    ax.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
