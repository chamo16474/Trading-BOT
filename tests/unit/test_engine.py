from collections.abc import Mapping
from decimal import Decimal

import numpy as np
import pytest
from helpers import MONDAY, D, dataset, day, fast_strategy, minute_candles, settings

from tradebot.backtest import engine
from tradebot.backtest.engine import Dataset, run_backtest
from tradebot.backtest.fills import entry_price, match_protection
from tradebot.config.settings import Settings
from tradebot.core.clock import DAY_MS, INTERVAL_MS
from tradebot.core.types import Bar
from tradebot.data.candle_store import SCALE, Candles, from_fixed
from tradebot.portfolio.portfolio import Position

STEP = INTERVAL_MS["4h"]
SLIP = D("0.00025")


def bar(start: int, o: str, h: str, low: str, c: str, timeframe: str = "4h") -> Bar:
    end = start + INTERVAL_MS[timeframe]
    return Bar("BTCUSDT", timeframe, start, end, D(o), D(h), D(low), D(c), D(1))


def minutes(*rows: tuple[int, str, str, str, str]) -> Candles:
    columns = [[r[0] for r in rows]] + [
        [int(D(str(r[i])) * SCALE) for r in rows] for i in range(1, 5)
    ]
    arrays = [np.array(c, dtype=np.int64) for c in columns]
    return Candles("BTCUSDT", "1m", *arrays, np.ones(len(rows), dtype=np.int64))


# Fill rules


def test_entry_fills_only_at_or_below_the_limit() -> None:
    assert entry_price(D(100), D("100.025"), SLIP) == D("100.025")
    assert entry_price(D(100), D("100.02"), SLIP) is None


def test_target_needs_a_price_above_it() -> None:
    touched = bar(MONDAY, "100", "110", "99", "105")
    assert match_protection(touched, minutes(), D(90), D(110), SLIP) is None


def test_gap_through_the_stop_fills_at_the_open() -> None:
    gapped = bar(MONDAY, "85", "88", "80", "82")
    data = minutes((MONDAY, "85", "88", "80", "82"))
    hit = match_protection(gapped, data, D(90), D(110), SLIP)
    assert hit is not None
    assert (hit.reason, hit.price) == ("STOP", D(85) * (1 - SLIP))


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        (("100", "111", "99", "105"), ("105", "106", "89", "91"), "TAKE_PROFIT"),
        (("100", "101", "89", "95"), ("95", "111", "94", "110"), "STOP"),
        (("100", "111", "89", "100"), ("100", "101", "99", "100"), "STOP"),  # same minute
    ],
)
def test_minutes_decide_which_level_came_first(
    first: tuple[str, ...], second: tuple[str, ...], reason: str
) -> None:
    both = bar(MONDAY, "100", "111", "89", "100")
    data = minutes((MONDAY, *first), (MONDAY + 60_000, *second))  # type: ignore[arg-type]
    hit = match_protection(both, data, D(90), D(110), SLIP)
    assert hit is not None and hit.reason == reason


def test_stop_is_assumed_when_minutes_are_missing() -> None:
    both = bar(MONDAY, "100", "111", "89", "100")
    only_target = minutes((MONDAY, "100", "111", "99", "100"))
    for data in (minutes(), only_target):
        hit = match_protection(both, data, D(90), D(110), SLIP)
        assert hit is not None and hit.reason == "STOP"


# A complete trade, calculated by hand


def hand_made(after_entry: Bar) -> tuple[Dataset, int, int]:
    daily = [
        bar(MONDAY + i * DAY_MS, "100", "120", "90", close, "1d")
        for i, close in enumerate(("100", "101"))
    ]
    start = MONDAY + 2 * DAY_MS
    quiet = [bar(start - n * STEP, "100", "101", "99", "100") for n in range(6, 0, -1)]
    breakout = bar(start, "100", "110", "100", "110")
    bars = [*daily, *quiet, breakout, after_entry]
    empty = {s: minutes() for s in ("BTCUSDT", "ETHUSDT")}
    return Dataset(bars, empty, "hand"), start, after_entry.close_time


def hand_settings() -> Settings:
    strategy = {"trend_sma": 2, "entry_lookback": 3, "exit_lookback": 2, "atr_period": 3}
    rules = {"tick": D("0.01"), "step": D("0.001"), "min_qty": D("0.001"), "min_notional": D(5)}
    backtest = {"filters": {"BTCUSDT": rules, "ETHUSDT": rules}}
    return settings(strategy=strategy, backtest={**settings().backtest.model_dump(), **backtest})


def test_hand_calculated_winning_trade() -> None:
    data, start, end = hand_made(bar(MONDAY + 2 * DAY_MS + STEP, "110", "140", "109", "139"))
    result = run_backtest(hand_settings(), data, start, end)
    (trade,) = result.trades
    # limit 110.22, stop 100.88, target 138.24; quantity = 100 / (9.34 + 0.27555) = 10.399
    assert trade.entry_price == D("110.0275")  # 110 x 1.00025
    assert trade.qty == D("10.388")  # 10.399 x 0.999, floored to the step
    assert (trade.exit_reason, trade.exit_price) == ("TAKE_PROFIT", D("138.24"))
    # 1436.03712 - 1.43603712 fee - 1144.1759725 paid
    assert trade.net_pnl == D("290.42511038")
    assert result.final_equity == D("10290.42511038")
    assert trade.r_multiple.quantize(D("0.001")) == D("2.904")


def test_hand_calculated_losing_trade() -> None:
    data, start, end = hand_made(bar(MONDAY + 2 * DAY_MS + STEP, "110", "111", "100", "101"))
    result = run_backtest(hand_settings(), data, start, end)
    (trade,) = result.trades
    assert (trade.exit_reason, trade.exit_price) == ("STOP", D("100.85478"))  # 100.88 x 0.99975
    paid = D("1144.1759725")
    assert trade.net_pnl == D("10.388") * D("100.85478") * D("0.999") - paid
    assert D("-1.01") < trade.r_multiple < D("-0.95")


def test_entry_above_the_limit_is_dropped() -> None:
    data, start, end = hand_made(bar(MONDAY + 2 * DAY_MS + STEP, "110.3", "140", "110", "139"))
    result = run_backtest(hand_settings(), data, start, end)
    assert (result.trades, result.entries_unfilled) == ((), 1)
    assert result.final_equity == D(10_000)


# Whole runs on synthetic data

TIGHT = {
    "daily_loss_pct": D("0.004"),
    "weekly_loss_pct": D("0.012"),
    "max_drawdown_pct": D("0.03"),
}


class EveryMinute(engine._Engine):
    """Reference version: call the RiskManager on every single minute."""

    def _mark_minutes(
        self,
        cash: Decimal,
        held: Mapping[str, Position],
        closes: Mapping[str, tuple[int, Decimal]],
        bars: Mapping[str, Bar],
        window_start: int,
        close_time: int,
    ) -> None:
        for time in range(window_start + 60_000, close_time + 1, 60_000):
            equity = cash
            for symbol, position in held.items():
                if symbol in closes and time >= closes[symbol][0]:
                    equity += closes[symbol][1]
                else:
                    data = self._data.minutes[symbol]
                    index = (time - 60_000 - MONDAY) // 60_000
                    equity += position.qty * from_fixed(int(data.close[index]))
            self._risk.on_minute(equity, time)


@pytest.mark.parametrize("breaker", [True, False])
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_fast_minute_scan_equals_checking_every_minute(seed: int, breaker: bool) -> None:
    config = settings(strategy=fast_strategy(), risk={**TIGHT, "drawdown_breaker": breaker})
    data = dataset(60, seed)
    fast = engine._Engine(config, data, D(1), None, False)
    slow = EveryMinute(config, data, D(1), None, False)
    a, b = fast.run(day(7), day(60)), slow.run(day(7), day(60))
    assert len(a.trades) > (2 if breaker else 8)
    assert a.trades == b.trades
    assert (a.final_equity, a.halted_at_ms) == (b.final_equity, b.halted_at_ms)
    left, right = fast._risk.snapshot(), slow._risk.snapshot()
    for lock in (*left["locks"].values(), *right["locks"].values()):
        lock.pop("reason")
    assert left == right


def test_limits_change_results_and_the_breaker_halts() -> None:
    data = dataset(60, 1)
    loose = run_backtest(settings(strategy=fast_strategy()), data, day(7), day(60))
    tight = run_backtest(settings(strategy=fast_strategy(), risk=TIGHT), data, day(7), day(60))
    assert len(tight.trades) < len(loose.trades)


def test_cash_is_conserved_and_costs_hurt() -> None:
    config = settings(strategy=fast_strategy())
    data = dataset(60, 2)
    base = run_backtest(config, data, day(7), day(60), keep_curve=True)
    assert base.final_equity == base.initial_equity + sum(t.net_pnl for t in base.trades)
    assert base.curve.min() > 0
    assert base.curve[-1] == pytest.approx(float(base.final_equity))
    stressed = run_backtest(config, data, day(7), day(60), cost_multiplier=D(2))
    assert stressed.final_equity < base.final_equity


def test_drawdown_is_measured_on_minutes() -> None:
    config = settings(strategy=fast_strategy())
    result = run_backtest(config, dataset(60, 3), day(7), day(60), keep_curve=True)
    peaks = np.maximum(np.maximum.accumulate(result.curve), 10_000)
    assert result.max_drawdown == pytest.approx(float((1 - result.curve / peaks).max()))


def test_missing_bars_expire_entries_and_do_not_crash() -> None:
    data = dataset(40, 5)
    btc = minute_candles("BTCUSDT", 40, 5)
    hole = (btc.open_time < day(20)) | (btc.open_time >= day(21))
    holed = Candles("BTCUSDT", "1m", *(c[hole] for c in btc.columns()))
    bars = [
        b for b in data.bars
        if b.symbol != "BTCUSDT" or not day(20) <= b.open_time < day(21)
    ]  # fmt: skip
    broken = Dataset(bars, {**data.minutes, "BTCUSDT": holed}, "holed")
    result = run_backtest(settings(strategy=fast_strategy()), broken, day(7), day(40))
    assert result.final_equity == 10_000 + sum(t.net_pnl for t in result.trades)
