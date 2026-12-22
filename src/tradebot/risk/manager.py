"""Trading state, loss limits and the gate table. No I/O: it only returns actions."""

from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, ClassVar

from tradebot.core.clock import DAY_MS, MINUTE_MS, iso_week, utc_day
from tradebot.core.enums import ActionKind, Mode, RiskActionKind, TradingState
from tradebot.core.money import is_multiple
from tradebot.core.types import ZERO, AccountView, Action, RiskAction, Verdict
from tradebot.risk.gates import ALLOWED, GATES, Check, Policy
from tradebot.risk.limits import CostParams, RiskLimits

DAILY, WEEKLY, DRAWDOWN = "DAILY_LOSS", "WEEKLY_LOSS", "DRAWDOWN"
STREAK, ORDER_RATE, REJECTS, KILL = "LOSING_STREAK", "ORDER_RATE", "REJECTS", "KILL"

_SEVERITY = {TradingState.ACTIVE: 0, TradingState.REDUCE_ONLY: 1, TradingState.HALTED: 2}
_ACKNOWLEDGEABLE = (DAILY, WEEKLY, STREAK)


@dataclass(slots=True)
class Lock:
    state: TradingState
    reason: str
    period: int | None = None  # UTC day or ISO week the lock belongs to
    acknowledged: bool = False


class RiskManager:
    def __init__(self, mode: Mode, limits: RiskLimits, costs: CostParams) -> None:
        self._mode = mode
        self._limits = limits
        self._costs = costs
        self._locks: dict[str, Lock] = {}
        self._kill_level = 0
        self._day: int | None = None
        self._week: int | None = None
        self._day_start = ZERO
        self._week_start = ZERO
        self._high_water = ZERO
        self._losing_streak = 0
        self._last_close_ms: int | None = None
        self._orders: deque[int] = deque()
        self._rejects: deque[int] = deque()

    # State

    @property
    def state(self) -> TradingState:
        """The strictest active lock applies."""
        states = [lock.state for lock in self._locks.values()]
        return max(states, key=lambda s: _SEVERITY[s], default=TradingState.ACTIVE)

    @property
    def locks(self) -> frozenset[str]:
        return frozenset(self._locks)

    @property
    def kill_level(self) -> int:
        return self._kill_level

    @property
    def high_water(self) -> Decimal:
        return self._high_water

    def loss_floors(self) -> dict[str, Decimal]:
        """Equity at which each limit that is not yet locked would trip.

        The drawdown floor moves with the high-water mark, so it is only valid
        until a new high is reached.
        """
        limits = self._limits
        floors = {
            DAILY: self._day_start * (1 - limits.daily_loss_pct),
            WEEKLY: self._week_start * (1 - limits.weekly_loss_pct),
        }
        if limits.drawdown_breaker:
            floors[DRAWDOWN] = self._high_water * (1 - limits.max_drawdown_pct)
        return {name: floor for name, floor in floors.items() if name not in self._locks}

    # Events

    def on_minute(self, equity: Decimal, now_ms: int) -> list[RiskAction]:
        """Check mark-to-market limits on a closed 1m candle, then roll day and week."""
        day, week = utc_day(now_ms), iso_week(now_ms)
        if self._day is None:
            self._day, self._week = day, week
            self._day_start = self._week_start = self._high_water = equity

        self._high_water = max(self._high_water, equity)
        actions: list[RiskAction] = []
        for name, floor in self.loss_floors().items():
            if equity > floor:
                continue
            if name == DRAWDOWN:
                actions += self._lock(name, TradingState.HALTED, f"equity {equity:.2f}", None)
            else:
                period = self._day if name == DAILY else self._week
                actions += self._lock(
                    name, TradingState.REDUCE_ONLY, f"equity {equity:.2f}", period
                )

        if day != self._day:
            self._day, self._day_start = day, equity
        if week != self._week:
            self._week, self._week_start = week, equity
        self._release_finished()
        return actions

    def on_trade_closed(self, net_pnl: Decimal, now_ms: int) -> list[RiskAction]:
        self._last_close_ms = now_ms
        self._losing_streak = self._losing_streak + 1 if net_pnl < 0 else 0
        limit = self._limits.max_losing_streak
        if limit is None or self._losing_streak < limit or STREAK in self._locks:
            return []
        reason = f"{self._losing_streak} losses in a row"
        return self._lock(STREAK, TradingState.REDUCE_ONLY, reason, utc_day(now_ms))

    def on_exchange_reject(self, now_ms: int) -> list[RiskAction]:
        self._rejects.append(now_ms)
        _drop_before(self._rejects, now_ms - self._limits.reject_window_s * 1000)
        if len(self._rejects) < self._limits.max_rejects or REJECTS in self._locks:
            return []
        return self._lock(REJECTS, TradingState.HALTED, "too many exchange rejects", None)

    def trip(self, level: int, reason: str, by: str) -> list[RiskAction]:
        """Kill switch. The first action persists the latch, before any network call."""
        if level not in (1, 2, 3):
            raise ValueError("kill level must be 1, 2 or 3")
        self._kill_level = max(self._kill_level, level)
        state = TradingState.REDUCE_ONLY if self._kill_level == 1 else TradingState.HALTED
        text = f"L{level} by {by}: {reason}"
        self._locks[KILL] = Lock(state, text)
        actions = [
            RiskAction(RiskActionKind.PERSIST_STATE, text),
            RiskAction(RiskActionKind.CANCEL_ENTRIES, text),
        ]
        if level == 3:
            actions.append(RiskAction(RiskActionKind.FLATTEN, text, critical=True))
        actions.append(RiskAction(RiskActionKind.ALERT, text, critical=True))
        return actions

    def acknowledge(self, by: str) -> list[RiskAction]:
        """Owner accepts loss locks. Daily and weekly locks still last out their period."""
        for name in _ACKNOWLEDGEABLE:
            if name in self._locks:
                self._locks[name].acknowledged = True
        if STREAK in self._locks:
            del self._locks[STREAK]
            self._losing_streak = 0
        self._release_finished()
        return [RiskAction(RiskActionKind.PERSIST_STATE, f"acknowledged by {by}")]

    def reset(self, by: str, equity: Decimal) -> list[RiskAction]:
        """Clear kill, drawdown and halt locks. The caller must reconcile first."""
        for name in (KILL, DRAWDOWN, ORDER_RATE, REJECTS):
            self._locks.pop(name, None)
        self._kill_level = 0
        self._high_water = equity
        self._orders.clear()
        self._rejects.clear()
        return [RiskAction(RiskActionKind.PERSIST_STATE, f"reset by {by}")]

    def _lock(
        self, name: str, state: TradingState, reason: str, period: int | None
    ) -> list[RiskAction]:
        self._locks[name] = Lock(state, reason, period)
        text = f"{name}: {reason}"
        return [
            RiskAction(RiskActionKind.PERSIST_STATE, text),
            RiskAction(RiskActionKind.CANCEL_ENTRIES, text),
            RiskAction(RiskActionKind.ALERT, text, critical=True),
        ]

    def _release_finished(self) -> None:
        automatic = self._mode is Mode.BACKTEST
        current = {DAILY: self._day, WEEKLY: self._week, STREAK: self._day}
        for name, period in current.items():
            lock = self._locks.get(name)
            if lock and lock.period != period and (automatic or lock.acknowledged):
                del self._locks[name]
                if name == STREAK:
                    self._losing_streak = 0

    # Gates

    def check(self, action: Action, view: AccountView) -> Verdict:
        results: dict[str, str] = {}
        warnings: list[str] = []
        for check, policy in GATES[action.kind].items():
            if policy is Policy.SKIP:
                continue
            problem = self._CHECKS[check](self, action, view)
            results[check.name] = problem or "ok"
            if problem is None:
                continue
            if policy is Policy.LOG:
                warnings.append(f"{check}: {problem}")
                continue
            actions = self._order_rate_actions(view.now_ms) if check is Check.RATE else []
            return Verdict(False, check.value, results, tuple(warnings), tuple(actions))
        if action.kind is ActionKind.ENTRY:
            self._orders.append(view.now_ms)
        return Verdict(True, None, results, tuple(warnings))

    def _check_mode(self, action: Action, view: AccountView) -> str | None:
        return None if view.mode is self._mode else f"adapter is {view.mode}"

    def _check_state(self, action: Action, view: AccountView) -> str | None:
        return None if action.kind in ALLOWED[self.state] else self.state.value

    def _check_data(self, action: Action, view: AccountView) -> str | None:
        if view.mode is Mode.BACKTEST:
            return None
        if view.data_age_ms is None or view.data_age_ms > self._limits.max_data_age_s * 1000:
            return f"data age {view.data_age_ms} ms"
        offset = view.clock_offset_ms
        if offset is None or abs(offset) > self._limits.max_clock_offset_ms:
            return f"clock offset {offset} ms"
        return None

    def _check_loss_limits(self, action: Action, view: AccountView) -> str | None:
        active = self.locks & {DAILY, WEEKLY, DRAWDOWN}
        return ", ".join(sorted(active)) or None

    def _check_rate(self, action: Action, view: AccountView) -> str | None:
        cooldown = self._limits.cooldown_s * 1000
        if self._last_close_ms is not None and view.now_ms - self._last_close_ms < cooldown:
            return "cooldown"
        return "order rate" if self._rate_exceeded(view.now_ms) else None

    def _rate_exceeded(self, now_ms: int) -> bool:
        _drop_before(self._orders, now_ms - DAY_MS)
        last_minute = sum(1 for sent in self._orders if sent > now_ms - MINUTE_MS)
        return (
            last_minute >= self._limits.max_orders_per_minute
            or len(self._orders) >= self._limits.max_orders_per_day
        )

    def _order_rate_actions(self, now_ms: int) -> list[RiskAction]:
        if not self._rate_exceeded(now_ms):
            return []
        return self._lock(ORDER_RATE, TradingState.HALTED, "too many new orders", None)

    def _check_exposure(self, action: Action, view: AccountView) -> str | None:
        limits = self._limits
        if action.symbol in view.positions or action.symbol in view.reserved:
            return "symbol already has a position"
        if len(view.positions) + len(view.reserved) >= limits.max_open_positions:
            return "too many positions"
        if action.qty is None or action.limit_price is None or action.qty <= 0:
            return "size missing"
        notional = action.qty * action.limit_price
        if notional > view.equity * limits.max_position_pct:
            return "position too large"
        if view.open_notional + notional > view.equity * limits.max_exposure_pct:
            return "total exposure too large"
        if action.stop is not None:
            loss = action.limit_price - action.stop + action.limit_price * self._costs.cost_pct
            if action.qty * loss > view.equity * limits.risk_pct:
                return "risk too large"
        return None

    def _check_price(self, action: Action, view: AccountView) -> str | None:
        if view.mode is Mode.BACKTEST:
            return None
        quote = view.quotes.get(action.symbol)
        if quote is None or quote.bid <= 0:
            return "no quote"
        mid = (quote.bid + quote.ask) / 2
        spread = (quote.ask - quote.bid) / mid
        if spread > self._limits.max_spread_pct:
            return f"spread {spread:.4%}"
        if action.kind is not ActionKind.ENTRY:
            return None
        if action.limit_price is None or action.qty is None:
            return "size missing"
        deviation = abs(action.limit_price / mid - 1)
        if deviation > self._limits.max_price_deviation_pct:
            return f"price deviation {deviation:.4%}"
        if quote.ask_qty < action.qty * self._limits.min_depth_ratio:
            return "not enough depth"
        return None

    def _check_filters(self, action: Action, view: AccountView) -> str | None:
        rules = view.filters[action.symbol]
        if action.qty is None or action.qty < rules.min_qty:
            return "quantity below minimum"
        if not is_multiple(action.qty, rules.step):
            return "quantity is not a multiple of the step"
        for price in (action.limit_price, action.stop, action.take_profit):
            if price is not None and not is_multiple(price, rules.tick):
                return "price is not a multiple of the tick"
        price = self._notional_price(action, view)
        if price is not None and action.qty * price < rules.min_notional:
            return "notional below minimum"
        return None

    @staticmethod
    def _notional_price(action: Action, view: AccountView) -> Decimal | None:
        if action.kind is ActionKind.ENTRY:
            return action.limit_price
        if action.kind is ActionKind.PROTECT:
            return action.stop
        position = view.positions.get(action.symbol)
        return position.mark if position else None

    def _check_balance(self, action: Action, view: AccountView) -> str | None:
        qty = action.qty or ZERO
        if action.kind is ActionKind.ENTRY:
            needed = qty * (action.limit_price or ZERO)
            return None if needed <= view.free_quote else "not enough quote balance"
        owned = view.owned_base.get(action.symbol, ZERO)
        return None if qty <= owned else "not enough base balance"

    def _check_protection(self, action: Action, view: AccountView) -> str | None:
        stop, target = action.stop, action.take_profit
        if stop is None or target is None or not ZERO < stop < target:
            return "stop and target must be defined"
        return None

    _CHECKS: ClassVar[dict[Check, Callable[["RiskManager", Action, AccountView], str | None]]] = {
        Check.MODE: _check_mode,
        Check.STATE: _check_state,
        Check.DATA: _check_data,
        Check.LOSS_LIMITS: _check_loss_limits,
        Check.RATE: _check_rate,
        Check.EXPOSURE: _check_exposure,
        Check.PRICE: _check_price,
        Check.FILTERS: _check_filters,
        Check.BALANCE: _check_balance,
        Check.PROTECTION: _check_protection,
    }

    # Persistence support: the caller stores this and passes it back after a restart.

    def snapshot(self) -> dict[str, Any]:
        return {
            "locks": {name: asdict(lock) for name, lock in self._locks.items()},
            "kill_level": self._kill_level,
            "day": self._day,
            "week": self._week,
            "day_start": str(self._day_start),
            "week_start": str(self._week_start),
            "high_water": str(self._high_water),
            "losing_streak": self._losing_streak,
            "last_close_ms": self._last_close_ms,
            "orders": list(self._orders),
            "rejects": list(self._rejects),
        }

    def restore(self, data: dict[str, Any]) -> None:
        self._locks = {
            name: Lock(
                TradingState(lock["state"]), lock["reason"], lock["period"], lock["acknowledged"]
            )
            for name, lock in data["locks"].items()
        }
        self._kill_level = data["kill_level"]
        self._day, self._week = data["day"], data["week"]
        self._day_start = Decimal(data["day_start"])
        self._week_start = Decimal(data["week_start"])
        self._high_water = Decimal(data["high_water"])
        self._losing_streak = data["losing_streak"]
        self._last_close_ms = data["last_close_ms"]
        self._orders = deque(data["orders"])
        self._rejects = deque(data["rejects"])


def _drop_before(times: deque[int], cutoff: int) -> None:
    while times and times[0] <= cutoff:
        times.popleft()
