"""Download, verify and store history."""

import json
import logging
import time
from dataclasses import asdict
from pathlib import Path

import httpx

from tradebot.config.settings import Settings
from tradebot.core.clock import to_datetime
from tradebot.data import bulk_loader, quality, rest_klines
from tradebot.data.candle_store import Candles, CandleStore, merge

log = logging.getLogger(__name__)
MANIFEST = "manifest.json"


def update(settings: Settings, data_dir: Path, intervals: list[str]) -> list[quality.QualityReport]:
    store = CandleStore(data_dir)
    reports = []
    timeout = httpx.Timeout(60, connect=15)
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for symbol in settings.symbols:
            for interval in intervals:
                candles = _load(client, store, symbol, interval)
                report = quality.inspect(candles)
                if report.invalid:
                    raise ValueError(f"{symbol} {interval}: {report.invalid} impossible candles")
                store.write(candles)
                _update_manifest(data_dir, candles, report)
                reports.append(report)
                log.info(
                    "%s %s: %d candles, %d gaps, %d missing",
                    symbol, interval, report.rows, len(report.gaps), report.missing,
                )  # fmt: skip
    return reports


def _load(client: httpx.Client, store: CandleStore, symbol: str, interval: str) -> Candles:
    start = bulk_loader.FIRST_MONTH
    parts: list[Candles] = []
    if store.path(symbol, interval).exists():
        existing = store.read(symbol, interval)
        parts.append(existing)
        start = to_datetime(int(existing.open_time[-1])).date()
    parts += bulk_loader.load_history(client, symbol, interval, start, progress=log.info)
    candles, dropped = quality.drop_misaligned(merge(symbol, interval, parts))
    if dropped:
        log.warning("%s %s: dropped %d candles off the time grid", symbol, interval, dropped)
    gaps = quality.find_gaps(candles)
    now_ms = int(time.time() * 1000)
    filled = rest_klines.fill_gaps(client, symbol, interval, gaps, now_ms)
    if not filled:
        return candles
    return quality.drop_misaligned(merge(symbol, interval, [candles, *filled]))[0]


def _update_manifest(data_dir: Path, candles: Candles, report: quality.QualityReport) -> None:
    path = data_dir / MANIFEST
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    manifest[f"{candles.symbol}-{candles.interval}"] = {
        "sha256": candles.digest(),
        **asdict(report),
    }
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def verify(settings: Settings, data_dir: Path, intervals: list[str]) -> list[str]:
    """Compare stored candles with the manifest. Returns the problems found."""
    path = data_dir / MANIFEST
    if not path.exists():
        return ["no manifest; run `tradebot data update`"]
    manifest = json.loads(path.read_text(encoding="utf-8"))
    store = CandleStore(data_dir)
    problems = []
    for symbol in settings.symbols:
        for interval in intervals:
            name = f"{symbol}-{interval}"
            if name not in manifest or not store.path(symbol, interval).exists():
                problems.append(f"{name}: missing")
            elif store.read(symbol, interval).digest() != manifest[name]["sha256"]:
                problems.append(f"{name}: contents do not match the manifest")
    return problems
