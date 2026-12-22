"""Indicators over closed bars. Every value depends only on a fixed-length window,
so live trading and backtests give identical results whatever the start date."""

from collections.abc import Sequence
from decimal import Decimal
from itertools import pairwise

from tradebot.core.types import ZERO, Bar


def sma_close(bars: Sequence[Bar], period: int) -> Decimal:
    _require(bars, period)
    return sum((bar.close for bar in bars[-period:]), ZERO) / period


def atr(bars: Sequence[Bar], period: int) -> Decimal:
    """Simple mean of the last `period` true ranges. Needs period + 1 bars."""
    _require(bars, period + 1)
    window = bars[-(period + 1) :]
    total = ZERO
    for previous, bar in pairwise(window):
        total += max(bar.high, previous.close) - min(bar.low, previous.close)
    return total / period


def prior_high(bars: Sequence[Bar], lookback: int) -> Decimal:
    """Highest high of the `lookback` bars before the latest one."""
    _require(bars, lookback + 1)
    return max(bar.high for bar in bars[-(lookback + 1) : -1])


def prior_low(bars: Sequence[Bar], lookback: int) -> Decimal:
    _require(bars, lookback + 1)
    return min(bar.low for bar in bars[-(lookback + 1) : -1])


def has_gap(bars: Sequence[Bar], length: int) -> bool:
    """True when candles are missing between any of the last `length` bars."""
    return any(bar.gap_before for bar in bars[-length:][1:])


def _require(bars: Sequence[Bar], count: int) -> None:
    if len(bars) < count:
        raise ValueError(f"need {count} bars, got {len(bars)}")
