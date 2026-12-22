"""Performance statistics. Floats are fine here: nothing below sizes or places an order."""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from tradebot.backtest.engine import BacktestResult, FloatArray
from tradebot.core.clock import DAY_MS
from tradebot.core.types import Bar
from tradebot.portfolio.portfolio import ClosedTrade

YEAR_MS = 365.25 * DAY_MS


@dataclass(frozen=True, slots=True)
class Metrics:
    trades: int
    win_rate: float
    profit_factor: float
    expectancy_r: float
    total_return: float
    annual_return: float
    max_drawdown: float

    @property
    def net_profitable(self) -> bool:
        return self.total_return > 0


def profit_factor(trades: Sequence[ClosedTrade]) -> float:
    """Gross profit / gross loss. No losses gives infinity, no trades gives zero."""
    results = [float(trade.net_pnl) for trade in trades]
    gains = sum(r for r in results if r > 0)
    losses = -sum(r for r in results if r < 0)
    if losses == 0:
        return math.inf if gains > 0 else 0.0
    return gains / losses


def annualise(growth: float, duration_ms: float) -> float:
    """Yearly return for a growth factor such as 1.10."""
    return growth ** (YEAR_MS / duration_ms) - 1 if growth > 0 else -1.0


def summarise(
    trades: Sequence[ClosedTrade], growth: float, max_drawdown: float, duration_ms: float
) -> Metrics:
    count = len(trades)
    return Metrics(
        trades=count,
        win_rate=sum(t.net_pnl > 0 for t in trades) / count if count else 0.0,
        profit_factor=profit_factor(trades),
        expectancy_r=sum(float(t.r_multiple) for t in trades) / count if count else 0.0,
        total_return=growth - 1,
        annual_return=annualise(growth, duration_ms),
        max_drawdown=max_drawdown,
    )


def growth_of(result: BacktestResult) -> float:
    return float(result.final_equity / result.initial_equity)


def of_result(result: BacktestResult) -> Metrics:
    return summarise(
        result.trades, growth_of(result), result.max_drawdown, result.end_ms - result.start_ms
    )


def stitch(results: Sequence[BacktestResult]) -> tuple[float, float]:
    """Compound consecutive runs. Returns total growth and the drawdown across them all."""
    growth, peak, worst = 1.0, 1.0, 0.0
    for result in results:
        if len(result.curve) == 0:
            raise ValueError("stitching needs runs made with keep_curve=True")
        curve = growth * result.curve / float(result.initial_equity)
        peaks = np.maximum(np.maximum.accumulate(curve), peak)
        worst = max(worst, float((1 - curve / peaks).max()))
        peak = float(peaks[-1])
        growth *= growth_of(result)
    return growth, worst


def buy_and_hold(
    bars: Sequence[Bar], timeframe: str, start_ms: int, end_ms: int, fee: float
) -> tuple[float, float]:
    """Equal split at the start, then hold. Returns growth and drawdown on bar closes."""
    paths: list[FloatArray] = []
    for symbol in sorted({bar.symbol for bar in bars}):
        closes = np.array(
            [
                float(bar.close)
                for bar in bars
                if bar.symbol == symbol
                and bar.timeframe == timeframe
                and start_ms <= bar.close_time <= end_ms
            ]
        )
        if len(closes) == 0:
            raise ValueError(f"no {timeframe} bars for {symbol} in the period")
        paths.append(closes / closes[0])
    length = min(len(path) for path in paths)
    curve = np.mean([path[-length:] for path in paths], axis=0) * (1 - fee)
    peaks = np.maximum.accumulate(np.maximum(curve, 1 - fee))
    return float(curve[-1] * (1 - fee)), float((1 - curve / peaks).max())
