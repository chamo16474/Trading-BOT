"""Decisions at time T must not change when anything after T changes."""

import pytest
from helpers import dataset, day, fast_strategy, settings

from tradebot.backtest.engine import Dataset, run_backtest
from tradebot.core.clock import DAY_MS
from tradebot.core.enums import ActionKind
from tradebot.core.types import Signal, Verdict
from tradebot.risk.sizer import SizeResult

CUT = day(35)


class Recorder:
    def __init__(self) -> None:
        self.rows: list[tuple[object, ...]] = []

    def decision(self, signal: Signal) -> None:
        self.rows.append((signal.close_time, signal))

    def risk_check(
        self, signal: Signal, kind: ActionKind, now_ms: int, size: SizeResult | None, v: Verdict
    ) -> None:
        self.rows.append((now_ms, signal.signal_id, kind, size, v))

    def until(self, time: int) -> list[tuple[object, ...]]:
        return [row for row in self.rows if row[0] <= time]  # type: ignore[operator]


def decisions(data: Dataset, end: int) -> Recorder:
    recorder = Recorder()
    run_backtest(settings(strategy=fast_strategy()), data, day(7), end, recorder=recorder)
    return recorder


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_different_future_does_not_change_past_decisions(seed: int) -> None:
    data, other = dataset(50, seed), dataset(50, seed + 77)
    mixed = Dataset(
        [b for b in data.bars if b.close_time <= CUT]
        + [b for b in other.bars if b.close_time > CUT],
        {
            symbol: type(minutes)(
                symbol,
                "1m",
                *(
                    _splice(a, b, minutes.open_time < CUT)
                    for a, b in zip(minutes.columns(), other.minutes[symbol].columns(), strict=True)
                ),
            )
            for symbol, minutes in data.minutes.items()
        },
        "mixed",
    )
    original, changed = decisions(data, day(50)), decisions(mixed, day(50))
    assert len(original.until(CUT)) > 300
    assert original.until(CUT) == changed.until(CUT)
    assert original.rows != changed.rows  # the future really was different


def _splice(past, future, mask):  # type: ignore[no-untyped-def]
    result = future.copy()
    result[mask] = past[mask]
    return result


def test_truncated_history_gives_the_same_decisions() -> None:
    data = dataset(50, 4)
    short = Dataset([b for b in data.bars if b.close_time <= CUT], data.minutes, "short")
    assert decisions(data, day(50)).until(CUT - 1) == decisions(short, CUT).until(CUT - 1)


def test_a_daily_bar_is_used_only_from_its_close() -> None:
    data = dataset(50, 1)
    closes = {(b.symbol, b.close_time): b.close for b in data.bars if b.timeframe == "1d"}
    checked = 0
    for row in decisions(data, day(50)).rows:
        signal = row[1]
        if isinstance(signal, Signal) and "trend_close" in signal.features:
            latest = signal.close_time // DAY_MS * DAY_MS
            assert signal.features["trend_close"] == closes[signal.symbol, latest]
            checked += 1
    assert checked > 10
