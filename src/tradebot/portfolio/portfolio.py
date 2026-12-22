"""Cash, positions and realised results. Knows nothing about Binance."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from tradebot.core.enums import Mode, Side
from tradebot.core.money import floor_to
from tradebot.core.types import ZERO, AccountView, Action, Fill, PositionView, SymbolFilters


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    signal_id: str
    qty: Decimal  # sellable quantity, a multiple of the step size
    entry_price: Decimal
    cost: Decimal  # quote paid
    stop: Decimal
    take_profit: Decimal
    risk_amount: Decimal
    equity_at_entry: Decimal
    opened_ms: int


@dataclass(frozen=True, slots=True)
class ClosedTrade:
    symbol: str
    signal_id: str
    opened_ms: int
    closed_ms: int
    qty: Decimal
    entry_price: Decimal
    exit_price: Decimal
    exit_reason: str
    net_pnl: Decimal
    r_multiple: Decimal
    return_pct: Decimal  # net_pnl / equity at entry


class Portfolio:
    def __init__(self, cash: Decimal, filters: Mapping[str, SymbolFilters]) -> None:
        self.cash = cash
        self.positions: dict[str, Position] = {}
        # Leftovers under one step. Left out of equity until the next position absorbs them.
        self.dust: dict[str, Decimal] = {}
        self._filters = filters

    def equity(self, marks: Mapping[str, Decimal]) -> Decimal:
        return self.cash + sum((p.qty * marks[s] for s, p in self.positions.items()), ZERO)

    def open(self, action: Action, fill: Fill, equity: Decimal) -> Position:
        if fill.side is not Side.BUY or fill.symbol in self.positions:
            raise ValueError("an entry needs a BUY fill and no open position")
        if action.stop is None or action.take_profit is None or action.risk_amount is None:
            raise ValueError("a position cannot exist without a stop and a target")
        cost = fill.price * fill.qty
        fee_in_base = fill.fee_asset != "QUOTE"
        spent = cost if fee_in_base else cost + fill.fee
        if spent > self.cash:
            raise ValueError("cash would become negative")
        received = fill.qty - fill.fee if fee_in_base else fill.qty
        total = received + self.dust.get(fill.symbol, ZERO)
        qty = floor_to(total, self._filters[fill.symbol].step)
        self.cash -= spent
        self.dust[fill.symbol] = total - qty
        position = Position(
            symbol=fill.symbol,
            signal_id=action.signal_id,
            qty=qty,
            entry_price=fill.price,
            cost=spent,
            stop=action.stop,
            take_profit=action.take_profit,
            risk_amount=action.risk_amount,
            equity_at_entry=equity,
            opened_ms=fill.time_ms,
        )
        self.positions[fill.symbol] = position
        return position

    def close(self, fill: Fill, reason: str) -> ClosedTrade:
        position = self.positions[fill.symbol]
        if fill.side is not Side.SELL or fill.qty != position.qty:
            raise ValueError("a close must sell the whole position")
        proceeds = fill.price * fill.qty - fill.fee
        self.cash += proceeds
        del self.positions[fill.symbol]
        net_pnl = proceeds - position.cost
        return ClosedTrade(
            symbol=position.symbol,
            signal_id=position.signal_id,
            opened_ms=position.opened_ms,
            closed_ms=fill.time_ms,
            qty=position.qty,
            entry_price=position.entry_price,
            exit_price=fill.price,
            exit_reason=reason,
            net_pnl=net_pnl,
            r_multiple=net_pnl / position.risk_amount,
            return_pct=net_pnl / position.equity_at_entry,
        )

    def view(self, now_ms: int, mode: Mode, marks: Mapping[str, Decimal]) -> AccountView:
        return AccountView(
            now_ms=now_ms,
            mode=mode,
            equity=self.equity(marks),
            free_quote=self.cash,
            filters=self._filters,
            positions={
                symbol: PositionView(symbol, position.qty, marks[symbol])
                for symbol, position in self.positions.items()
            },
            owned_base={symbol: position.qty for symbol, position in self.positions.items()},
        )
