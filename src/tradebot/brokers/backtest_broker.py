"""Synchronous fill simulator driven by the backtest engine."""

from decimal import Decimal

from tradebot.backtest.fills import (
    ExitFill,
    FillCosts,
    entry_price,
    market_exit_price,
    match_protection,
)
from tradebot.core.enums import ActionKind, Side
from tradebot.core.types import Action, Bar, Fill
from tradebot.data.candle_store import Candles
from tradebot.portfolio.portfolio import Position


class BacktestBroker:
    def __init__(self, costs: FillCosts) -> None:
        self._costs = costs
        self._queue: dict[str, Action] = {}
        self._next_id = 1

    def submit(self, action: Action) -> None:
        self._queue[action.symbol] = action

    def take_queued(self, symbol: str, kind: ActionKind) -> Action | None:
        action = self._queue.get(symbol)
        return self._queue.pop(symbol) if action and action.kind is kind else None

    def fill_entry(self, action: Action, bar: Bar) -> Fill | None:
        assert action.limit_price is not None and action.qty is not None
        price = entry_price(bar.open, action.limit_price, self._costs.slip)
        if price is None:
            return None
        quote_fee = self._costs.fees_in_bnb
        notional = price * action.qty if quote_fee else action.qty
        return self._fill(
            action.signal_id, action.symbol, Side.BUY, price, action.qty,
            notional * self._costs.fee, "QUOTE" if quote_fee else "BASE", bar.open_time,
        )  # fmt: skip

    def fill_market_exit(self, position: Position, bar: Bar) -> Fill:
        return self._sell(position, market_exit_price(bar.open, self._costs.slip), bar.open_time)

    def close_at_end(self, position: Position, bar: Bar) -> Fill:
        """Sell at the last close, because the test period is over."""
        return self._sell(position, market_exit_price(bar.close, self._costs.slip), bar.close_time)

    def match(self, position: Position, bar: Bar, minutes: Candles) -> tuple[Fill, ExitFill] | None:
        hit = match_protection(bar, minutes, position.stop, position.take_profit, self._costs.slip)
        return (self._sell(position, hit.price, hit.time_ms), hit) if hit else None

    def _sell(self, position: Position, price: Decimal, time_ms: int) -> Fill:
        fee = price * position.qty * self._costs.fee
        return self._fill(
            position.signal_id, position.symbol, Side.SELL, price, position.qty, fee, "QUOTE",
            time_ms,
        )  # fmt: skip

    def _fill(
        self, signal_id: str, symbol: str, side: Side, price: Decimal, qty: Decimal,
        fee: Decimal, fee_asset: str, time_ms: int,
    ) -> Fill:  # fmt: skip
        fill = Fill(
            trade_id=self._next_id,
            client_order_id=f"sim-{signal_id}-{side.value.lower()}",
            symbol=symbol,
            side=side,
            price=price,
            qty=qty,
            fee=fee,
            fee_asset=fee_asset,
            is_maker=False,
            time_ms=time_ms,
        )
        self._next_id += 1
        return fill
