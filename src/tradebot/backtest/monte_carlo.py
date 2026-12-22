"""Bootstrap of closed trades: loss streaks, drawdown and profit factor ranges."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class MonteCarloResult:
    runs: int
    trades_per_run: int
    max_losing_streak: int  # reached in fewer than `streak_probability` of runs
    median_streak: int
    drawdown_p95: float
    profit_factor_p05: float
    probability_of_loss: float


def bootstrap(
    returns: Sequence[float], runs: int, trades_per_run: int, seed: int, streak_probability: float
) -> MonteCarloResult:
    """`returns` are net results as a fraction of equity at entry."""
    if not returns:
        raise ValueError("no trades to resample")
    rng = np.random.default_rng(seed)
    sample = rng.choice(np.asarray(returns, dtype=float), size=(runs, trades_per_run))

    streak = np.zeros(runs, dtype=int)
    longest = np.zeros(runs, dtype=int)
    for column in (sample < 0).T:
        streak = np.where(column, streak + 1, 0)
        longest = np.maximum(longest, streak)
    limit = 1
    while (longest >= limit).mean() >= streak_probability:
        limit += 1

    equity = np.cumprod(1 + sample, axis=1)
    peaks = np.maximum(np.maximum.accumulate(equity, axis=1), 1.0)
    drawdowns = (1 - equity / peaks).max(axis=1)
    gains = np.where(sample > 0, sample, 0).sum(axis=1)
    losses = -np.where(sample < 0, sample, 0).sum(axis=1)
    factors = np.divide(gains, losses, out=np.full(runs, np.inf), where=losses > 0)
    return MonteCarloResult(
        runs=runs,
        trades_per_run=trades_per_run,
        max_losing_streak=limit,
        median_streak=int(np.median(longest)),
        drawdown_p95=float(np.quantile(drawdowns, 0.95)),
        profit_factor_p05=float(np.quantile(factors, 0.05, method="lower")),
        probability_of_loss=float((equity[:, -1] < 1).mean()),
    )
