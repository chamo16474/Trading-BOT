import shutil
from pathlib import Path

import pytest
from helpers import ROOT, D, settings
from pydantic import ValidationError

from tradebot.config.settings import load_settings
from tradebot.core.enums import Mode


def test_backtest_config_loads() -> None:
    config = load_settings(ROOT / "config", Mode.BACKTEST)
    assert config.risk.risk_pct == D("0.01")
    assert config.costs.params().cost_pct == D("0.0025")


@pytest.mark.parametrize("mode", [Mode.PAPER, Mode.DEMO, Mode.TESTNET, Mode.LIVE])
def test_trading_modes_refuse_to_start_without_a_losing_streak(mode: Mode) -> None:
    with pytest.raises(ValidationError, match="max_losing_streak"):
        load_settings(ROOT / "config", mode)


def test_unknown_key_stops_startup(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    path = tmp_path / "config" / "backtest.yaml"
    path.write_text(path.read_text("utf-8") + "\ntypo_key: 1\n", "utf-8")
    with pytest.raises(ValidationError, match="typo_key"):
        load_settings(tmp_path / "config", Mode.BACKTEST)


def test_wrong_mode_in_file(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copy(tmp_path / "config" / "backtest.yaml", tmp_path / "config" / "live.yaml")
    with pytest.raises(ValueError, match="declares"):
        load_settings(tmp_path / "config", Mode.LIVE)


def test_hard_limits() -> None:
    with pytest.raises(ValidationError):
        settings(risk={"risk_pct": D("0.021")})
    with pytest.raises(ValidationError, match="combinations"):
        settings(walk_forward={"max_combinations": 26})


def test_breaker_cannot_be_disabled_outside_backtests() -> None:
    data = settings(risk={"drawdown_breaker": False, "max_losing_streak": 9}).model_dump()
    data["mode"] = Mode.PAPER
    with pytest.raises(ValidationError, match="breaker"):
        type(settings()).model_validate(data)
