from helpers import FILTERS, MONDAY, D, settings, view
from hypothesis import given
from hypothesis import strategies as st

from tradebot.core.clock import MINUTE_MS
from tradebot.core.enums import ActionKind, Mode, SignalAction, TradingState
from tradebot.core.money import floor_to, is_multiple
from tradebot.core.types import Action, PositionView, Signal
from tradebot.risk.manager import DAILY, DRAWDOWN, WEEKLY, RiskManager
from tradebot.risk.sizer import Sizer

CONFIG = settings()
COSTS, LIMITS = CONFIG.costs.params(), CONFIG.risk.limits()

cents = st.integers(min_value=1, max_value=20_000_000).map(lambda n: D(n) / 100)
equities = st.integers(min_value=1_000, max_value=10**9).map(lambda n: D(n) / 100)


@given(
    entry=cents,
    stop_share=st.integers(1, 999),
    equity=equities,
    cash_share=st.integers(0, 1000),
    held_share=st.integers(0, 500),
)
def test_sized_entries_respect_every_limit(
    entry: D, stop_share: int, equity: D, cash_share: int, held_share: int
) -> None:
    stop = floor_to(entry * stop_share / 1000, D("0.01"))
    target = entry + 3 * (entry - stop)
    held = PositionView("ETHUSDT", D(1), equity * held_share / 1000)
    account = view(
        equity=equity,
        free_quote=equity * cash_share / 1000,
        positions={"ETHUSDT": held} if held_share else {},
    )
    signal = Signal("s", "BTCUSDT", MONDAY, SignalAction.BUY, "BREAKOUT", entry, stop, target)
    size = Sizer(LIMITS, COSTS).size(signal, account)
    if size.reject_code:
        assert size.qty == 0
        return
    notional = size.qty * entry
    assert is_multiple(size.qty, FILTERS.step)
    assert notional <= account.free_quote
    assert notional <= equity * LIMITS.max_position_pct
    assert notional + account.open_notional <= equity * LIMITS.max_exposure_pct
    assert size.risk_amount <= equity * LIMITS.risk_pct
    net = floor_to(size.qty * (1 - COSTS.base_fee), FILTERS.step)
    assert net * stop >= FILTERS.min_notional * LIMITS.protection_notional_margin

    # Anything the sizer accepts must also pass the independent gate table.
    risk = RiskManager(Mode.BACKTEST, LIMITS, COSTS)
    action = Action(
        ActionKind.ENTRY, "BTCUSDT", "s", "BREAKOUT", size.qty, entry, stop, target,
        size.risk_amount,
    )  # fmt: skip
    assert risk.check(action, account).approved


@given(st.lists(st.integers(8_000, 12_000), min_size=1, max_size=60), st.integers(1, 900))
def test_locks_follow_the_equity_path(path: list[int], spacing: int) -> None:
    risk = RiskManager(Mode.PAPER, LIMITS, COSTS)
    risk.on_minute(D(10_000), MONDAY)
    high, locked = D(10_000), frozenset[str]()
    for step, value in enumerate(path, start=1):
        equity = D(value)
        risk.on_minute(equity, MONDAY + step * spacing * MINUTE_MS)
        high = max(high, equity)
        assert risk.high_water == high
        assert locked <= risk.locks  # nothing unlocks without the owner
        locked = risk.locks
        if equity <= high * D("0.85"):
            assert DRAWDOWN in locked
        if DRAWDOWN in locked:
            assert risk.state is TradingState.HALTED
        elif locked & {DAILY, WEEKLY}:
            assert risk.state is TradingState.REDUCE_ONLY
        else:
            assert risk.state is TradingState.ACTIVE


@given(st.integers(1, 10**12), st.integers(1, 10**6))
def test_floor_never_rounds_up(value: int, increment: int) -> None:
    number, step = D(value).scaleb(-8), D(increment).scaleb(-8)
    result = floor_to(number, step)
    assert result <= number < result + step
    assert is_multiple(result, step)
