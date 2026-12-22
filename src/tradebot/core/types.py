"""Immutable data types. Times are UTC milliseconds, money is Decimal."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal

from tradebot.core.enums import ActionKind, Mode, RiskActionKind, Side, SignalAction

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Bar:
    symbol: str
    timeframe: str
    open_time: int
    close_time: int  # open_time + interval; the bar is visible only from here
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    gap_before: bool = False


@dataclass(frozen=True, slots=True)
class Signal:
    signal_id: str
    symbol: str
    close_time: int
    action: SignalAction
    reason_code: str
    entry_ref: Decimal | None = None
    stop: Decimal | None = None
    take_profit: Decimal | None = None
    features: Mapping[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Action:
    kind: ActionKind
    symbol: str
    signal_id: str
    reason: str
    qty: Decimal | None = None
    limit_price: Decimal | None = None
    stop: Decimal | None = None
    take_profit: Decimal | None = None
    risk_amount: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Fill:
    trade_id: int
    client_order_id: str
    symbol: str
    side: Side
    price: Decimal
    qty: Decimal
    fee: Decimal
    fee_asset: str
    is_maker: bool
    time_ms: int


@dataclass(frozen=True, slots=True)
class SymbolFilters:
    tick: Decimal
    step: Decimal
    min_qty: Decimal
    min_notional: Decimal


@dataclass(frozen=True, slots=True)
class Quote:
    bid: Decimal
    ask: Decimal
    ask_qty: Decimal


@dataclass(frozen=True, slots=True)
class PositionView:
    symbol: str
    qty: Decimal
    mark: Decimal

    @property
    def notional(self) -> Decimal:
        return self.qty * self.mark


@dataclass(frozen=True, slots=True)
class AccountView:
    """Everything the decision layer may know about the account at one instant."""

    now_ms: int
    mode: Mode  # mode of the connected adapter
    equity: Decimal
    free_quote: Decimal
    filters: Mapping[str, SymbolFilters]
    positions: Mapping[str, PositionView] = field(default_factory=dict)
    # Entries approved but not filled yet: symbol -> quote reserved at the limit price.
    reserved: Mapping[str, Decimal] = field(default_factory=dict)
    # Base coins the bot owns, including those locked by its own OCO.
    owned_base: Mapping[str, Decimal] = field(default_factory=dict)
    # Live-only measurements. They stay empty in backtests.
    quotes: Mapping[str, Quote] = field(default_factory=dict)
    data_age_ms: int | None = None
    clock_offset_ms: int | None = None

    @property
    def open_notional(self) -> Decimal:
        held = sum((p.notional for p in self.positions.values()), ZERO)
        return held + sum(self.reserved.values(), ZERO)

    def with_reservation(self, symbol: str, notional: Decimal) -> "AccountView":
        return replace(
            self,
            free_quote=self.free_quote - notional,
            reserved={**self.reserved, symbol: notional},
        )


@dataclass(frozen=True, slots=True)
class RiskAction:
    kind: RiskActionKind
    reason: str
    critical: bool = False


@dataclass(frozen=True, slots=True)
class Verdict:
    approved: bool
    reject_code: str | None = None
    checks: Mapping[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    risk_actions: tuple[RiskAction, ...] = ()
