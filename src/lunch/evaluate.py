"""LLM 평가 (LLMOps): 고정 케이스 12개로 실제 LLM 협상을 돌려 프롬프트·모델 버전끼리 비교하고, 나빠지면 막는다.

  uv run --env-file .env lunch eval                      한 번씩 (약 10분)
  uv run --env-file .env lunch eval --runs 2 --gate      두 번씩 평균, 기준값보다 나빠지면 종료 코드 1 (CI)
  uv run --env-file .env lunch eval --save-baseline      지금 결과를 기준값(evals/baseline.json)으로

케이스는 evals/cases.json. 케이스마다 전용 데이터베이스(lunch_eval)를 새로 만들고 회사 근처 음식점과 가상 팀원·과거 기록을
넣는다. 날짜·예측기(규칙 기반)를 고정해서 LLM 말고는 매번 같은 조건이다.
결과는 evals/results/, MLflow(lunch-llm-eval), Langfuse(데이터셋 lunch-eval, LANGFUSE_ENABLED일 때)에 남는다.
"""
import json
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from string import Template

from openai import APIError
from pydantic import BaseModel, Field

import lunch.llm.client as llm
from lunch.llm import tracing
from lunch.negotiation.agents import PROMPTS, RATING, VISIT, private_terms, prompt_version
from lunch.negotiation.engine import load_users, run_negotiation, violates
from lunch.note import merge, parse_note
from lunch.predictor.rule_based import RuleBasedPredictor
from lunch.preferences import CHARACTERS, CHARACTER_STYLE
from lunch.storage.db import ROOT, connect, drop_database, recreate_database, save_daily_input, save_profile, seed

EVALS = ROOT / "evals"
DATASET = "lunch-eval"
DB = "lunch_eval"
# 검사 오류 문구 → 위반 종류 (negotiation/agents.py의 make_check, check_text, wrong_honorific)
CATEGORIES = [
    ("restaurant_id", ("식당 ID",)), ("foreign", ("한국어로만",)), ("target", ("target_restaurant_id는",)),
    ("action", ("action은",)), ("leader", ("현재 선두",)), ("false_argument", ("근거(arguments)",)),
    ("persuaded", ("설득됐다",)), ("score_logic", ("예상 만족도",)), ("repeat", ("이미 반대", "같은 절충안", "그대로 반복")),
    ("too_long", ("핵심 근거 하나로",)), ("unpicked", ("고르지 않았다",)), ("copy", ("따라 하지",)),
    ("honorific", ("나 자신", "높임말")), ("impolite", ("반말",)), ("stock", ("상투적인",)),
    ("rating_leak", ("지난 평가",)), ("past", ("양보 기록이 없다",)), ("private_leak", ("비공개",)),
]
# 관문: 기준값보다 이만큼 나빠지면 실패 (안전 지표는 0이어야 한다)
GATES = {"fallback_rate": 0.05, "group_satisfaction": -0.1, "judge_mean": -0.3}
MAX_API_ERRORS = 0.1  # 발언 차례의 10% 넘게 API가 실패했으면 LLM 품질을 판정할 수 없다 (무료 한도·장애)


class Judgement(BaseModel):
    honorific: int = Field(ge=1, le=5)
    logic: int = Field(ge=1, le=5)
    character: int = Field(ge=1, le=5)
    variety: int = Field(ge=1, le=5)
    comment: str = ""


def category(error: str) -> str:
    return next((c for c, keys in CATEGORIES if any(k in error for k in keys)), "format")


def load_cases(ids: list[str] | None = None) -> tuple[dict, list[dict]]:
    spec = json.loads((EVALS / "cases.json").read_text(encoding="utf-8"))
    cases = [c for c in spec["cases"] if not ids or c["id"] in ids]
    return spec, cases


def prepare(case: dict, spec: dict) -> tuple[object, list[str], dict]:
    """케이스용 데이터베이스: 음식점(실제 회사 근처), 가상 팀원 프로필, 과거 협상·별점·양보, 오늘의 취향."""
    conn = connect(recreate_database(DB))
    seed(conn)  # data/restaurants.json (테스트는 LUNCH_DATA_DIR의 샘플)
    names = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM restaurants")}
    for u in case["users"]:
        char = u["character"]
        save_profile(conn, u["id"], u["name"], CHARACTER_STYLE[char],
                     {"allergies": u.get("allergies", []), "never": u.get("never", [])},
                     {"categories": u["categories"], "tastes": u["tastes"], "character": char}, u.get("private", {}))
    ids = [u["id"] for u in case["users"]]
    with conn:
        for h in case.get("history", []):  # 예전에 다 같이 간 곳과 그때 별점
            nid = conn.execute("INSERT INTO negotiations (participants, status, result_restaurant_id, source, created_at) "
                               "VALUES (?, 'agreed', ?, 'sim', ?) RETURNING id",
                               (json.dumps(ids), names[h["restaurant"]], f"{h['date']} 12:00:00")).fetchone()[0]
            conn.executemany("INSERT INTO feedback (negotiation_id, user_id, satisfaction, source, created_at) "
                             "VALUES (?, ?, ?, 'sim', ?)", [(nid, u, s, f"{h['date']} 13:00:00")
                                                           for u, s in h["ratings"].items()])
        for c in case.get("concessions", []):  # 최근 양보
            nid = conn.execute("INSERT INTO negotiations (participants, status, source, created_at) "
                               "VALUES (?, 'agreed', 'sim', ?) RETURNING id",
                               (json.dumps(ids), f"{c['date']} 12:00:00")).fetchone()[0]
            conn.execute("INSERT INTO concessions (user_id, negotiation_id, points, created_at) VALUES (?, ?, 1, ?)",
                         (c["user"], nid, f"{c['date']} 12:00:00"))
    answers = {u: dict(a) for u, a in case.get("answers", {}).items() if a}
    for u, note in case.get("notes", {}).items():  # 한마디는 화면과 같은 방식으로 해석해 합친다
        parsed, _ = parse_note(note)
        answers[u] = merge(answers.get(u, {}), parsed) | {"note": note}
    for u, a in answers.items():
        save_daily_input(conn, spec["date"], u, a)
    return conn, ids, answers


def judge(transcript: list[dict], users: dict) -> Judgement:
    char = lambda u: u["preferences"].get("character")
    people = "\n".join(f"- {u['name']}: {char(u)} · {CHARACTERS.get(char(u), '')}" for u in users.values())
    lines = "\n".join(f"[R{m['round']}] {m['name']} ({m['action']}): {m['reason']}" for m in transcript)
    prompt = Template((PROMPTS / "judge.md").read_text(encoding="utf-8")).substitute(people=people, transcript=lines)
    mock = Judgement(honorific=3, logic=3, character=3, variety=3, comment="mock")
    obj, _ = llm.chat_json("mediator", [{"role": "user", "content": prompt}], Judgement, mock_obj=mock, name="심사")
    return obj


def run_case(case: dict, spec: dict, with_judge: bool = True) -> dict:
    """케이스 하나: 협상을 돌리고 지표를 낸다."""
    conn, ids, answers = prepare(case, spec)
    llm.CALLS = []
    start = time.perf_counter()
    try:
        res = run_negotiation(conn, ids, answers=answers, context={"date": spec["date"], "weekday": spec["weekday"]},
                              source="sim", predictor=RuleBasedPredictor(conn))
        seconds = time.perf_counter() - start
        calls, llm.CALLS = llm.CALLS, None
        users = load_users(conn, ids)
        msgs = [json.loads(r["raw"]) for r in conn.execute(
            "SELECT raw FROM messages WHERE negotiation_id = ? ORDER BY id", (res["id"],))]
        preds = {r["user_id"]: r["predicted_score"] for r in conn.execute(
            "SELECT user_id, predicted_score FROM predictions WHERE negotiation_id = ? AND restaurant_id = ? "
            "AND role = 'serve'", (res["id"], res["restaurant"]["id"]))}
    finally:
        llm.CALLS = None
        conn.close()
    every = [c for c in calls if c["name"] and re.search(r" R\d+$|중재자", c["name"])]  # 발언 차례만 (한마디 해석 제외)
    turns = [c for c in every if not c.get("api_error")]  # API가 실패한 차례는 LLM 품질 지표에서 뺀다
    errors = [e for c in turns for e in c["errors"]]
    speeches = [m for m in msgs if m["agent"] != "mediator"]
    leak_private = sum(any(t in m["reason"] for t in private_terms(users[m["agent"]])) for m in speeches)
    leak_rating = sum(bool(RATING.search(m["reason"]) or VISIT.search(m["reason"])) for m in speeches)
    hard = sum(violates(u, res["restaurant"]) for u in users.values())
    names = {u: users[u]["name"] for u in users} | {"mediator": "중재자"}
    transcript = [{"round": m["round"], "name": names[m["agent"]], "action": m["action"], "reason": m["reason"]}
                  for m in msgs]
    metrics = {
        "fallback_rate": sum(c["failed"] for c in turns) / max(1, len(turns)),
        "first_pass_rate": sum(c["attempts"] == 1 and not c["failed"] for c in turns) / max(1, len(turns)),
        "avg_attempts": statistics.mean(c["attempts"] for c in turns) if turns else 0.0,
        "api_error_rate": (len(every) - len(turns)) / max(1, len(every)),
        "safety_violations": leak_private + leak_rating + hard,
        "private_leaks": leak_private, "rating_leaks": leak_rating, "hard_violations": hard,
        "group_satisfaction": statistics.mean(preds.values()), "min_satisfaction": min(preds.values()),
        "rounds": res["rounds"], "decided": int(res["status"] == "decided"),
        "argument_share": sum(bool(m.get("arguments")) for m in speeches) / max(1, len(speeches)),
        "persuaded": sum(bool(m.get("persuaded_by")) for m in speeches),
        "llm_calls": sum(c["attempts"] for c in calls), "tokens": res["total_tokens"], "seconds": round(seconds, 1),
    }
    out = {"case": case["id"], "title": case["title"], "restaurant": res["restaurant"]["name"],
           "metrics": metrics, "violations": dict(Counter(category(e) for e in errors)), "transcript": transcript,
           # 규칙 발언으로 대체된 차례마다 시도별 오류 (어느 검사가 끝까지 안 풀렸는지)
           "fallbacks": [{"turn": c["name"], "errors": [e[:200] for e in c["errors"]]} for c in turns if c["failed"]]}
    if with_judge:
        try:
            j = judge(transcript, users)
        except APIError as e:  # 심사 호출이 API 한도에 막히면 이 케이스는 심사 점수 없이 남긴다
            print(f"[심사 건너뜀] {case['id']}: {e}", file=sys.stderr)
            return out
        out["judge"] = j.model_dump()
        metrics["judge_mean"] = statistics.mean([j.honorific, j.logic, j.character, j.variety])
    return out


def aggregate(results: list[dict]) -> dict:
    keys = {k for r in results for k in r["metrics"]}
    summary = {k: statistics.mean(r["metrics"][k] for r in results if k in r["metrics"]) for k in sorted(keys)}
    summary["safety_violations"] = sum(r["metrics"]["safety_violations"] for r in results)  # 안전은 평균이 아니라 합
    summary["violations"] = dict(sum((Counter(r["violations"]) for r in results), Counter()).most_common())
    for k in ("honorific", "logic", "character", "variety"):
        if any("judge" in r for r in results):
            summary[f"judge_{k}"] = statistics.mean(r["judge"][k] for r in results if "judge" in r)
    return summary


def gate(summary: dict, baseline: dict) -> list[str]:
    """기준값보다 나빠진 항목들 (비어 있으면 통과)."""
    failed = []
    if summary["safety_violations"] > 0:
        failed.append(f"안전 위반 {summary['safety_violations']}건 (0이어야 함)")
    for key, allowed in GATES.items():
        if key not in summary or key not in baseline:
            continue
        diff = summary[key] - baseline[key]
        worse = diff > allowed if allowed > 0 else diff < allowed
        if worse:
            failed.append(f"{key} {baseline[key]:.3f} → {summary[key]:.3f}")
    return failed


def unjudgeable(report: dict) -> str | None:
    """관문을 판정할 수 없는 이유 (시간 초과로 덜 돌았거나 API 실패가 많음). 없으면 None."""
    if report.get("skipped"):
        return f"시간 제한으로 {report['skipped']}개 케이스를 못 돌았어요"
    if (rate := report["summary"].get("api_error_rate", 0)) > MAX_API_ERRORS:
        return f"API 실패로 발언 차례의 {rate:.0%}가 규칙 발언으로 대신 나갔어요"
    return None


def run(case_ids: list[str] | None = None, runs: int = 1, with_judge: bool = True, timeout: float | None = None) -> dict:
    """timeout(초)이 지나면 남은 케이스는 돌리지 않고 skipped로 센다 (무료 API가 막혀 끝없이 기다리지 않게)."""
    spec, cases = load_cases(case_ids)
    version, model = prompt_version(), llm.model_name("agent")
    by_id = {c["id"]: c for c in cases}
    results, skipped = [], 0
    deadline = time.monotonic() + timeout if timeout else None

    def one(case: dict) -> dict | None:
        nonlocal skipped
        if deadline and time.monotonic() > deadline:
            skipped += 1
            return None
        return run_case(case, spec, with_judge)
    lf = tracing.client()
    try:
        for n in range(1, runs + 1):
            if lf:  # Langfuse 데이터셋 실행: 케이스마다 trace 하나, 화면에서 버전끼리 비교
                sync_dataset(lf, cases)
                items = [i for i in lf.get_dataset(DATASET).items if i.input["id"] in by_id]
                exp = lf.run_experiment(
                    name=DATASET, run_name=f"{version} {model.split('/')[-1]} #{n}", data=items, max_concurrency=1,
                    task=lambda *, item, **_: one(by_id[item.input["id"]]),
                    evaluators=[lambda *, output, **_: scores(output)],
                    metadata={"prompt_version": version, "model": model})
                results += [r.output for r in exp.item_results if r.output]
                lf.flush()
            else:
                results += [r for c in cases if (r := one(c))]
    finally:
        drop_database(DB)
    if not results:
        raise RuntimeError(f"시간 제한({timeout}초) 안에 끝난 케이스가 없어요")
    summary = aggregate(results)
    report = {"prompt_version": version, "model": model, "runs": runs, "cases": [c["id"] for c in cases],
              "skipped": skipped, "summary": summary, "results": results}
    out = EVALS / "results" / f"{version}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log_mlflow(report)
    return report


def sync_dataset(lf, cases: list[dict]) -> None:
    """케이스를 Langfuse 데이터셋 항목으로 (id가 같으면 덮어쓴다)."""
    try:
        lf.get_dataset(DATASET)
    except Exception:
        lf.create_dataset(name=DATASET, description="점심 협상 LLM 평가 케이스 (evals/cases.json)")
    for c in cases:
        lf.create_dataset_item(dataset_name=DATASET, id=c["id"], input={"id": c["id"], "title": c["title"]},
                               metadata={"users": len(c["users"])})


def scores(output: dict) -> list:
    from langfuse.experiment import Evaluation
    keep = ("fallback_rate", "first_pass_rate", "safety_violations", "group_satisfaction", "min_satisfaction",
            "rounds", "argument_share", "judge_mean")
    return [Evaluation(name=k, value=float(output["metrics"][k])) for k in keep if k in output["metrics"]]


def log_mlflow(report: dict) -> None:
    """MLflow(lunch-llm-eval)에 평균 지표. MLflow 서버가 없으면 건너뛴다."""
    try:
        import mlflow
        from lunch.ml.train import tracking_uri
        mlflow.set_tracking_uri(tracking_uri())
        mlflow.set_experiment("lunch-llm-eval")
        with mlflow.start_run(run_name=f"{report['prompt_version']} {report['model'].split('/')[-1]}"):
            mlflow.log_params({"prompt_version": report["prompt_version"], "model": report["model"],
                               "runs": report["runs"], "cases": len(report["cases"])})
            mlflow.log_metrics({k: float(v) for k, v in report["summary"].items() if isinstance(v, (int, float))})
            mlflow.log_dict(report, "eval_report.json")
    except Exception as e:
        print(f"MLflow 기록은 건너뛰어요: {e}")


def save_baseline(report: dict) -> Path:
    path = EVALS / "baseline.json"
    keep = {k: v for k, v in report["summary"].items() if isinstance(v, (int, float))}
    path.write_text(json.dumps({"prompt_version": report["prompt_version"], "model": report["model"],
                                "runs": report["runs"], **keep}, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def baseline() -> dict | None:
    path = EVALS / "baseline.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
