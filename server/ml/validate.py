"""학습 데이터 검사 (Evidently): 학습 직전에 학습 표가 망가지지 않았는지 본다.

DB에 들어가는 값(별점 1~5, 사람마다 별점 하나)은 API와 DB 제약이 이미 막는다. 여기서는 별점과 예측 기록을 이어 붙이고
피처를 계산하는 과정에서 생기는 고장을 막는다: 칸이 통째로 비거나, 값이 뜻에 맞지 않는 범위로 나가거나, 행이 겹치는 경우.
- 값 범위: 칸의 뜻으로 정한 고정 범위 (걷는 시간 ≥ 0, 평균 별점 1~5 등)
- 빈 값 비율: 지금 champion이 학습한 데이터와 비교. 처음 가는 식당의 days_since처럼 원래 비는 칸이 있어 고정 기준을 못 쓴다
Evidently가 기준 데이터로 자동 생성하는 검사(±10%)는 별점이 쌓이며 자연히 커지는 값까지 실패로 봐서 쓰지 않는다
(데모 데이터 정상 상태에서 314개 중 59개 실패, docs/troubleshooting.md 47번).
"""
import tempfile
import warnings
from pathlib import Path

import pandas as pd

from server.ml import registry
from server.ml.features import CATEGORICAL, FEATURE_VERSION, NUMERIC, TAGS
from server.storage.db import ROOT

TRAINING_FILE = "training_data.parquet"  # 학습 run에 남기는 학습 표 (다음 검사의 기준, 학습 데이터 재현)
MISSING_SLACK = 0.2  # 빈 값 비율이 기준 데이터보다 이만큼(20%p) 넘게 늘면 실패

MEANS = ["u_mean", "ur_mean", "uc_mean", "r_mean", "ut_mean"]
BOUNDS = ({c: (1, 5) for c in MEANS + ["rule_score", "satisfaction"]}
          | {c: (0, None) for c in ["walk_min", "price", "wanted_match", "avoided", "walk_limit", "days_since",
                                    "u_n", "ur_n", "uc_n", "r_n"]}
          | {c: (0, 1) for c in ["has_input"] + [f"tag_{t}" for t in TAGS]})


class DataCheckError(ValueError):
    pass


def check(df: pd.DataFrame, reference: pd.DataFrame | None = None, report_path=None) -> dict:
    """{"passed", "failed": [실패한 검사 설명], "tests", "report"}. df는 피처 + satisfaction + day."""
    from evidently import DataDefinition, Dataset, Report
    from evidently.metrics import DuplicatedRowCount, MaxValue, MinValue, MissingValueCount
    from evidently.tests import Reference, eq, gte, lte

    numeric = NUMERIC + ["satisfaction"]
    metrics = [DuplicatedRowCount(tests=[eq(0)])]
    for col, (low, high) in BOUNDS.items():
        if df[col].notna().any():  # 통째로 빈 칸은 빈 값 검사가 잡는다
            metrics.append(MinValue(column=col, tests=[gte(low)]))
            if high is not None:
                metrics.append(MaxValue(column=col, tests=[lte(high)]))
    if reference is not None:
        metrics += [MissingValueCount(column=c, share_tests=[lte(Reference(absolute=MISSING_SLACK))]) for c in numeric]
    definition = DataDefinition(numerical_columns=numeric, categorical_columns=CATEGORICAL)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        snapshot = Report(metrics).run(Dataset.from_pandas(df, data_definition=definition),
                                       None if reference is None else Dataset.from_pandas(reference, data_definition=definition))
    tests = snapshot.dict()["tests"]
    failed = [t["description"] for t in tests if t["status"] != "SUCCESS"]
    out = {"passed": not failed, "failed": failed, "tests": len(tests), "reference": reference is not None}
    if report_path:
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        snapshot.save_html(str(report_path))
        out["report"] = str(report_path)
    return out


def champion_training_data(source: str) -> pd.DataFrame | None:
    """지금 champion이 학습한 표. champion이 없거나, 표를 남기기 전 모델이거나, 피처 목록이 바뀌었으면 None."""
    try:
        version = registry.alias_version(source, registry.CHAMPION)
        mv = registry.client().get_model_version(registry.model_name(source), version)
        if mv.tags.get("feature_version") != FEATURE_VERSION:
            return None
        import mlflow
        with tempfile.TemporaryDirectory() as tmp:
            return pd.read_parquet(mlflow.artifacts.download_artifacts(run_id=mv.run_id, artifact_path=TRAINING_FILE,
                                                                       dst_path=tmp))
    except Exception:
        return None


def validate(df: pd.DataFrame, source: str, day: str, report_dir=None) -> dict:
    """학습 전 검사. 실패하면 DataCheckError (재학습 예약이 실패로 끝나 운영 알림이 가고 champion은 그대로)."""
    reference = champion_training_data(source)
    result = check(df, reference, Path(report_dir or ROOT / "data" / "reports") / f"data-check-{source}-{day}.html")
    if not result["passed"]:
        raise DataCheckError(f"학습 데이터 검사 실패 {len(result['failed'])}건 → 학습 안 함: "
                             + " / ".join(result["failed"][:5]) + f" (리포트 {result['report']})")
    return result
