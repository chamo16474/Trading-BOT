"""Fill rules (Instruction.md section 9). Pure functions."""

from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from tradebot.core.types import Bar
from tradebot.data.candle_store import Candles, from_fixed, to_fixed

STOP, TAKE_PROFIT = "STOP", "TAKE_PROFIT"


@dataclass(frozen=True, slots=True)
class FillCosts:
    fee: Decimal  # per side
    slip: Decimal  # per side
    fees_in_bnb: bool = False


@dataclass(frozen=True, slots=True)
class ExitFill:
    price: Decimal
    reason: str
    time_ms: int
    minute: int  # index into the minute candles; -1 when they do not show the touch


def entry_price(open_: Decimal, limit: Decimal, slip: Decimal) -> Decimal | None:
    """Limit entry at the next open, or None when it does not fill."""
    price = open_ * (1 + slip)
    return price if price <= limit else None


def market_exit_price(open_: Decimal, slip: Decimal) -> Decimal:
    return open_ * (1 - slip)


def stop_price(open_: Decimal, stop: Decimal, slip: Decimal) -> Decimal:
    return min(stop, open_) * (1 - slip)


def match_protection(
    bar: Bar, minutes: Candles, stop: Decimal, take_profit: Decimal, slip: Decimal
) -> ExitFill | None:
    """Decide whether the stop or the target filled inside `bar`.

    The bar decides whether a level was touched. Its 1m candles decide when, and which
    level came first. If they cannot tell, the stop is assumed.
    """
    stop_hit = bar.low <= stop
    target_hit = bar.high > take_profit
    if not stop_hit and not target_hit:
        return None

    stop_at = _first(minutes.low <= to_fixed(stop)) if stop_hit else -1
    target_at = _first(minutes.high > to_fixed(take_profit)) if target_hit else -1
    target_first = target_hit and (not stop_hit or 0 <= target_at < stop_at)
    if target_first:
        return ExitFill(take_profit, TAKE_PROFIT, _time(bar, minutes, target_at), target_at)

    open_ = from_fixed(int(minutes.open[stop_at])) if stop_at >= 0 else bar.open
    return ExitFill(stop_price(open_, stop, slip), STOP, _time(bar, minutes, stop_at), stop_at)


def _first(mask: np.ndarray) -> int:
    return int(mask.argmax()) if mask.any() else -1


def _time(bar: Bar, minutes: Candles, index: int) -> int:
    return int(minutes.open_time[index]) + 60_000 if index >= 0 else bar.close_time
