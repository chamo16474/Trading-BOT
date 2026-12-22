"""Candles as exact fixed-point integers (value x 10^8), stored in Parquet."""

import hashlib
import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pyarrow as pa
import pyarrow.parquet as pq

from tradebot.core.clock import INTERVAL_MS
from tradebot.core.types import Bar

SCALE = 10**8
COLUMNS = ("open_time", "open", "high", "low", "close", "volume")

IntArray = npt.NDArray[np.int64]


@dataclass(frozen=True, slots=True)
class Candles:
    symbol: str
    interval: str
    open_time: IntArray
    open: IntArray
    high: IntArray
    low: IntArray
    close: IntArray
    volume: IntArray

    def __len__(self) -> int:
        return len(self.open_time)

    def columns(self) -> list[IntArray]:
        return [getattr(self, name) for name in COLUMNS]

    def between(self, start_ms: int, end_ms: int) -> "Candles":
        """Candles with start_ms <= open_time < end_ms."""
        low, high = np.searchsorted(self.open_time, [start_ms, end_ms])
        return Candles(self.symbol, self.interval, *(c[low:high].copy() for c in self.columns()))

    def digest(self) -> str:
        sha = hashlib.sha256(f"{self.symbol}|{self.interval}".encode())
        for column in self.columns():
            sha.update(np.ascontiguousarray(column).data)
        return sha.hexdigest()

    def bars(self) -> list[Bar]:
        step = INTERVAL_MS[self.interval]
        previous: int | None = None
        result = []
        for time, *values in zip(*(c.tolist() for c in self.columns()), strict=True):
            o, h, low, c, v = (from_fixed(value) for value in values)
            gap = previous is not None and time - previous != step
            result.append(Bar(self.symbol, self.interval, time, time + step, o, h, low, c, v, gap))
            previous = time
        return result


def from_fixed(value: int) -> Decimal:
    return Decimal(value).scaleb(-8).normalize()


def to_fixed(value: Decimal) -> int:
    scaled = value * SCALE
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{value} has more than 8 decimal places")
    return int(scaled)


def merge(symbol: str, interval: str, parts: list[Candles]) -> Candles:
    """Upsert on open_time: for a repeated candle the last part wins."""
    if not parts:
        empty = np.empty(0, dtype=np.int64)
        return Candles(symbol, interval, empty, empty, empty, empty, empty, empty)
    stacked = [
        np.concatenate(columns) for columns in zip(*(p.columns() for p in parts), strict=True)
    ]
    # np.unique keeps the first match, so search the reversed array to keep the last.
    _, first = np.unique(stacked[0][::-1], return_index=True)
    keep = len(stacked[0]) - 1 - first
    return Candles(symbol, interval, *(column[keep] for column in stacked))


class CandleStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    def path(self, symbol: str, interval: str) -> Path:
        return self._root / f"{symbol}-{interval}.parquet"

    def write(self, candles: Candles) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        path = self.path(candles.symbol, candles.interval)
        table = pa.table(dict(zip(COLUMNS, candles.columns(), strict=True)))
        temporary = path.with_suffix(".tmp")
        pq.write_table(table, temporary, compression="zstd", row_group_size=100_000)
        os.replace(temporary, path)  # a crash never leaves a half-written file

    def read(
        self, symbol: str, interval: str, start_ms: int | None = None, end_ms: int | None = None
    ) -> Candles:
        path = self.path(symbol, interval)
        if not path.exists():
            raise FileNotFoundError(f"{path} is missing; run `tradebot data update` first")
        conditions = []
        if start_ms is not None:
            conditions.append(("open_time", ">=", start_ms))
        if end_ms is not None:
            conditions.append(("open_time", "<", end_ms))
        table = pq.read_table(path, columns=list(COLUMNS), filters=conditions or None)
        columns = [table[name].to_numpy().astype(np.int64, copy=False) for name in COLUMNS]
        return Candles(symbol, interval, *columns)
