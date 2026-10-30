-- Postgres 하나에 데이터베이스 여러 개: 앱(lunch, POSTGRES_DB로 생성), MLflow, Prefect, Langfuse.
-- 볼륨이 비어 있을 때 처음 한 번만 실행된다.
CREATE DATABASE mlflow;
CREATE DATABASE prefect;
CREATE DATABASE langfuse;
