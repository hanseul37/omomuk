# 운영 (호스트 PC 한 대)

팀원은 각자 브라우저로 호스트 PC의 화면에 접속한다. DB(`data/lunch.db`)와 자동 협상은 호스트 PC에서만 돈다.

## 0. 회사 근처 음식점 가져오기 (카카오 로컬 API)
1. developers.kakao.com → 내 애플리케이션 → 앱 만들기 → "REST API 키" 복사.
   앱 설정에서 카카오맵(로컬) API 사용이 꺼져 있으면 켠다
2. `.env`에 추가
   ```
   KAKAO_REST_API_KEY=<REST API 키>
   COMPANY_ADDRESS=서울 강남구 테헤란로 000   # 주소나 건물 이름
   LUNCH_RADIUS_M=800                         # 선택, 기본 800m (도보 약 15분)
   # 주소로 위치가 잘 안 잡히면 대신: LUNCH_ORIGIN=127.0276,37.4979 (경도,위도)
   ```
3. `uv run --env-file .env lunch import-restaurants` → `data/restaurants.json` 생성, DB에 반영
4. `data/restaurants.json`을 열어 확인한다
   - 안 가는 곳은 `"is_active": false`
   - 태그는 카테고리·가게 이름으로 자동 추정한 것이다. **알레르기 관련 태그(해산물 등)는 꼭 확인**
   - 다시 가져와도 직접 고친 태그·is_active는 유지된다 (`--retag`를 붙이면 태그를 새로 추정)

## 1. 화면 서버 띄우기
```
cd C:\Users\hanse\Documents\Food
uv run --env-file .env streamlit run src/lunch/ui/app.py --server.address 0.0.0.0
```
- 팀원 접속 주소: `http://<호스트 IP>:8501` (IP는 `ipconfig`의 IPv4 주소)
- 처음 접속할 때 Windows 방화벽이 묻는다. "개인 네트워크" 허용
- 주소 뒤에 `?user=<user_id>`를 붙여 즐겨찾기하면 매번 이름을 고르지 않아도 된다

## 2. 점심 전 자동 협상 (Windows 작업 스케줄러)
평일 11:00에 `lunch run-today`를 실행한다. 프로필이 있는 사람은 입력을 안 해도 모두 참여하고('오늘 빠져요'만 제외), 참여자가 2명 이상일 때 하루 한 번만 돈다.

등록 (명령 프롬프트, 한 줄):
```
schtasks /Create /TN "lunch-run-today" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 11:00 /TR "cmd /c cd /d C:\Users\hanse\Documents\Food && C:\Users\hanse\.local\bin\uv.exe run --env-file .env lunch run-today >> data\run-today.log 2>&1" /F
```
- 확인: `schtasks /Query /TN "lunch-run-today"`
- 지금 한 번 실행해 보기: `schtasks /Run /TN "lunch-run-today"` → `data\run-today.log` 확인
- 시간 변경: `/ST`를 바꿔 다시 등록 (`/F`가 덮어쓴다). 화면 안내 문구는 `.env`의 `LUNCH_RUN_AT`
- 삭제: `schtasks /Delete /TN "lunch-run-today" /F`
- 기본 설정은 "사용자가 로그온한 경우에만 실행"이다. 11:00에 호스트 PC가 켜져 있고 로그인돼 있어야 한다

## 3. 만족도 모델 학습과 확인 (MLflow)
- 학습: `uv run lunch train --db data/sim.db --source sim` (실제 데이터는 `--db data/lunch.db --source real`)
- 결과 보기: `uv run mlflow ui --backend-store-uri sqlite:///data/mlflow.db --port 5000` → http://localhost:5000
  - 실험 목록, 지표 비교(mae, rule_mae, mean_mae), feature_importance.json, 모델 레지스트리(lunch-sim, lunch-real)
- 실제 협상에 쓰기: `.env`에 `LUNCH_PREDICTOR=ml` (lunch-real champion이 없으면 규칙 기반으로 돈다)
- 시뮬레이션으로 효과 확인: `uv run lunch simulate --predictor ml --db data/sim_ml.db`
  (`--db`를 꼭 다르게. 기본 data/sim.db는 학습 데이터라 지워진다)

## 4. 예측 서비스 (선택)
- 띄우기: `uv run --env-file .env lunch serve` (기본 127.0.0.1:8600, 모델 lunch-real. 가상 모델은 `--source sim`)
- 협상이 서비스를 쓰게 하기: `.env`에 `LUNCH_PREDICTOR=remote` (서버가 꺼져 있으면 규칙 기반으로 돈다)
- 확인: http://127.0.0.1:8600/health 의 model_version, API 문서는 http://127.0.0.1:8600/docs
- 모델 교체: MLflow 화면(모델 레지스트리)에서 champion 별칭을 다른 버전으로 옮기면 30초 안에 바뀐다

## 5. 재학습 파이프라인 (Prefect)
- 한 번 실행: `uv run lunch pipeline run` (기본 sim. 실제 데이터는 `--db data/lunch.db --source real`)
  - Prefect 서버가 없으면 임시 서버를 띄워 돌고, 기록은 `%USERPROFILE%\.prefect`에 남는다
- 화면: `uv run prefect server start` → http://localhost:4200 (실행 기록, 단계별 로그, 다음 예약 시각)
- 예약 실행 (매일 02:00 한국 시간):
  1. 한 번만: `uv run prefect config set PREFECT_API_URL=http://127.0.0.1:4200/api`
  2. `uv run prefect server start` 를 띄운 채로 `uv run lunch pipeline serve` (이 프로세스가 떠 있어야 예약이 돈다)
- PC를 켜면 자동으로 띄우기 (명령 프롬프트, 각 한 줄):
  ```
  schtasks /Create /TN "lunch-prefect-server" /SC ONLOGON /TR "cmd /c cd /d C:\Users\hanse\Documents\Food && C:\Users\hanse\.local\bin\uv.exe run prefect server start >> data\prefect-server.log 2>&1" /F
  schtasks /Create /TN "lunch-pipeline" /SC ONLOGON /DELAY 0001:00 /TR "cmd /c cd /d C:\Users\hanse\Documents\Food && C:\Users\hanse\.local\bin\uv.exe run lunch pipeline serve >> data\pipeline.log 2>&1" /F
  ```
- 관문 결과 확인: MLflow 화면 → 모델 레지스트리 → lunch-sim → 버전의 `gate` 태그

## 6. 수동 실행
- 화면 "오늘 결과" 탭의 "지금 협상 돌리기" 버튼
- 또는 `uv run --env-file .env lunch run-today` (다시 돌리려면 `--force`)
