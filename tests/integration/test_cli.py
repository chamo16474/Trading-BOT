"""The whole research workflow on a small synthetic history."""

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
import yaml
from helpers import MONDAY, ROOT, aggregate, minute_candles

from tradebot.app import data_update
from tradebot.app.cli import main
from tradebot.data.candle_store import CandleStore
from tradebot.data.quality import inspect

DAYS = 270


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("project")
    shutil.copytree(ROOT / "config", root / "config")
    path = root / "config" / "backtest.yaml"
    config = yaml.safe_load(path.read_text("utf-8"))
    config["strategy"] = {"trend_sma": 5, "atr_period": 6}
    config["walk_forward"] |= {
        "in_sample_months": 2,
        "out_of_sample_months": 1,
        "min_folds": 3,
        "max_workers": 2,
        "min_in_sample_trades": 1,
        "grid": {"entry_lookback": [6, 8], "exit_lookback": [4], "stop_atr": ["2.0"]},
    }
    path.write_text(yaml.safe_dump(config), "utf-8")
    data_dir = root / "data" / "candles"
    store = CandleStore(data_dir)
    for symbol, seed in (("BTCUSDT", 1), ("ETHUSDT", 2)):
        minutes = minute_candles(symbol, DAYS, seed)
        for candles in (minutes, aggregate(minutes, "4h"), aggregate(minutes, "1d")):
            store.write(candles)
            data_update._update_manifest(data_dir, candles, inspect(candles))
    return root


def query(root: Path, sql: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(root / "state" / "research.db")) as db:
        return db.execute(sql).fetchall()


def test_backtest_stores_decisions(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--root", str(project), "backtest"]) == 0
    assert "Drawdown breaker off" in capsys.readouterr().out
    reasons = {row[0] for row in query(project, "SELECT DISTINCT reason_code FROM decisions")}
    assert {"NO_BREAKOUT", "BREAKOUT"} <= reasons  # HOLD decisions are stored too
    assert query(project, "SELECT count(*) FROM risk_checks")[0][0]


def test_backtest_refuses_holdout_data(project: Path) -> None:
    assert main(["--root", str(project), "backtest", "--end", "2020-10-01"]) == 1


def test_walk_forward_is_reproducible(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reports = []
    for _ in range(2):
        assert main(["--root", str(project), "walkforward"]) in (0, 2)
        text = capsys.readouterr().out
        reports.append([line for line in text.splitlines() if not line.startswith(("Run", "Rep"))])
    assert reports[0] == reports[1]
    assert any("Not run" in line for line in reports[0])  # too few trades, holdout unspent
    assert query(project, "SELECT count(*) FROM holdout_claims") == [(0,)]
    runs = query(project, "SELECT count(DISTINCT run_id), count(*) FROM wf_trials")[0]
    folds = query(project, "SELECT count(*) FROM wf_folds")[0][0]
    assert runs[0] == 2
    assert runs[1] == 2 * folds  # type: ignore[operator]  # two combinations per fold


def test_verify_detects_changed_data(project: Path) -> None:
    assert main(["--root", str(project), "data", "verify"]) == 0
    store = CandleStore(project / "data" / "candles")
    candles = store.read("BTCUSDT", "1d")
    changed = candles.close.copy()
    changed[0] += np.int64(1)
    store.write(type(candles)("BTCUSDT", "1d", *candles.columns()[:4], changed, candles.volume))
    assert main(["--root", str(project), "data", "verify"]) == 1
    assert candles.open_time[0] == MONDAY
