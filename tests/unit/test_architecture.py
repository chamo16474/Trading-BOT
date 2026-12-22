"""Dependency rules from architecture section 4 (and Instruction test 19)."""

import ast
from pathlib import Path

import pytest
from helpers import ROOT

SOURCE = ROOT / "src" / "tradebot"
DECISION_LAYER = ("core", "strategies", "indicators", "risk", "portfolio")
FORBIDDEN = {
    "asyncio", "httpx", "requests", "socket", "sqlalchemy", "sqlite3", "time", "urllib",
    "websockets", "pyarrow",
    *(f"tradebot.{name}" for name in (
        "app", "backtest", "brokers", "config", "data", "exchange", "execution", "ops",
        "persistence",
    )),
}  # fmt: skip


def imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path}: relative imports hide dependencies"
            found.add(node.module or "")
    return found


def matches(name: str, prefixes: set[str]) -> bool:
    return any(name == p or name.startswith(f"{p}.") for p in prefixes)


@pytest.mark.parametrize("package", DECISION_LAYER)
def test_decision_layer_has_no_io(package: str) -> None:
    files = list((SOURCE / package).rglob("*.py"))
    assert files
    for path in files:
        bad = {name for name in imports(path) if matches(name, FORBIDDEN)}
        assert not bad, f"{path.name} imports {bad}"


@pytest.mark.parametrize("package", DECISION_LAYER)
def test_decision_layer_never_reads_the_clock(package: str) -> None:
    for path in (SOURCE / package).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute):
                assert node.attr not in {"now", "utcnow", "today"}, path


def test_strategies_import_only_core_and_indicators() -> None:
    allowed = {"tradebot.core", "tradebot.indicators", "tradebot.strategies"}
    for path in (SOURCE / "strategies").rglob("*.py"):
        own = {name for name in imports(path) if name.startswith("tradebot")}
        assert all(matches(name, allowed) for name in own), path


def test_binance_urls_stay_in_the_public_data_modules() -> None:
    users = {p.name for p in SOURCE.rglob("*.py") if "binance.vision" in p.read_text("utf-8")}
    assert users == {"bulk_loader.py", "rest_klines.py"}


def test_execution_is_not_built_before_phase_4_passes() -> None:
    for name in ("execution", "exchange", "ops/telegram.py"):
        assert not (SOURCE / name).exists()
