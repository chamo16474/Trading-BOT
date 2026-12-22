"""Bulk history from data.binance.vision: monthly zips, then daily zips for recent days."""

import hashlib
import io
import zipfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.csv as pv

from tradebot.data.candle_store import Candles

BASE_URL = "https://data.binance.vision/data/spot"
FIRST_MONTH = date(2017, 8, 1)  # Binance launched in August 2017
DOWNLOAD_THREADS = 8
ATTEMPTS = 4

_FIELDS = [
    "open_time", "open", "high", "low", "close", "volume",
    "close_time", "quote_volume", "trades", "taker_base", "taker_quote", "ignore",
]  # fmt: skip
_PRICE = pa.decimal128(18, 8)
# Milliseconds need 13 digits until the year 2286; microseconds need 16.
_MICROSECOND_THRESHOLD = 10**14


class ChecksumError(RuntimeError):
    pass


def parse_zip(content: bytes, symbol: str, interval: str) -> Candles:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = archive.namelist()
        if len(names) != 1:
            raise ValueError(f"expected one file in the archive, found {names}")
        raw = archive.read(names[0])
    header = raw[:9] == b"open_time"
    types: dict[str, pa.DataType] = dict.fromkeys(_FIELDS[1:6], _PRICE)
    types["open_time"] = pa.int64()
    table = pv.read_csv(
        io.BytesIO(raw),
        read_options=pv.ReadOptions(column_names=_FIELDS, skip_rows=int(header)),
        convert_options=pv.ConvertOptions(column_types=types, include_columns=_FIELDS[:6]),
    ).combine_chunks()
    times = normalise_ms(table["open_time"].to_numpy())
    return Candles(symbol, interval, times, *(_unscaled(table[name]) for name in _FIELDS[1:6]))


def normalise_ms(times: np.ndarray) -> np.ndarray:
    """Spot files switched to microseconds on 2025-01-01. Detect the unit per file."""
    if len(times) == 0:
        return times
    micro = times > _MICROSECOND_THRESHOLD
    if micro.all():
        milliseconds: np.ndarray = times // 1000
        return milliseconds
    if micro.any():
        raise ValueError("one file mixes timestamp units")
    return times.copy()


def _unscaled(column: pa.ChunkedArray) -> np.ndarray:
    """decimal128(18, 8) to integers: every value fits in the low 64 bits."""
    chunks = [
        np.frombuffer(chunk.buffers()[1], dtype="<i8")[2 * chunk.offset :][: 2 * len(chunk) : 2]
        for chunk in column.chunks
    ]
    if column.null_count:
        raise ValueError("empty price field")
    return np.concatenate(chunks).astype(np.int64) if chunks else np.empty(0, dtype=np.int64)


def fetch(client: httpx.Client, url: str) -> bytes | None:
    """Download with retries. Returns None when the file does not exist."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = client.get(url)
            if response.status_code == 404:
                return None
            response.raise_for_status()
            return response.content
        except httpx.HTTPError:
            if attempt == ATTEMPTS:
                raise
    raise AssertionError("unreachable")


def download(
    client: httpx.Client, period: str, symbol: str, interval: str, label: str
) -> Candles | None:
    name = f"{symbol}-{interval}-{label}.zip"
    url = f"{BASE_URL}/{period}/klines/{symbol}/{interval}/{name}"
    content = fetch(client, url)
    if content is None:
        return None
    checksum = fetch(client, f"{url}.CHECKSUM")
    if checksum is None:
        raise ChecksumError(f"{name}: checksum file is missing")
    if hashlib.sha256(content).hexdigest() != checksum.decode().split()[0].lower():
        raise ChecksumError(f"{name}: checksum does not match")
    return parse_zip(content, symbol, interval)


def load_history(
    client: httpx.Client,
    symbol: str,
    interval: str,
    start: date = FIRST_MONTH,
    today: date | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> list[Candles]:
    """All published candles from `start` to yesterday."""
    today = today or datetime.now(UTC).date()
    months = list(_months(start.replace(day=1), today.replace(day=1)))
    with ThreadPoolExecutor(DOWNLOAD_THREADS) as pool:
        monthly = list(
            pool.map(lambda m: download(client, "monthly", symbol, interval, f"{m:%Y-%m}"), months)
        )
        found = [i for i, part in enumerate(monthly) if part is not None]
        if not found:
            raise RuntimeError(f"no history found for {symbol} {interval}")
        absent = [months[i] for i in range(found[0], found[-1]) if monthly[i] is None]
        if absent:
            raise RuntimeError(f"{symbol} {interval}: monthly files missing for {absent}")
        # The newest month is published late, so cover the rest with daily files.
        day = _next_month(months[found[-1]])
        days = [day + timedelta(n) for n in range((today - day).days)]
        daily = list(
            pool.map(lambda d: download(client, "daily", symbol, interval, f"{d:%Y-%m-%d}"), days)
        )
    parts = [part for part in [*monthly, *daily] if part is not None]
    progress(f"{symbol} {interval}: {len(parts)} files, all checksums match")
    return parts


def _months(first: date, end: date) -> Iterator[date]:
    while first < end:
        yield first
        first = _next_month(first)


def _next_month(month: date) -> date:
    return (month.replace(day=1) + timedelta(days=32)).replace(day=1)
