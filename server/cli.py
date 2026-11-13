import argparse
import sys
from datetime import datetime

import httpx

from server.daily import run_today
from server.negotiation.engine import run_negotiation
from server.kakao import KakaoError, SyncError, import_to, settings, sync
from server.storage.db import connect, data_dir, init_db, seed


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # Windows에서 파이프로 받으면 cp949라 한글이 깨진다
    parser = argparse.ArgumentParser(prog="lunch")
    sub = parser.add_subparsers(dest="cmd", required=True)
    neg = sub.add_parser("negotiate", help="참여자를 직접 지정해 협상한다")
    neg.add_argument("--users", required=True, help="쉼표로 구분한 user_id (예: u_jihoon,u_sua,u_minho)")
    neg.add_argument("--note", action="append", default=[], metavar="USER_ID=한마디", help="오늘의 한마디")
    neg.add_argument("--weather", help="날씨 (예: 비)")
    daily = sub.add_parser("run-today", help="오늘 취향을 입력한 사람들로 협상한다 (작업 스케줄러용)")
    daily.add_argument("--force", action="store_true", help="오늘 이미 돌았어도 테스트 협상으로 다시 돈다 (그날 결과에는 안 들어감)")
    imp = sub.add_parser("import-restaurants", help="카카오 로컬 API로 회사 근처 음식점을 가져온다")
    imp.add_argument("--radius", type=int, help="반경(m). 기본은 LUNCH_RADIUS_M 또는 800")
    imp.add_argument("--retag", action="store_true", help="직접 고친 태그를 버리고 자동 태그로 다시 단다")
    sim = sub.add_parser("simulate", help="가상 팀원으로 협상·만족도 데이터(source=sim)를 만든다 (LLM 호출 없음)")
    sim.add_argument("--days", type=int, default=2000, help="시뮬레이션할 평일 수 (6개월치는 약 130)")
    sim.add_argument("--team", type=int, default=6, help="가상 팀원 수")
    sim.add_argument("--seed", type=int, default=0)
    sim.add_argument("--db", default="lunch_sim", help="결과 데이터베이스 이름. 있으면 지우고 새로 만든다")
    sim.add_argument("--predictor", choices=["rule", "ml"], default="rule",
                     help="ml이면 lunch train으로 등록한 lunch-sim champion 모델로 협상한다")
    dm = sub.add_parser("demo", help="데모 DB: 지금 팀원·식당으로 몇 달 치 가상 협상·별점을 source=real로 채우고 lunch-real을 학습한다")
    dm.add_argument("--db", default="lunch_demo", help="만들 데모 데이터베이스 (있으면 지우고 새로 만든다)")
    dm.add_argument("--team-from", default="lunch", help="팀원·프로필을 가져올 데이터베이스")
    dm.add_argument("--days", type=int, default=130, help="채울 평일 수 (130이면 약 6개월)")
    dm.add_argument("--seed", type=int, default=0)
    tr = sub.add_parser("train", help="만족도 모델(LightGBM)을 학습하고 MLflow에 기록·등록한다")
    tr.add_argument("--db", default="lunch_sim", help="데이터베이스 이름 또는 주소")
    tr.add_argument("--source", choices=["sim", "real"], default="sim")
    tr.add_argument("--tune", type=int, default=0, help="Optuna로 설정을 몇 번 시도해 고를지 (0이면 기본 설정)")
    pl = sub.add_parser("pipeline", help="재학습 파이프라인 (Prefect): 학습 → 관문 → champion 승격")
    pl.add_argument("action", choices=["run", "serve"], help="run: 한 번 실행, serve: 예약 실행 대기")
    pl.add_argument("--db", default="lunch_sim", help="데이터베이스 이름 또는 주소")
    pl.add_argument("--source", choices=["sim", "real"], default="sim")
    pl.add_argument("--min-new", type=int, default=50, help="champion 이후 새 만족도가 이만큼 쌓여야 재학습")
    pl.add_argument("--cron", default="0 2 * * *", help="serve 일정, 한국 시간 (기본 매일 02:00)")
    pl.add_argument("--tune", type=int, default=0, help="challenger 설정을 Optuna로 몇 번 시도해 고를지 (예약 실행은 30)")
    mo = sub.add_parser("monitor", help="예측 오차·입력 분포 드리프트 감시 (Evidently)")
    mo.add_argument("action", choices=["check", "experiment", "compare", "llm"],
                    help="check: 지금 DB 점검, experiment: 드리프트 주입 → 감지 → 재학습 → 복구 실험, "
                         "compare: 드리프트 대응 정책 비교 (seed마다 baseline·drift_aware), "
                         "llm: 운영 협상의 LLM 발언 품질 (최근 --days일)")
    mo.add_argument("--seeds", default="3,5,7,11,13", help="compare: 쉼표로 구분한 seed")
    mo.add_argument("--every", type=int, default=20, help="compare: 재학습 파이프라인을 며칠마다 돌릴지")
    mo.add_argument("--db", default="lunch_sim", help="데이터베이스 이름 또는 주소")
    mo.add_argument("--source", choices=["sim", "real"], default="sim")
    mo.add_argument("--days", type=int, help="experiment: 시뮬레이션할 평일 수 (기본 400), llm: 최근 며칠 (기본 7)")
    mo.add_argument("--drift-at", type=int, default=220, help="experiment: 숨은 취향을 바꾸는 날(순번)")
    ap = sub.add_parser("api", help="앱 API(FastAPI): 협상 등록·진행 상황. 실행은 lunch worker가 한다")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8700)
    sub.add_parser("worker", help="협상 워커: Redis 큐(REDIS_URL)에서 협상을 꺼내 실행한다")
    sub.add_parser("schedule", help="예약 실행 (Prefect): 평일 11:00 오늘 협상, 매일 02:00 재학습")
    cf = sub.add_parser("cf", help="협업 필터링 실험: 여러 동네·팀 가상 데이터로 새 사람 예측에 도움이 되는지 비교")
    cf.add_argument("--seeds", default="3,5,7", help="쉼표로 구분한 seed")
    cf.add_argument("--rho", default="0.8,0", help="취향이 입맛 유형을 따르는 정도 (0이면 대조군)")
    ev = sub.add_parser("eval", help="LLM 평가: 고정 케이스로 실제 LLM 협상을 돌려 버전끼리 비교 (evals/)")
    ev.add_argument("--runs", type=int, default=1, help="케이스마다 몇 번 돌릴지 (LLM 응답이 매번 달라 평균을 낸다)")
    ev.add_argument("--cases", help="쉼표로 구분한 케이스 id (기본: 전부)")
    ev.add_argument("--no-judge", action="store_true", help="LLM 심사위원 점수를 빼고 돈다")
    ev.add_argument("--gate", action="store_true", help="evals/baseline.json보다 나빠지면 종료 코드 1")
    ev.add_argument("--save-baseline", action="store_true", help="이번 결과를 기준값으로 저장")
    ev.add_argument("--timeout", type=float, help="전체 제한 시간(초). 넘으면 남은 케이스를 건너뛰고 판정 불가(종료 코드 3)")
    dbp = sub.add_parser("db", help="Postgres 스키마 마이그레이션 (Alembic, DATABASE_URL)·백업")
    dbp.add_argument("action", choices=["upgrade", "current", "revision", "backup"],
                     help="backup: pg_dump → MinIO, 임시 DB에 되살려 확인 (pg_dump가 있는 컨테이너에서)")
    dbp.add_argument("-m", "--message", help="revision: 마이그레이션 설명")
    md = sub.add_parser("model", help="모델 레지스트리 조작")
    md.add_argument("action", choices=["rollback"], help="rollback: champion을 직전 champion으로 되돌린다")
    md.add_argument("--source", choices=["sim", "real"], default="real")
    md.add_argument("--to", help="되돌릴 버전 (기본: 지금 champion의 previous_champion 태그)")
    sv = sub.add_parser("serve", help="예측 서비스(FastAPI)를 띄운다. 협상 쪽은 LUNCH_PREDICTOR=remote")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8600)
    sv.add_argument("--source", choices=["sim", "real"], help="쓸 모델 (기본 LUNCH_MODEL_SOURCE 또는 real)")
    args = parser.parse_args(argv)
    if args.cmd == "import-restaurants":
        return import_restaurants(args)
    if args.cmd == "simulate":
        return simulate_cmd(args)
    if args.cmd == "demo":
        return demo_cmd(args)
    if args.cmd == "train":
        return train_cmd(args)
    if args.cmd == "pipeline":
        import os
        os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
        os.environ.setdefault("PREFECT_SERVER_ANALYTICS_ENABLED", "false")  # 외부로 통계를 보내지 않는다
        from server.pipeline import retrain
        params = {"db": args.db, "source": args.source, "min_new": args.min_new, "tune": args.tune}
        if args.action == "serve":
            from prefect.schedules import Cron
            # 시간대를 안 주면 UTC로 해석돼 02:00이 한국 11:00(점심 협상 시각)이 된다.
            return retrain.serve(name=f"retrain-{args.source}", parameters=params,
                                 schedules=[Cron(args.cron, timezone="Asia/Seoul")])
        result = retrain(**params)
        print(f"결과: {result['status']}")
        return
    if args.cmd == "monitor":
        import os
        os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
        os.environ.setdefault("PREFECT_SERVER_ANALYTICS_ENABLED", "false")
        if args.action in ("experiment", "compare"):
            # 실험의 재학습 실행 수백 건은 운영 Prefect 서버가 아니라 임시 서버로, 상태 파일은 저장소 안에 둔다.
            # 홈의 ~/.prefect는 다른 프로젝트와 공유돼 다른 버전이 DB를 바꿀 수 있다
            from server.storage.db import ROOT
            os.environ.setdefault("PREFECT_PROFILE", "ephemeral")
            os.environ.setdefault("PREFECT_HOME", str(ROOT / ".prefect"))
        from server import monitor
        if args.action == "llm":
            from server.storage.db import ts
            conn = connect(args.db if args.db != "lunch_sim" else None)
            q = monitor.llm_quality(conn, ts(days=-(args.days or 7)))
            conn.close()
            if not q["turns"]:
                return print("실제 LLM으로 돈 운영 협상이 없어요")
            print(f"발언 {q['turns']}차례: 규칙 대체 {q['fallback_rate']:.1%}, API 실패 {q['api_error_rate']:.1%}, "
                  f"첫 시도 통과 {q['first_pass_rate']:.1%}, 평균 시도 {q['avg_attempts']:.2f}, "
                  f"토큰 {q['tokens']:,}, 지연 중간값 {q['latency_ms']}ms")
            if q["violations"]:
                print("규칙 발언 대체의 마지막 위반: " + ", ".join(f"{k} {n}" for k, n in q["violations"].items()))
            return print("기준 넘음: " + "; ".join(bad) if (bad := monitor.llm_alerts(q)) else "기준 안")
        if args.action == "check":
            r = monitor.check(args.db, args.source)
            if r["status"] != "checked":
                return print(f"기록이 부족해요 (협상한 날 {r['days']}일)")
            print(f"최근 오차 {r['mae_current']:.3f} vs 기준 {r['mae_reference']:.3f}, 분포 변화: "
                  f"{', '.join(r['drifted']) or '없음'} → {'재학습 필요' if r['retrain'] else '정상'}")
            print(f"리포트: {r['report']}")
            return
        if args.action == "compare":
            s = monitor.compare([int(x) for x in args.seeds.split(",")], every=args.every)
            print(monitor.compare_table(s))
            return print("결과: experiments/drift_compare/summary.md (MLflow 실험 lunch-drift-compare)")
        r = monitor.experiment(days=args.days or 400, drift_at=args.drift_at)
        for c in r["checks"]:
            mae = f"{c['mae_current']:.3f}/{c['mae_reference']:.3f}" if c["mae_current"] is not None else "-"
            print(f"{c['day']} 오차 {mae} 감지 {c['retrain']} → {c['status']} {c['version'] or ''}")
        print(f"취향 변화 주입: {r['drift_day']}")
        print("그래프: data/reports/drift_experiment/drift_experiment.png")
        return
    if args.cmd == "api":
        import uvicorn
        from server.api import create_app
        return uvicorn.run(create_app(), host=args.host, port=args.port)
    if args.cmd == "worker":
        from server.worker import run_worker
        return run_worker()
    if args.cmd == "cf":
        from server.cf_experiment import run
        res = run(tuple(int(s) for s in args.seeds.split(",")), tuple(float(r) for r in args.rho.split(",")))
        print("rho seed | 새 사람 첫 10끼 순서 맞히기(별점 오차): 규칙 / LightGBM / +협업 필터링 | 전체 순서 맞히기")
        for r in res:
            m = lambda k, f: f"{r[k][f'new_{f}']:.3f}"
            print(f"{r['rho']:.1f} {r['seed']:>4} | " + " / ".join(f"{m(k, 'pair')}({m(k, 'mae')})" for k in
                  ("규칙", "LightGBM", "LightGBM + 협업 필터링")) +
                  f" | {r['LightGBM']['pair']:.3f} / {r['LightGBM + 협업 필터링']['pair']:.3f}")
        return
    if args.cmd == "eval":
        return eval_cmd(args)
    if args.cmd == "db":
        from server.storage import migrate
        if args.action == "revision":
            return migrate.revision(args.message or "schema change")
        if args.action == "backup":
            from server.backup import backup
            try:
                r = backup()
            except (RuntimeError, OSError) as e:
                sys.exit(f"백업 실패: {e}")
            return print(f"백업: {', '.join(r['uploaded'])} (복원 확인 표 {len(r['rows'])}개), 지운 백업 {len(r['deleted'])}개")
        return getattr(migrate, args.action)()
    if args.cmd == "model":
        import os
        os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
        from server.notify import notify
        from server.pipeline import rollback
        try:
            old, new = rollback(args.source, args.to)
        except ValueError as e:
            sys.exit(f"롤백 실패: {e}")
        notify("ops", f"↩️ lunch-{args.source} 롤백", [f"champion v{old} → v{new}"], level="warn")
        return print(f"lunch-{args.source} champion: v{old} → v{new}. 예측 서비스는 30초 안에 바꿔 씁니다.")
    if args.cmd == "schedule":
        import os
        os.environ.setdefault("PREFECT_SERVER_ANALYTICS_ENABLED", "false")
        from server.schedule import run
        return run()
    if args.cmd == "serve":
        import os
        import uvicorn
        os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
        from server.service import create_app
        return uvicorn.run(create_app(args.source), host=args.host, port=args.port)

    conn = connect()
    init_db(conn)
    seed(conn)
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users")} | {"mediator": "중재자"}

    def show(m, s):
        score = f" (예상 만족도 {m.score:.1f})" if m.score else ""
        print(f"[R{m.round}] {names.get(m.agent, m.agent)} {m.action} → "
              f"{s.candidates[m.target_restaurant_id]['name']}{score}: {m.reason}", flush=True)

    print(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} lunch {args.cmd}", flush=True)
    try:
        if args.cmd == "run-today":
            res, info = run_today(conn, force=args.force, on_message=show)
            print(info)
            if res is None:
                return
        else:
            if any("=" not in n for n in args.note):
                parser.error("--note 형식은 USER_ID=한마디")
            notes = dict(n.split("=", 1) for n in args.note)
            user_ids = [u.strip() for u in args.users.split(",") if u.strip()]
            res = run_negotiation(conn, user_ids, notes, {"weather": args.weather} if args.weather else {},
                                  on_message=show)
    except Exception as e:
        sys.exit(f"협상 실패: {e}")
    r = res["restaurant"]
    conceded = ", ".join(f"{names[u]} +{p:g}" for u, p in res["concessions"].items()) or "없음"
    print(f"\n결과 ({res['status']}, {res['rounds']}라운드): {r['name']} | {r['category']} | "
          f"도보 {r['walk_min']}분")
    print("다른 후보: " + " / ".join(f"{i}순위 {b['name']} (도보 {b['walk_min']}분)"
                                    for i, b in enumerate(res["backups"], start=2)))
    print(f"양보: {conceded} | 토큰: {res['total_tokens']} | 협상 id: {res['id']}")


def demo_cmd(args) -> None:
    """앱이 이 DB를 보게 하면(LUNCH_DB) 실제 팀 모델(LightGBM)로 추천한다. 진짜 운영은 빈 lunch DB로 되돌린다."""
    import os
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    from server.pipeline import retrain
    from server.simulate import simulate
    try:
        s = simulate(args.db, days=args.days, seed_=args.seed, team_from_db=args.team_from, source="real")
    except (ValueError, OSError) as e:
        sys.exit(f"데모 DB를 만들지 못했어요: {e}")
    print(f"{s['db']}: 협상 {s['negotiations']}건, 별점 {s['labels']}건 (팀원 {len(s['per_user'])}명, 평균 {s['mean']:.2f})")
    # 모델 이름은 앱이 보는 DB를 따른다 (registry.model_name): 데모 DB를 보는 것처럼 학습해 lunch-real-demo로 등록한다
    from server.ml.registry import model_name
    from server.storage.db import db_url
    os.environ["DATABASE_URL"] = db_url(args.db)
    r = retrain(db=args.db, source="real")
    print(f"{model_name('real')} 학습: {r['status']} {('v' + str(r['version'])) if r.get('version') else ''}")
    print(f"앱이 이 DB를 보게 하려면 .env에 LUNCH_DB={s['db']}를 넣고 docker compose up -d")


def simulate_cmd(args) -> None:
    from server.simulate import simulate
    try:
        from server.storage.db import ROOT, db_name
        s = simulate(args.db, days=args.days, team_size=args.team, seed_=args.seed, predictor=args.predictor,
                     truth_path=ROOT / "data" / f"{db_name(args.db)}.truth.json")
    except (ValueError, OSError) as e:
        sys.exit(f"시뮬레이션 실패: {e}")
    if not s["labels"]:
        sys.exit("만족도 라벨이 하나도 만들어지지 않았어요.")
    print(f"협상 {s['negotiations']}건 (조건 맞는 식당이 없어 건너뜀 {s['skipped']}일), 만족도 라벨 {s['labels']}건 → {s['db']}")
    print(f"평균 만족도 {s['mean']:.2f} | 오차(MAE): {s['predictor']} {s['rule_mae']:.3f}, 평균값 예측 {s['mean_mae']:.3f}")
    print("사람별 평균: " + ", ".join(f"{n} {v:.2f}" for n, v in s["per_user"].items()))


def eval_cmd(args) -> None:
    import os
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    from server import evaluate
    report = evaluate.run(args.cases.split(",") if args.cases else None, args.runs, not args.no_judge, args.timeout)
    s = report["summary"]
    print(f"\n프롬프트 {report['prompt_version']} · {report['model']} · 케이스 {len(report['cases'])}개 × {args.runs}회")
    for r in report["results"]:
        m = r["metrics"]
        print(f"  {r['case']:20} → {r['restaurant'][:14]:14} 규칙대체 {m['fallback_rate']:.0%} 그룹 {m['group_satisfaction']:.2f}"
              f" 최저 {m['min_satisfaction']:.2f} {m['rounds']}R" + (f" 심사 {m['judge_mean']:.1f}" if "judge_mean" in m else "")
              + (f" 안전위반 {m['safety_violations']}" if m["safety_violations"] else ""))
    print(f"평균: 규칙대체 {s['fallback_rate']:.1%}, 첫 시도 통과 {s['first_pass_rate']:.1%}, 그룹 만족도 "
          f"{s['group_satisfaction']:.2f}, 최저 {s['min_satisfaction']:.2f}, 안전 위반 {s['safety_violations']}"
          + (f", 심사 {s['judge_mean']:.2f}" if "judge_mean" in s else ""))
    print(f"검사에 걸린 이유: {s['violations'] or '없음'}")
    print(f"결과: evals/results/{report['prompt_version']}.json")
    if why := evaluate.unjudgeable(report):
        # 프롬프트가 나빠진 게 아니라 API 사정이라 실패(1)와 구분한다. CI는 종료 코드 3을 경고로만 둔다.
        print(f"판정 불가: {why}. 기준값도 갱신하지 않아요. API가 한가할 때 다시 돌려 주세요.", file=sys.stderr)
        sys.exit(3)
    if args.save_baseline:
        print(f"기준값 저장: {evaluate.save_baseline(report)}")
    if args.gate:
        base = evaluate.baseline()
        if base is None:
            sys.exit("evals/baseline.json이 없어요. 먼저 --save-baseline")
        failed = evaluate.gate(s, base)
        if failed:
            sys.exit("관문 탈락: " + "; ".join(failed))
        print(f"관문 통과 (기준 {base['prompt_version']})")


def train_cmd(args) -> None:
    import os
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    from server.ml.registry import model_name
    from server.ml.train import train
    from server.storage.db import db_url
    if args.source == "real":  # 모델 이름이 학습한 DB를 따르게 (데모 데이터가 lunch-real로 들어가지 않게)
        os.environ["DATABASE_URL"] = db_url(args.db)
    try:
        m = train(args.db, args.source, tune=args.tune)
    except ValueError as e:
        sys.exit(f"학습 실패: {e}")
    print(f"학습 {m['train_rows']}건, 평가 {m['test_rows']}건 → {model_name(args.source)} v{m['version']}")
    print(f"평가 MAE: 모델 {m['mae']:.3f} | 규칙 기반 {m['rule_mae']:.3f} | 평균값 {m['mean_mae']:.3f}  "
          f"(RMSE 모델 {m['rmse']:.3f}, 규칙 {m['rule_rmse']:.3f})")
    if "tune_val_mae" in m:
        print(f"튜닝 {m['tune_trials']}회: 검증 오차 기본 설정 {m['tune_val_mae_default']:.3f} → 고른 설정 {m['tune_val_mae']:.3f}")
        print("고른 설정: " + ", ".join(f"{k}={v:.3g}" for k, v in m["params"].items() if k != "verbose"))
    if "pair_acc" in m:
        print(f"순서 맞히기: 모델 {m['pair_acc']:.3f} | 규칙 기반 {m['rule_pair_acc']:.3f}  (0.5면 찍기 수준)")
    print("중요 피처: " + ", ".join(list(m["importance"])[:6]))
    print("champion 승격은 재학습 파이프라인이 관문을 보고 정해요: lunch pipeline run")


def import_restaurants(args) -> None:
    path = data_dir() / "restaurants.json"
    try:
        cfg = settings()
        if args.radius:
            cfg["radius_m"] = args.radius
        restaurants = import_to(path, retag=args.retag, **cfg)
        conn = connect()
        init_db(conn)
        # 빈 DB면 파일로 채우고, 이미 있으면 주간 예약과 같은 동기화로 맞춘다 (DB가 원본)
        seed(conn)
        c = sync(conn, restaurants)
    except (KakaoError, SyncError, httpx.HTTPError, ValueError, OSError) as e:
        sys.exit(f"가져오기 실패: {e}")
    print(f"DB 동기화: 새로 {c['added']}, 문 닫음 {c['closed']}, 다시 엶 {c['reopened']}, 바뀜 {c['updated']}")
    by_cat = {}
    for r in restaurants:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    print(f"반경 {cfg['radius_m']}m 음식점 {len(restaurants)}곳 → {path}")
    print("분류: " + ", ".join(f"{c} {n}" for c, n in sorted(by_cat.items(), key=lambda kv: -kv[1])))
    seafood = sum("해산물" in r["tags"] for r in restaurants)
    print(f"해산물 태그 {seafood}곳. 태그는 자동 추정이라 알레르기 관련 태그는 꼭 확인하세요.")
