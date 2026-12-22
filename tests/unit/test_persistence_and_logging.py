import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from helpers import MONDAY, D, settings

from tradebot.core.enums import Mode
from tradebot.ops.logging import MASK, JsonFormatter, redact
from tradebot.persistence.database import RESEARCH, TRADING, connect
from tradebot.persistence.repositories import (
    HoldoutSpentError,
    ResearchRepository,
    RiskStateRepository,
    Run,
    RunRepository,
    dump_json,
    transaction,
)
from tradebot.risk.manager import RiskManager

RUN = Run("r1", "BACKTEST", MONDAY, "sha", "cfg", None)


def test_migrations_run_once_and_pragmas_are_set(tmp_path: Path) -> None:
    for _ in range(2):
        with closing(connect(tmp_path / "x.db", RESEARCH)) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (2,)
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert db.execute("PRAGMA synchronous").fetchone() == (2,)
            assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)


def test_database_blocks_two_active_positions(tmp_path: Path) -> None:
    insert = (
        "INSERT INTO positions (symbol, signal_id, state, stop, take_profit) "
        "VALUES ('BTCUSDT', ?, ?, '1', '2')"
    )
    with closing(connect(tmp_path / "x.db", TRADING)) as db:
        db.execute(insert, ("a", "CLOSED"))
        db.execute(insert, ("b", "OPEN"))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert, ("c", "ENTERING"))


def test_holdout_can_be_claimed_once(tmp_path: Path) -> None:
    with closing(connect(tmp_path / "x.db", RESEARCH)) as db:
        RunRepository(db).add(RUN)
        ResearchRepository(db).claim_holdout("donchian/1", "r1", MONDAY)
    with closing(connect(tmp_path / "x.db", RESEARCH)) as db, pytest.raises(HoldoutSpentError):
        ResearchRepository(db).claim_holdout("donchian/1", "r1", MONDAY)


def test_failed_transaction_leaves_nothing(tmp_path: Path) -> None:
    with closing(connect(tmp_path / "x.db", RESEARCH)) as db:
        with pytest.raises(RuntimeError), transaction(db):
            RunRepository(db).add(RUN)
            raise RuntimeError
        assert db.execute("SELECT count(*) FROM runs").fetchone() == (0,)


def test_risk_state_round_trip(tmp_path: Path) -> None:
    config = settings()
    risk = RiskManager(Mode.PAPER, config.risk.limits(), config.costs.params())
    risk.on_minute(D("10000.5"), MONDAY)
    risk.trip(2, "test", "owner")
    with closing(connect(tmp_path / "x.db", TRADING)) as db:
        store = RiskStateRepository(db)
        assert store.load() is None
        for _ in range(2):
            store.save(risk.state, risk.kill_level, risk.snapshot(), MONDAY)
        assert store.load() == risk.snapshot()


def test_json_has_no_infinity() -> None:
    assert json.loads(dump_json({"pf": float("inf"), "x": 1.5})) == {"pf": None, "x": 1.5}


@pytest.mark.parametrize(
    "text",
    [
        "GET /api/v3/account?timestamp=1&signature=SECRETVALUE",
        "headers {'X-MBX-APIKEY': 'SECRETVALUE'}",
        'body {"api_key": "SECRETVALUE", "x": 1}',
        "telegram_token=SECRETVALUE",
        "-----BEGIN PRIVATE KEY-----\nSECRETVALUE\n-----END PRIVATE KEY-----",
        "https://api.telegram.org/bot123456789:SECRETVALUEabcdefghijklmnopqrstuvwxyz/send",
    ],
)
def test_secrets_are_redacted(text: str) -> None:
    clean = redact(text)
    assert "SECRETVALUE" not in clean
    assert MASK in clean


def test_log_lines_are_json_and_keep_normal_text() -> None:
    record = logging.LogRecord("x", logging.INFO, "", 0, "filled %s at %s", ("BTC", 1), None)
    record.symbol = "BTCUSDT"
    entry = json.loads(JsonFormatter().format(record))
    assert (entry["message"], entry["symbol"]) == ("filled BTC at 1", "BTCUSDT")
