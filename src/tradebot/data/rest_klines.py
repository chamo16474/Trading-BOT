"""Fill gaps through the public klines endpoint. No API key is needed."""

import json
from decimal import Decimal

import httpx
import numpy as np

from tradebot.core.clock import INTERVAL_MS
from tradebot.data.bulk_loader import fetch
from tradebot.data.candle_store import Candles, to_fixed
from tradebot.data.quality import Gap

URL = "https://data-api.binance.vision/api/v3/klines"
MAX_CANDLES = 1000


def fetch_range(
    client: httpx.Client, symbol: str, interval: str, start_ms: int, end_ms: int, now_ms: int
) -> list[Candles]:
    """Closed candles with start_ms <= open_time < end_ms."""
    step = INTERVAL_MS[interval]
    parts = []
    while start_ms < end_ms:
        params = httpx.QueryParams(
            symbol=symbol, interval=interval, startTime=start_ms, endTime=end_ms - 1,
            limit=MAX_CANDLES,
        )  # fmt: skip
        content = fetch(client, f"{URL}?{params}")
        rows = [row for row in json.loads(content or b"[]") if row[0] + step <= now_ms]
        if not rows:
            break
        columns = [np.array([row[0] for row in rows], dtype=np.int64)]
        for index in range(1, 6):
            values = [to_fixed(Decimal(row[index])) for row in rows]
            columns.append(np.array(values, dtype=np.int64))
        parts.append(Candles(symbol, interval, *columns))
        start_ms = rows[-1][0] + step
    return parts


def fill_gaps(
    client: httpx.Client, symbol: str, interval: str, gaps: list[Gap], now_ms: int
) -> list[Candles]:
    return [
        part
        for gap in gaps
        for part in fetch_range(client, symbol, interval, gap.start_ms, gap.end_ms, now_ms)
    ]
