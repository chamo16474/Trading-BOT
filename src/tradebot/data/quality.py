"""Finds missing, repeated and impossible candles. It never repairs or forward-fills."""

from dataclasses import dataclass

import numpy as np

from tradebot.core.clock import INTERVAL_MS
from tradebot.data.candle_store import Candles

OUTLIER_RANGE = 0.5  # a 1m candle whose high is 50% above its low deserves a look


@dataclass(frozen=True, slots=True)
class Gap:
    start_ms: int  # open time of the first missing candle
    end_ms: int  # open time of the next candle that exists
    missing: int


@dataclass(frozen=True, slots=True)
class QualityReport:
    symbol: str
    interval: str
    rows: int
    first_ms: int
    last_ms: int
    gaps: tuple[Gap, ...]
    invalid: int
    outliers: int

    @property
    def missing(self) -> int:
        return sum(gap.missing for gap in self.gaps)


def find_gaps(candles: Candles) -> list[Gap]:
    step = INTERVAL_MS[candles.interval]
    times = candles.open_time
    return [
        Gap(int(times[i]) + step, int(times[i + 1]), int((times[i + 1] - times[i]) // step - 1))
        for i in np.flatnonzero(np.diff(times) != step)
    ]


def drop_misaligned(candles: Candles) -> tuple[Candles, int]:
    """Remove candles that do not start on the interval grid, and count them.

    Binance's archive has some after its outages of December 2017 and February 2018.
    Moving them onto the grid would invent prices, so they become gaps instead.
    """
    keep = candles.open_time % INTERVAL_MS[candles.interval] == 0
    dropped = int(np.count_nonzero(~keep))
    if dropped == 0:
        return candles, 0
    columns = (column[keep] for column in candles.columns())
    return Candles(candles.symbol, candles.interval, *columns), dropped


def inspect(candles: Candles) -> QualityReport:
    if len(candles) == 0:
        raise ValueError(f"no candles for {candles.symbol} {candles.interval}")
    if np.any(np.diff(candles.open_time) <= 0):
        raise ValueError("candles are repeated or out of order")
    body_high = np.maximum(candles.open, candles.close)
    body_low = np.minimum(candles.open, candles.close)
    invalid = (candles.low <= 0) | (candles.high < body_high) | (candles.low > body_low)
    outliers = candles.high > candles.low * (1 + OUTLIER_RANGE)
    return QualityReport(
        symbol=candles.symbol,
        interval=candles.interval,
        rows=len(candles),
        first_ms=int(candles.open_time[0]),
        last_ms=int(candles.open_time[-1]),
        gaps=tuple(find_gaps(candles)),
        invalid=int(np.count_nonzero(invalid)),
        outliers=int(np.count_nonzero(outliers)) if candles.interval == "1m" else 0,
    )
