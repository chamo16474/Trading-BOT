"""Synthetic market data and settings. Python's `random` is stable across versions."""

import random
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import numpy as np

from tradebot.backtest.engine import Dataset
from tradebot.config.settings import Settings, load_settings
from tradebot.core.clock import DAY_MS, INTERVAL_MS
from tradebot.core.enums import Mode
from tradebot.core.types import AccountView, SymbolFilters
from tradebot.data.candle_store import SCALE, Candles

ROOT = Path(__file__).resolve().parents[1]
MONDAY = 1_578_268_800_000  # 2020-01-06 00:00 UTC
D = Decimal
FILTERS = SymbolFilters(tick=D("0.01"), step=D("0.001"), min_qty=D("0.001"), min_notional=D(5))


def settings(**sections: dict[str, object]) -> Settings:
    """Backtest settings with overrides, e.g. settings(risk={"risk_pct": D("0.02")})."""
    base = load_settings(ROOT / "config", Mode.BACKTEST).model_dump()
    for name, values in sections.items():
        base[name] = {**base[name], **values}
    return Settings.model_validate(base)


def fast_strategy() -> dict[str, object]:
    """Short lookbacks, so synthetic data warms up within days."""
    return {"trend_sma": 5, "entry_lookback": 6, "exit_lookback": 4, "atr_period": 6}


def view(**changes: object) -> AccountView:
    base = AccountView(
        now_ms=MONDAY,
        mode=Mode.BACKTEST,
        equity=D(10_000),
        free_quote=D(10_000),
        filters={"BTCUSDT": FILTERS, "ETHUSDT": FILTERS},
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def minute_candles(symbol: str, days: int, seed: int, start_ms: int = MONDAY) -> Candles:
    """Random walk with regimes, so trends, reversals and gaps through stops all occur."""
    rng = random.Random(seed)
    price, drift, rows = 10_000, 0.0, []
    for minute in range(days * 1440):
        if minute % 720 == 0:
            drift = (rng.random() - 0.45) * 0.0003
        if rng.random() < 0.0005:  # a jump between two candles
            price = max(1_000, round(price * (1 + (rng.random() - 0.5) * 0.04)))
        close = max(1_000, round(price * (1 + drift + (rng.random() - 0.5) * 0.003)))
        high = max(price, close) + rng.randrange(8)
        low = min(price, close) - rng.randrange(8)
        rows.append((start_ms + minute * 60_000, price, high, low, close, 100))
        price = close
    data = np.array(rows, dtype=np.int64).T
    cents = SCALE // 100
    return Candles(symbol, "1m", data[0], *(column * cents for column in data[1:]))


def aggregate(minutes: Candles, interval: str) -> Candles:
    size = INTERVAL_MS[interval] // 60_000
    count = len(minutes) // size

    def blocks(column: np.ndarray) -> np.ndarray:
        return column[: count * size].reshape(count, size)

    return Candles(
        minutes.symbol,
        interval,
        blocks(minutes.open_time)[:, 0],
        blocks(minutes.open)[:, 0],
        blocks(minutes.high).max(axis=1),
        blocks(minutes.low).min(axis=1),
        blocks(minutes.close)[:, -1],
        blocks(minutes.volume).sum(axis=1),
    )


def dataset(days: int = 60, seed: int = 1) -> Dataset:
    minutes = {
        "BTCUSDT": minute_candles("BTCUSDT", days, seed),
        "ETHUSDT": minute_candles("ETHUSDT", days, seed + 1000),
    }
    bars = [
        bar
        for candles in minutes.values()
        for interval in ("1d", "4h")
        for bar in aggregate(candles, interval).bars()
    ]
    return Dataset(bars, minutes, "synthetic")


def day(number: int) -> int:
    return MONDAY + number * DAY_MS
