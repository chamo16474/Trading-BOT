CREATE TABLE backtest_runs (
    run_id         TEXT NOT NULL REFERENCES runs(run_id),
    label          TEXT NOT NULL,
    start_ms       INTEGER NOT NULL,
    end_ms         INTEGER NOT NULL,
    metrics_json   TEXT NOT NULL,
    PRIMARY KEY (run_id, label)
);

CREATE TABLE backtest_trades (
    run_id         TEXT NOT NULL REFERENCES runs(run_id),
    label          TEXT NOT NULL,
    signal_id      TEXT NOT NULL,
    symbol         TEXT NOT NULL,
    opened_ms      INTEGER NOT NULL,
    closed_ms      INTEGER NOT NULL,
    qty            TEXT NOT NULL,
    entry_price    TEXT NOT NULL,
    exit_price     TEXT NOT NULL,
    exit_reason    TEXT NOT NULL,
    net_pnl        TEXT NOT NULL,
    r_multiple     TEXT NOT NULL,
    PRIMARY KEY (run_id, label, signal_id)
);

CREATE TABLE wf_folds (
    run_id         TEXT NOT NULL REFERENCES runs(run_id),
    fold           INTEGER NOT NULL,
    in_start_ms    INTEGER NOT NULL,
    out_start_ms   INTEGER NOT NULL,
    out_end_ms     INTEGER NOT NULL,
    chosen_params  TEXT NOT NULL,
    PRIMARY KEY (run_id, fold)
);

CREATE TABLE wf_trials (
    run_id         TEXT NOT NULL,
    fold           INTEGER NOT NULL,
    params         TEXT NOT NULL,
    score          REAL,
    metrics_json   TEXT NOT NULL,
    PRIMARY KEY (run_id, fold, params),
    FOREIGN KEY (run_id, fold) REFERENCES wf_folds(run_id, fold)
);

-- One row per strategy version, written before the holdout runs. The primary key is
-- what makes the holdout single-use.
CREATE TABLE holdout_claims (
    strategy       TEXT PRIMARY KEY,
    run_id         TEXT NOT NULL REFERENCES runs(run_id),
    claimed_ms     INTEGER NOT NULL
);
