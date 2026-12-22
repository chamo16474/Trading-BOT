-- Schema from the architecture document, section 11.

CREATE TABLE runs (
    run_id        TEXT PRIMARY KEY,
    mode          TEXT NOT NULL,
    started_ms    INTEGER NOT NULL,
    git_sha       TEXT NOT NULL,
    config_hash   TEXT NOT NULL,
    dataset_hash  TEXT
);

CREATE TABLE decisions (
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    signal_id     TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    close_time    INTEGER NOT NULL,
    action        TEXT NOT NULL,
    reason_code   TEXT NOT NULL,
    features_json TEXT NOT NULL,
    PRIMARY KEY (run_id, symbol, close_time)
);

CREATE TABLE risk_checks (
    id            INTEGER PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    signal_id     TEXT NOT NULL,
    kind          TEXT NOT NULL,
    approved      INTEGER NOT NULL,
    reject_code   TEXT,
    qty           TEXT,
    effective_risk_pct TEXT,
    checks_json   TEXT NOT NULL,
    ts_ms         INTEGER NOT NULL
);

CREATE TABLE positions (
    position_id   INTEGER PRIMARY KEY,
    symbol        TEXT NOT NULL,
    signal_id     TEXT NOT NULL UNIQUE,
    state         TEXT NOT NULL,
    qty           TEXT NOT NULL DEFAULT '0',
    entry_price   TEXT,
    stop          TEXT NOT NULL,
    take_profit   TEXT NOT NULL,
    opened_ms     INTEGER,
    closed_ms     INTEGER,
    exit_price    TEXT,
    exit_reason   TEXT,
    net_pnl       TEXT,
    r_multiple    TEXT
);

CREATE UNIQUE INDEX one_active_position_per_symbol
    ON positions(symbol) WHERE state <> 'CLOSED';

CREATE TABLE orders (
    client_order_id   TEXT PRIMARY KEY,
    position_id       INTEGER REFERENCES positions(position_id),
    exchange_order_id INTEGER,
    order_list_id     INTEGER,
    symbol            TEXT NOT NULL,
    kind              TEXT NOT NULL,
    leg               TEXT NOT NULL,
    attempt           INTEGER NOT NULL,
    side              TEXT NOT NULL,
    order_type        TEXT NOT NULL,
    qty               TEXT,
    price             TEXT,
    stop_price        TEXT,
    state             TEXT NOT NULL,
    created_ms        INTEGER NOT NULL,
    updated_ms        INTEGER NOT NULL
);

CREATE INDEX orders_by_state ON orders(state);

CREATE TABLE order_events (
    id              INTEGER PRIMARY KEY,
    client_order_id TEXT NOT NULL REFERENCES orders(client_order_id),
    from_state      TEXT,
    to_state        TEXT NOT NULL,
    source          TEXT NOT NULL,
    raw_json        TEXT,
    ts_ms           INTEGER NOT NULL
);

CREATE TABLE fills (
    symbol          TEXT NOT NULL,
    trade_id        INTEGER NOT NULL,
    client_order_id TEXT NOT NULL REFERENCES orders(client_order_id),
    side            TEXT NOT NULL,
    price           TEXT NOT NULL,
    qty             TEXT NOT NULL,
    fee             TEXT NOT NULL,
    fee_asset       TEXT NOT NULL,
    is_maker        INTEGER NOT NULL,
    ts_ms           INTEGER NOT NULL,
    PRIMARY KEY (symbol, trade_id)
);

CREATE TABLE equity (
    ts_ms         INTEGER PRIMARY KEY,
    cash          TEXT NOT NULL,
    equity        TEXT NOT NULL,
    high_water    TEXT NOT NULL,
    day_start     TEXT NOT NULL,
    week_start    TEXT NOT NULL
);

CREATE TABLE risk_state (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    trading_state TEXT NOT NULL,
    kill_level    INTEGER NOT NULL DEFAULT 0,
    locks_json    TEXT NOT NULL,
    updated_ms    INTEGER NOT NULL
);

CREATE TABLE risk_events (
    id            INTEGER PRIMARY KEY,
    event         TEXT NOT NULL,
    reason        TEXT NOT NULL,
    triggered_by  TEXT NOT NULL,
    ts_ms         INTEGER NOT NULL
);

CREATE TABLE exchange_filters (
    symbol        TEXT NOT NULL,
    snapshot_ms   INTEGER NOT NULL,
    raw_json      TEXT NOT NULL,
    PRIMARY KEY (symbol, snapshot_ms)
);

CREATE TABLE instance_lease (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    holder        TEXT NOT NULL,
    heartbeat_ms  INTEGER NOT NULL
);
