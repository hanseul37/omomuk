"""7단계 모니터링: 최근 구간의 예측 오차(예상 만족도 vs 실제 별점)와 입력 분포를 바로 앞 기준 구간과 비교한다.

오차가 크게 늘었거나 잔차 분포가 바뀌면 retrain=True. 재학습 파이프라인(pipeline.py)이 이 값을 보고
새 데이터 양과 상관없이 재학습한다. 분포 비교와 HTML 리포트는 Evidently, 수치는 MLflow(lunch-monitoring)에 남는다.

  uv run lunch monitor check                  지금 DB 점검 → data/reports/drift-<날짜>.html
  uv run lunch monitor experiment             드리프트 주입 실험 → data/reports/drift_experiment/
"""
import json
import math
import os
import shutil
import warnings
from collections import Counter
from pathlib import Path

import mlflow
import pandas as pd

from server.ml.features import FEATURE_VERSION, FEATURES, FeatureBuilder, load_row
from server.ml.train import day_inputs
from server.preferences import wanted_tags
from server.storage.db import ROOT, connect, init_db, recreate_database

MAE_RATIO = 1.25   # 최근 오차가 기준 구간의 이 배수를 넘으면 재학습
TRIGGER_COLUMNS = {"residual", "satisfaction"}  # 이 열의 분포가 바뀌면 재학습 (나머지 입력 드리프트는 기록만)
COLUMNS = ["weather", "category", "walk_min", "has_input", "wanted_n", "predicted", "satisfaction", "residual"]


def window_frame(conn, source: str, since: str = "", before: str = "9999") -> pd.DataFrame:
    """결과 식당에 대한 (예측, 실제 별점)과 그날 입력. 하루·사람당 한 행."""
    rows = conn.execute(
        "SELECT substr(n.created_at, 1, 10) AS day, f.user_id, f.satisfaction, p.predicted_score, p.model_version, "
        "n.context, r.category, t.walk_min, d.answers FROM feedback f "
        "JOIN negotiations n ON n.id = f.negotiation_id "
        "JOIN predictions p ON p.negotiation_id = f.negotiation_id AND p.user_id = f.user_id "
        "AND p.restaurant_id = n.result_restaurant_id AND p.role = 'serve' "
        "JOIN restaurants r ON r.id = n.result_restaurant_id "
        "JOIN team_restaurants t ON t.restaurant_id = r.id AND t.team_id = n.team_id "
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


def same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, (int, float)) or isinstance(b, float) and isinstance(a, (int, float)):
        return (math.isnan(a) and math.isnan(b)) or abs(a - b) < 1e-9
    return a == b


def feature_skew(conn, source: str, since: str = "", before: str = "9999", limit: int = 300) -> dict:
    """training-serving skew: 예측할 때 기록한 피처와 지금 같은 날짜 기준으로 다시 계산한 피처가 다른 비율.
    메뉴판·태그를 고쳤거나 피처 코드가 바뀌면 생긴다. 학습은 기록값을 쓰므로, 이 값은 '다시 계산하면 틀어졌을' 정도다."""
    rows = conn.execute(
        "SELECT substr(n.created_at, 1, 10) AS day, n.id AS nid, n.context, p.user_id, p.restaurant_id, p.features "
        "FROM predictions p JOIN negotiations n ON n.id = p.negotiation_id AND n.result_restaurant_id = p.restaurant_id "
        "WHERE p.role = 'serve' AND p.feature_version = ? AND n.source = ? AND substr(n.created_at, 1, 10) >= ? "
        "AND substr(n.created_at, 1, 10) < ? ORDER BY n.created_at DESC LIMIT ?",
        (FEATURE_VERSION, source, since, before, limit)).fetchall()[::-1]  # 최근 것부터 고르고, 날짜순으로 다시 계산
    if not rows:
        return {"checked": 0, "skew_rate": 0.0, "features": {}}
    fb, diffs, bad = FeatureBuilder(conn, source), Counter(), 0
    for r in rows:
        notes = dict(conn.execute("SELECT user_id, note FROM daily_notes WHERE negotiation_id = ?", (r["nid"],)).fetchall())
        ctx = json.loads(r["context"]) | {"date": r["day"], "notes": notes, "answers": day_inputs(conn, r["day"])}
        now = fb.rows([r["user_id"]], [r["restaurant_id"]], ctx)[(r["user_id"], r["restaurant_id"])]
        then = load_row(r["features"])
        changed = [k for k in FEATURES if not same(then.get(k), now.get(k))]
        bad += bool(changed)
        diffs.update(changed)
    return {"checked": len(rows), "skew_rate": bad / len(rows), "features": dict(diffs.most_common(5))}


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
    days = sorted(df["day"].unique())
    skew = feature_skew(conn, source, since=days[-current_days] if len(days) >= current_days else "",
                        before=as_of or "9999")
    conn.close()
    if len(days) < current_days:
        return {"retrain": False, "status": "insufficient", "days": len(days), "skew": skew}
    cur_from = days[-current_days]
    cur = df[df["day"] >= cur_from]
    model = cur["model_version"].iloc[-1]
    ref_days = sorted(df[(df["day"] < cur_from) & (df["model_version"] == model)]["day"].unique())[-reference_days:]
    if len(ref_days) < 10:
        return {"retrain": False, "status": "insufficient", "days": len(days), "model": model, "skew": skew}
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
              "drifted": drifted, "model": model, "skew": skew}
    out = Path(report_dir or ROOT / "data" / "reports")
    out.mkdir(parents=True, exist_ok=True)
    snapshot.save_html(str(out / f"drift-{source}-{days[-1]}.html"))
    result["report"] = str(out / f"drift-{source}-{days[-1]}.html")
    if log:
        from server.ml.registry import tracking_uri
        mlflow.set_tracking_uri(tracking_uri())
        mlflow.set_experiment("lunch-monitoring")
        with mlflow.start_run(run_name=f"{source}-{days[-1]}"):
            mlflow.set_tags({"source": source, "as_of": days[-1], "drifted": ",".join(drifted),
                             "retrain": str(result["retrain"])})
            mlflow.log_metrics({"mae_current": result["mae_current"], "mae_reference": result["mae_reference"],
                                "drifted_columns": len(drifted), "feature_skew_rate": skew["skew_rate"]})
    return result


def experiment(out_dir=None, days: int = 400, warmup: int = 120, drift_at: int = 220, every: int = 20,
               seed_: int = 3, team_size: int = 6, drift_aware: bool = True) -> dict:
    """드리프트 주입 실험: 가상 팀을 돌리다 warmup일에 첫 모델을 올리고, drift_at일에 숨은 취향을 바꾼다.
    every일마다 재학습 파이프라인(감시 포함)을 돌려 감지→재학습→복구를 기록한다. MLflow도 실험 폴더에 따로 둔다."""
    out = Path(out_dir or ROOT / "data" / "reports" / "drift_experiment")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    # 실제 레지스트리와 섞지 않게 MLflow도 실험 전용 데이터베이스를 쓴다. 이름을 실험마다 다르게 하는 이유:
    # MLflow는 주소별로 "테이블 준비됨"을 프로세스 안에 캐시해서, 같은 이름을 지우고 다시 만들면 빈 DB를 못 알아본다 (compare).
    name = f"mlflow_drift_{seed_}_{'aware' if drift_aware else 'base'}"
    os.environ["MLFLOW_TRACKING_URI"] = recreate_database(name, template="template0").replace(
        "postgresql://", "postgresql+psycopg://", 1)
    from server.pipeline import retrain
    from server.predictor.shadow import with_shadow
    from server.simulate import simulate

    db, log = "lunch_drift_exp", []

    def hook(conn, i, day):
        if i < warmup:
            return None
        res = retrain(db=str(db), source="sim", min_new=10 ** 9, gate_days=60, artifact_dir=str(out / "mlruns"),
                      report_dir=str(out / "reports"), shadow_min=20, drift_aware=drift_aware)
        m, review = res.get("monitor", {}), res.get("shadow_review", {})
        log.append({"i": i, "day": day, "status": res["status"], "version": res.get("version"),
                    "mae_current": m.get("mae_current"), "mae_reference": m.get("mae_reference"),
                    "drifted": m.get("drifted", []), "retrain": m.get("retrain"),
                    "offline": res.get("offline"), "system": res.get("system"), "shadow_review": review})
        # 모델·별칭이 바뀌었으면 champion(+ shadow)으로 예측기를 새로 만든다
        changed = res["status"] in ("promoted", "shadow") or review.get("status") in ("promoted", "dropped")
        return with_shadow(conn, "sim") if changed else None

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


def drift_metrics(result: dict) -> dict:
    """실험 하나의 성적: 변화 뒤 평균 오차, 새 모델로 바뀌기까지 걸린 날, 바뀐 뒤 오차, 변화 전 잘못된 경보 수.
    오차는 감시가 잰 최근 20일 MAE. 바뀐 날은 변화 뒤 처음 champion이 된 날(바로 승격이든 shadow 판정이든)."""
    from datetime import date
    dd, checks = result["drift_day"], result["checks"]
    post = [c for c in checks if c["day"] > dd and c["mae_current"] is not None]
    swap = next((c["day"] for c in checks if c["day"] >= dd and (
        c["status"] == "promoted" or (c.get("shadow_review") or {}).get("status") == "promoted")), None)
    after = [c["mae_current"] for c in post if swap and c["day"] > swap]
    # 첫 모델을 올린 첫 점검은 비교할 기준이 없어 뺀다
    before = [c for c in checks[1:] if c["day"] < dd and c["mae_current"] is not None]
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    return {"post_mae": mean([c["mae_current"] for c in post]),
            "days_to_swap": (date.fromisoformat(swap) - date.fromisoformat(dd)).days if swap else None,
            "after_swap_mae": mean(after), "false_alarms": sum(bool(c["retrain"]) for c in before)}


def compare(seeds: list[int], every: int = 20, out_dir=None) -> dict:
    """드리프트 대응 정책 비교: baseline(감지 즉시 평소 관문으로 재학습) vs drift_aware(바뀐 뒤 데이터가 쌓이면
    그 안에서 학습·채점). seed마다 둘 다 돌려 MLflow(lunch-drift-compare)에 run 하나씩 남기고,
    결과표를 experiments/drift_compare/에 쓴다 (커밋해서 근거로 남긴다)."""
    import subprocess
    from datetime import datetime
    from server.ml.registry import tracking_uri
    out = Path(out_dir or ROOT / "experiments" / "drift_compare")
    out.mkdir(parents=True, exist_ok=True)
    saved_uri = os.environ.get("MLFLOW_TRACKING_URI")  # experiment()가 실험 전용 MLflow로 바꿔 놓는다
    rows = []
    for seed in seeds:
        for policy in ("baseline", "drift_aware"):
            res = experiment(out_dir=ROOT / "data" / "reports" / "drift_compare" / f"{policy}_{seed}", seed_=seed,
                             every=every, drift_aware=policy == "drift_aware")
            rows.append({"policy": policy, "seed": seed, **drift_metrics(res)})
            if saved_uri is None:
                os.environ.pop("MLFLOW_TRACKING_URI", None)
            else:
                os.environ["MLFLOW_TRACKING_URI"] = saved_uri
            try:  # MLflow 서버가 없어도 결과 파일은 남긴다
                mlflow.set_tracking_uri(tracking_uri())
                mlflow.set_experiment("lunch-drift-compare")
                with mlflow.start_run(run_name=f"{policy} seed {seed}"):
                    mlflow.log_params({"policy": policy, "seed": seed, "every": every})
                    mlflow.log_metrics({k: float(v) for k, v in rows[-1].items()
                                        if k not in ("policy", "seed") and v is not None})
            except Exception as e:
                print(f"MLflow 기록은 건너뛰어요: {e}")
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "server"], cwd=ROOT, capture_output=True, text=True).stdout)
    summary = {"commit": commit + ("+수정 중" if dirty else ""), "ran_at": datetime.now().isoformat(timespec="minutes"),
               "seeds": seeds, "every": every, "rows": rows}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "summary.md").write_text(compare_table(summary), encoding="utf-8")
    return summary


def compare_table(summary: dict) -> str:
    fmt = lambda v, d=3: "-" if v is None else (f"{v:.{d}f}" if isinstance(v, float) else str(v))
    by = {(r["policy"], r["seed"]): r for r in summary["rows"]}
    lines = [f"# 드리프트 대응 정책 비교", "",
             f"코드 `{summary['commit']}` · {summary['ran_at']} · 재학습 점검 간격 {summary['every']}일 · "
             f"재현: `uv run lunch monitor compare --seeds {','.join(map(str, summary['seeds']))} --every {summary['every']}`", "",
             "| seed | 변화 뒤 평균 오차 (baseline → drift_aware) | 교체까지 (일) | 교체된 뒤 오차 | 잘못된 경보 |",
             "|---|---|---|---|---|"]
    for s in summary["seeds"]:
        a, b = by[("baseline", s)], by[("drift_aware", s)]
        lines.append(f"| {s} | {fmt(a['post_mae'])} → {fmt(b['post_mae'])} | "
                     f"{fmt(a['days_to_swap']) if a['days_to_swap'] is not None else '교체 안 됨'} → "
                     f"{fmt(b['days_to_swap']) if b['days_to_swap'] is not None else '교체 안 됨'} | "
                     f"{fmt(a['after_swap_mae'])} → {fmt(b['after_swap_mae'])} | {a['false_alarms']} → {b['false_alarms']} |")
    for p in ("baseline", "drift_aware"):
        rs = [r for r in summary["rows"] if r["policy"] == p]
        swapped = [r["days_to_swap"] for r in rs if r["days_to_swap"] is not None]
        lines.append("")
        lines.append(f"- **{p}**: 변화 뒤 평균 오차 {fmt(sum(r['post_mae'] for r in rs) / len(rs))}, "
                     f"교체 {len(swapped)}/{len(rs)} (가장 늦게 {max(swapped) if swapped else '-'}일)")
    return "\n".join(lines) + "\n"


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
        if c["status"] == "shadow":
            ax.scatter(pd.to_datetime(c["day"]), daily.rolling(20, min_periods=5).mean().get(c["day"], None) or 0,
                       facecolors="none", edgecolors="#27ae60", zorder=3, s=40)
        if c["status"] == "promoted" or (c.get("shadow_review") or {}).get("status") == "promoted":
            ax.scatter(pd.to_datetime(c["day"]), daily.rolling(20, min_periods=5).mean().get(c["day"], None) or 0,
                       color="#27ae60", zorder=3, s=40)
    ax.plot([], [], color="#e67e22", alpha=0.4, label="드리프트 감지")
    ax.scatter([], [], facecolors="none", edgecolors="#27ae60", label="shadow 배포")
    ax.scatter([], [], color="#27ae60", label="새 모델 승격")
    ax.set_ylabel("MAE (별점)")
    ax.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


# ---------- 운영 LLM 품질 ----------
LLM_ALERT = {"fallback_rate": 0.15, "api_error_rate": 0.1}  # 넘으면 운영 알림 (평가 기준값의 대체율은 약 1%)


def llm_quality(conn, since: str = "", negotiation_id: int | None = None) -> dict:
    """운영 협상(source=real)에서 실제 LLM이 쓴 발언 차례의 품질. 오프라인 평가(lunch eval)와 같은 지표를 실데이터로 본다.
    {turns, fallback_rate(형식), api_error_rate, first_pass_rate, avg_attempts, tokens, latency_ms,
     violations: 규칙 발언으로 대체된 차례의 마지막 위반 종류별 수}"""
    rows = conn.execute(
        "SELECT m.attempts, m.fallback, m.violation, m.tokens_in + m.tokens_out AS tokens, m.latency_ms FROM messages m "
        "JOIN negotiations n ON n.id = m.negotiation_id WHERE n.source = 'real' AND m.attempts IS NOT NULL "
        "AND m.created_at >= ?" + (" AND m.negotiation_id = ?" if negotiation_id else ""),
        (since, negotiation_id) if negotiation_id else (since,)).fetchall()
    n = len(rows)
    if not n:
        return {"turns": 0}
    llm = [r for r in rows if r["fallback"] != "api"]  # API 실패는 LLM 품질과 따로 센다
    return {"turns": n,
            "fallback_rate": sum(r["fallback"] == "format" for r in llm) / max(1, len(llm)),
            "api_error_rate": (n - len(llm)) / n,
            "first_pass_rate": sum(r["attempts"] == 1 and not r["fallback"] for r in llm) / max(1, len(llm)),
            "avg_attempts": sum(r["attempts"] for r in llm) / max(1, len(llm)),
            "tokens": sum(r["tokens"] for r in rows),
            "latency_ms": sorted(r["latency_ms"] for r in rows)[n // 2],
            "violations": dict(Counter(r["violation"] for r in llm if r["fallback"] == "format").most_common())}


def llm_alerts(q: dict) -> list[str]:
    return [f"{k} {q[k]:.0%} (기준 {v:.0%})" for k, v in LLM_ALERT.items() if q.get("turns") and q[k] > v]
