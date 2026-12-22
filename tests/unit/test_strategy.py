from dataclasses import replace

from helpers import MONDAY, D

from tradebot.core.clock import DAY_MS, INTERVAL_MS
from tradebot.core.enums import SignalAction
from tradebot.core.types import Bar, Signal
from tradebot.indicators import ta
from tradebot.strategies.base import BarContext
from tradebot.strategies.donchian_breakout import DonchianBreakout, DonchianParams

PARAMS = DonchianParams("4h", "1d", 2, 3, 2, 3, D(2), D(3), D("0.002"))
STRATEGY = DonchianBreakout(PARAMS, "BACKTEST")
NOW = MONDAY + 2 * DAY_MS


def bar(end: int, high: str, low: str, close: str, timeframe: str = "4h") -> Bar:
    size = INTERVAL_MS[timeframe]
    return Bar("BTCUSDT", timeframe, end - size, end, D(100), D(high), D(low), D(close), D(1))


def context(last: Bar, daily: tuple[str, str] = ("100", "101"), held: bool = False) -> BarContext:
    step = INTERVAL_MS["4h"]
    entry = [bar(NOW - n * step, "101", "99", "100") for n in (3, 2, 1)]
    trend = [bar(NOW - (1 - i) * DAY_MS, "200", "50", c, "1d") for i, c in enumerate(daily)]
    return BarContext("BTCUSDT", NOW, [*entry, last], trend, held, D("0.01"))


BREAKOUT = bar(NOW, "110", "100", "110")


def run(ctx: BarContext) -> tuple[SignalAction, str]:
    signal = STRATEGY.on_bar(ctx)
    return signal.action, signal.reason_code


def test_breakout_levels_match_hand_calculation() -> None:
    signal: Signal = STRATEGY.on_bar(context(BREAKOUT))
    # True ranges 2, 2 and 10, so ATR = 14/3. Limit = 110 x 1.002 = 110.22.
    assert signal.action is SignalAction.BUY
    assert signal.entry_ref == D("110.22")
    assert signal.stop == D("100.88")  # 110.22 - 9.3333 = 100.8867, floored
    assert signal.take_profit == D("138.24")  # 110.22 + 3 x 9.34


def test_trend_filter_blocks_a_breakout() -> None:  # Instruction test 17
    assert run(context(BREAKOUT, ("101", "100"))) == (SignalAction.HOLD, "TREND_FILTER")
    assert run(context(BREAKOUT, ("100", "100"))) == (SignalAction.HOLD, "TREND_FILTER")


def test_breakout_must_be_strictly_above_the_channel() -> None:
    assert run(context(bar(NOW, "102", "100", "101"))) == (SignalAction.HOLD, "NO_BREAKOUT")


def test_exit_below_the_channel_ignores_the_trend() -> None:
    falling = bar(NOW, "100", "90", "98.99")
    assert run(context(falling, ("101", "100"), held=True)) == (SignalAction.SELL, "CHANNEL_EXIT")
    level = bar(NOW, "100", "90", "99")
    assert run(context(level, held=True)) == (SignalAction.HOLD, "IN_POSITION")


def test_warm_up_and_gaps_hold() -> None:
    ctx = context(BREAKOUT)
    assert run(replace(ctx, entry_bars=ctx.entry_bars[1:])) == (SignalAction.HOLD, "WARMUP")
    assert run(replace(ctx, trend_bars=ctx.trend_bars[1:])) == (SignalAction.HOLD, "WARMUP")
    gap = [*ctx.entry_bars[:-1], replace(BREAKOUT, gap_before=True)]
    assert run(replace(ctx, entry_bars=gap)) == (SignalAction.HOLD, "DATA_GAP")
    stale = [replace(b, close_time=b.close_time - DAY_MS) for b in ctx.trend_bars]
    assert run(replace(ctx, trend_bars=stale)) == (SignalAction.HOLD, "DATA_GAP")


def test_a_gap_before_the_window_does_not_matter() -> None:
    bars = context(BREAKOUT).entry_bars
    assert not ta.has_gap([replace(bars[0], gap_before=True), *bars[1:]], 4)
    assert ta.has_gap([bars[0], replace(bars[1], gap_before=True), *bars[2:]], 4)


def test_indicators() -> None:
    bars = context(BREAKOUT).entry_bars
    assert ta.sma_close(bars, 2) == D(105)
    assert ta.prior_high(bars, 3) == D(101)  # the latest bar is excluded
    assert ta.prior_low(bars, 3) == D(99)
    gap_up = [bar(NOW - 1, "101", "99", "100"), bar(NOW, "112", "110", "111")]
    assert ta.atr(gap_up, 1) == D(12)  # measured from the previous close
