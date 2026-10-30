-- docs/data_schema.md 기준. json 컬럼은 TEXT로 저장한다.

CREATE TABLE IF NOT EXISTS users (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    negotiation_style TEXT NOT NULL CHECK (negotiation_style IN ('peacemaker', 'negotiator', 'stubborn')),
    created_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS profiles (
    user_id          TEXT PRIMARY KEY REFERENCES users(id),
    hard_constraints TEXT NOT NULL DEFAULT '{}',
    preferences      TEXT NOT NULL DEFAULT '{}',
    private          TEXT NOT NULL DEFAULT '{}',
    updated_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS restaurants (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    category  TEXT NOT NULL,
    walk_min  INTEGER NOT NULL,
    tags      TEXT NOT NULL DEFAULT '[]',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    address   TEXT,
    place_url TEXT,
    dishes    TEXT NOT NULL DEFAULT '[]'   -- 가게 이름에서 찾은, 따로 파는 대표 메뉴 [{name, tags}]
);

CREATE TABLE IF NOT EXISTS negotiations (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    participants         TEXT NOT NULL,
    context              TEXT NOT NULL DEFAULT '{}',
    prompt_version       TEXT,
    predictor_version    TEXT,
    llm_models           TEXT,
    status               TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'agreed', 'decided', 'failed')),
    result_restaurant_id TEXT REFERENCES restaurants(id),
    rounds               INTEGER NOT NULL DEFAULT 0,
    total_tokens         INTEGER NOT NULL DEFAULT 0,
    cost_usd             REAL NOT NULL DEFAULT 0,
    source               TEXT NOT NULL CHECK (source IN ('real', 'sim'))
);

CREATE TABLE IF NOT EXISTS daily_notes (
    negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
    user_id        TEXT NOT NULL REFERENCES users(id),
    note           TEXT NOT NULL,
    PRIMARY KEY (negotiation_id, user_id)
);

-- agent는 user_id 또는 'mediator'라서 FK를 걸지 않는다.
CREATE TABLE IF NOT EXISTS messages (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_id       INTEGER NOT NULL REFERENCES negotiations(id),
    round                INTEGER NOT NULL,
    agent                TEXT NOT NULL,
    action               TEXT NOT NULL CHECK (action IN ('propose', 'support', 'object', 'counter_propose', 'concede', 'veto', 'decide')),
    target_restaurant_id TEXT REFERENCES restaurants(id),
    score                REAL,
    reason               TEXT,
    concession           TEXT,
    raw                  TEXT,
    tokens_in            INTEGER,
    tokens_out           INTEGER,
    latency_ms           INTEGER,
    created_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS predictions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_id  INTEGER REFERENCES negotiations(id),
    user_id         TEXT NOT NULL REFERENCES users(id),
    restaurant_id   TEXT NOT NULL REFERENCES restaurants(id),
    predicted_score REAL NOT NULL,
    model_version   TEXT NOT NULL,
    features        TEXT,            -- 예측할 때 쓴 피처 값 (JSON). 학습은 다시 계산하지 않고 이 값을 쓴다
    feature_version TEXT,            -- 피처 목록 해시 (ml.features.FEATURE_VERSION)
    role            TEXT NOT NULL DEFAULT 'serve' CHECK (role IN ('serve', 'shadow')),  -- shadow: 협상엔 안 쓰고 기록만
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS feedback (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
    user_id        TEXT NOT NULL REFERENCES users(id),
    satisfaction   INTEGER NOT NULL CHECK (satisfaction BETWEEN 1 AND 5),
    menu_item_id   INTEGER REFERENCES menu_items(id),   -- 먹은 메뉴 (입력했을 때만)
    source         TEXT NOT NULL CHECK (source IN ('real', 'sim')),
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 출근 후 점심 전까지 입력하는 오늘의 취향. date는 로컬 날짜(YYYY-MM-DD).
CREATE TABLE IF NOT EXISTS daily_inputs (
    date       TEXT NOT NULL,
    user_id    TEXT NOT NULL REFERENCES users(id),
    answers    TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (date, user_id)
);

-- 팀원이 먹은 메뉴를 입력할 때마다 쌓이는 식당 메뉴판 (카카오는 메뉴·가격을 주지 않는다).
CREATE TABLE IF NOT EXISTS menu_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    name          TEXT NOT NULL,
    price         INTEGER CHECK (price IS NULL OR price >= 0),
    tags          TEXT NOT NULL DEFAULT '[]',
    created_by    TEXT REFERENCES users(id),
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (restaurant_id, name)
);

-- 부분 수용 시 +0.5가 있어서 REAL.
CREATE TABLE IF NOT EXISTS concessions (
    user_id        TEXT NOT NULL REFERENCES users(id),
    negotiation_id INTEGER NOT NULL REFERENCES negotiations(id),
    points         REAL NOT NULL,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
