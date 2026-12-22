from dataclasses import replace

import pytest
from helpers import MONDAY, D, settings, view

from tradebot.core.clock import DAY_MS, MINUTE_MS
from tradebot.core.enums import ActionKind, Mode, RiskActionKind, SignalAction, TradingState
from tradebot.core.types import AccountView, Action, PositionView, Quote, Signal
from tradebot.risk.gates import GATES, Check, Policy
from tradebot.risk.manager import DAILY, DRAWDOWN, ORDER_RATE, WEEKLY, RiskManager
from tradebot.risk.sizer import Sizer, SizeResult

CONFIG = settings()
COSTS = CONFIG.costs.params()
LIMITS = CONFIG.risk.limits()
BTC = "BTCUSDT"


def signal(entry: str = "100", stop: str = "95", symbol: str = BTC) -> Signal:
    e, s = D(entry), D(stop)
    return Signal("s1", symbol, MONDAY, SignalAction.BUY, "BREAKOUT", e, s, e + 3 * (e - s))


def size(sig: Signal, account: AccountView | None = None) -> SizeResult:
    return Sizer(LIMITS, COSTS).size(sig, account or view())


def manager(mode: Mode = Mode.BACKTEST, **limits: object) -> RiskManager:
    risk = RiskManager(mode, replace(LIMITS, **limits), COSTS)  # type: ignore[arg-type]
    risk.on_minute(D(10_000), MONDAY)
    return risk


def entry(qty: str = "10", **changes: object) -> Action:
    base = Action(ActionKind.ENTRY, BTC, "s1", "BREAKOUT", D(qty), D(100), D(95), D(115), D(50))
    return replace(base, **changes)  # type: ignore[arg-type]


def live_view(**changes: object) -> AccountView:
    healthy: dict[str, object] = {
        "mode": Mode.PAPER,
        "data_age_ms": 100,
        "clock_offset_ms": 5,
        "quotes": {BTC: Quote(D("99.99"), D("100.01"), D(1000))},
        "positions": {BTC: PositionView(BTC, D(10), D(100))},
        "owned_base": {BTC: D(10)},
    }
    return view(**{**healthy, **changes})


# Sizer


def test_risk_sizing_includes_costs() -> None:
    result = size(signal())
    # 100 / (5 + 100 x 0.0025) = 19.0476, above no cap (cap is 20)
    assert (result.qty, result.binding_limit) == (D("19.047"), "RISK")
    assert result.effective_risk_pct == D("0.009999675")


def test_position_cap_binds_for_a_close_stop() -> None:
    result = size(signal(stop="97"))
    assert (result.qty, result.binding_limit) == (D(20), "POSITION_CAP")
    assert result.effective_risk_pct < D("0.01")


def test_cost_too_high_for_a_stop_0_6_percent_away() -> None:  # Instruction test 14
    assert size(signal(stop="99.4")).reject_code == "COST_TOO_HIGH"


def test_protection_below_minimum() -> None:  # Instruction test 13
    # 0.050 coins: notional 5.00 at the entry of 100 is valid, 0.049 x 90 at the stop is not.
    sizer = Sizer(replace(LIMITS, risk_pct=D("0.02")), COSTS)
    account = view(equity=D(26), free_quote=D(26))
    assert sizer.size(signal(stop="90"), account).reject_code == "PROTECTION_BELOW_MIN"
    smaller = view(equity=D(25), free_quote=D(25))
    assert sizer.size(signal(stop="90"), smaller).reject_code == "SIZE_BELOW_MIN"


def test_second_signal_is_limited_by_cash_and_exposure() -> None:  # Instruction test 15
    account = view(free_quote=D(2_100)).with_reservation("ETHUSDT", D(2_000))
    result = size(signal(), account)
    assert (result.qty, result.binding_limit) == (D("0.98"), "CASH")
    account = view().with_reservation("ETHUSDT", D(3_500))
    assert size(signal(), account).binding_limit == "EXPOSURE_CAP"
    account = view(free_quote=D(2_000)).with_reservation("ETHUSDT", D(2_000))
    assert size(signal(), account).reject_code == "SIZE_BELOW_MIN"


# Gates


def test_gate_table_matches_the_specification() -> None:
    e, log, s = Policy.ENFORCE, Policy.LOG, Policy.SKIP
    order = (ActionKind.ENTRY, ActionKind.EXIT, ActionKind.PROTECT, ActionKind.CANCEL,
             ActionKind.EMERGENCY_EXIT)  # fmt: skip
    rows = {c: tuple(GATES[k][c] for k in order) for c in Check}
    assert rows[Check.DATA] == (e, log, log, s, log)
    assert rows[Check.PRICE] == (e, log, s, s, log)
    assert rows[Check.LOSS_LIMITS] == (e, s, s, s, s)
    assert rows[Check.FILTERS] == (e, e, e, s, e)
    assert rows[Check.PROTECTION] == (e, s, e, s, s)


def test_far_take_profit_is_not_rejected() -> None:  # Instruction test 1
    protect = entry(kind=ActionKind.PROTECT, take_profit=D(108), limit_price=None)
    assert manager(Mode.PAPER).check(protect, live_view()).approved


def test_exit_with_stale_data_and_wide_spread_passes_with_warnings() -> None:  # test 2
    account = live_view(
        data_age_ms=60_000, quotes={BTC: Quote(D(99), D(101), D(1))}, clock_offset_ms=None
    )
    action = Action(ActionKind.EXIT, BTC, "s1", "CHANNEL_EXIT", D(10))
    verdict = manager(Mode.PAPER).check(action, account)
    assert verdict.approved
    assert len(verdict.warnings) == 2


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"mode": Mode.LIVE}, "MODE_MISMATCH"),
        ({"data_age_ms": 60_000}, "STALE_DATA"),
        ({"clock_offset_ms": -900}, "STALE_DATA"),
        ({"quotes": {}}, "PRICE_QUALITY"),
        ({"quotes": {BTC: Quote(D(99), D(101), D(1000))}}, "PRICE_QUALITY"),
        ({"quotes": {BTC: Quote(D("89.99"), D("90.01"), D(1000))}}, "PRICE_QUALITY"),
        ({"quotes": {BTC: Quote(D("99.99"), D("100.01"), D(1))}}, "PRICE_QUALITY"),
        ({"free_quote": D(999)}, "BALANCE"),
        ({"positions": {BTC: PositionView(BTC, D(1), D(100))}}, "EXPOSURE"),
    ],
)
def test_bad_conditions_block_entries(changes: dict[str, object], code: str) -> None:
    account = live_view(**{"positions": {}, **changes})
    assert manager(Mode.PAPER).check(entry(), live_view(positions={})).approved
    assert manager(Mode.PAPER).check(entry(), account).reject_code == code


@pytest.mark.parametrize(
    ("action", "code"),
    [
        (entry(qty="21"), "EXPOSURE"),
        (entry(stop=D(80)), "EXPOSURE"),  # more than 1% at risk
        (entry(qty="10.0005"), "EXCHANGE_FILTER"),
        (entry(limit_price=D("100.001")), "EXCHANGE_FILTER"),
        (entry(qty="0.04"), "EXCHANGE_FILTER"),
        (entry(stop=None), "PROTECTION_MISSING"),
        (entry(take_profit=None), "PROTECTION_MISSING"),
    ],
)
def test_bad_entries_are_rejected(action: Action, code: str) -> None:
    assert manager().check(action, view()).reject_code == code


def test_states_allow_the_right_orders() -> None:
    account = live_view(mode=Mode.BACKTEST)
    base = entry(limit_price=None)
    expected = {
        1: {ActionKind.EXIT, ActionKind.PROTECT, ActionKind.CANCEL, ActionKind.EMERGENCY_EXIT},
        2: {ActionKind.PROTECT, ActionKind.CANCEL, ActionKind.EMERGENCY_EXIT},
    }
    for level, allowed in expected.items():
        risk = manager()
        risk.trip(level, "test", "owner")
        actions = [replace(base, kind=kind) for kind in ActionKind]
        assert {a.kind for a in actions if risk.check(a, account).approved} == allowed


# Limits


def test_daily_lock_clears_at_the_next_utc_day_in_backtests() -> None:  # Instruction test 16
    risk = manager()
    assert risk.on_minute(D("9800.01"), MONDAY + MINUTE_MS) == []
    actions = risk.on_minute(D(9_800), MONDAY + 2 * MINUTE_MS)
    assert actions[0].kind is RiskActionKind.PERSIST_STATE
    assert risk.state is TradingState.REDUCE_ONLY
    assert risk.check(entry(), view()).reject_code == "TRADING_STATE"
    risk.on_minute(D(9_990), MONDAY + DAY_MS - MINUTE_MS)
    assert risk.locks == {DAILY}  # a recovery does not unlock the day
    risk.on_minute(D(9_990), MONDAY + DAY_MS)
    assert risk.state is TradingState.ACTIVE
    assert risk.loss_floors()[DAILY] == D(9_990) * D("0.98")


def test_live_locks_need_both_acknowledgement_and_a_new_period() -> None:
    risk = manager(Mode.PAPER)
    risk.on_minute(D(9_790), MONDAY + MINUTE_MS)
    risk.on_minute(D(9_790), MONDAY + DAY_MS)
    assert risk.locks == {DAILY}  # new day, not acknowledged
    risk.acknowledge("owner")
    assert risk.locks == frozenset()
    risk.on_minute(D(9_500), MONDAY + DAY_MS + MINUTE_MS)
    risk.acknowledge("owner")
    assert risk.locks == {DAILY, WEEKLY}  # acknowledged, same day


def test_drawdown_halts_until_a_manual_reset() -> None:
    risk = manager()
    risk.on_minute(D(12_000), MONDAY + MINUTE_MS)
    risk.on_minute(D(10_200), MONDAY + 30 * DAY_MS)
    assert risk.state is TradingState.HALTED
    risk.on_minute(D(13_000), MONDAY + 60 * DAY_MS)
    assert DRAWDOWN in risk.locks
    risk.reset("owner", D(13_000))
    assert DRAWDOWN not in risk.locks


def test_breaker_off_never_halts() -> None:
    risk = manager(drawdown_breaker=False)
    risk.on_minute(D(5_000), MONDAY + MINUTE_MS)
    assert DRAWDOWN not in risk.locks


def test_order_rate_halts() -> None:
    risk = manager()
    results = [risk.check(entry(), view()) for _ in range(11)]
    assert [r.approved for r in results] == [True] * 10 + [False]
    assert results[-1].risk_actions
    assert (risk.state, risk.locks) == (TradingState.HALTED, {ORDER_RATE})


def test_losing_streak_and_rejects() -> None:
    risk = manager(max_losing_streak=3)
    for pnl in (-1, -1, 1, -1, -1):
        assert risk.on_trade_closed(D(pnl), MONDAY) == []
    assert risk.on_trade_closed(D(-1), MONDAY)
    assert risk.state is TradingState.REDUCE_ONLY

    risk = manager()
    assert not any(risk.on_exchange_reject(MONDAY + i * 100_000) for i in range(20))
    for i in range(5):
        risk.on_exchange_reject(MONDAY + DAY_MS + i)
    assert risk.state is TradingState.HALTED


def test_kill_persists_the_latch_first_and_never_downgrades() -> None:
    risk = manager()
    kinds = [a.kind for a in risk.trip(3, "test", "owner")]
    assert kinds[0] is RiskActionKind.PERSIST_STATE
    assert RiskActionKind.FLATTEN in kinds
    kinds = [a.kind for a in risk.trip(1, "test", "owner")]
    assert RiskActionKind.FLATTEN not in kinds
    assert (risk.state, risk.kill_level) == (TradingState.HALTED, 3)


def test_snapshot_survives_a_restart() -> None:
    risk = manager(Mode.PAPER)
    risk.on_minute(D(9_700), MONDAY + MINUTE_MS)
    risk.trip(2, "test", "owner")
    restored = RiskManager(Mode.PAPER, LIMITS, COSTS)
    restored.restore(risk.snapshot())
    assert restored.snapshot() == risk.snapshot()
    assert restored.state is TradingState.HALTED
