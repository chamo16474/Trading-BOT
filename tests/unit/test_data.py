import hashlib
import io
import zipfile
from datetime import date
from pathlib import Path

import httpx
import numpy as np
import pytest
from helpers import MONDAY, D, minute_candles

from tradebot.data import bulk_loader, quality, rest_klines
from tradebot.data.candle_store import Candles, CandleStore, from_fixed, merge, to_fixed

MINUTE = 60_000


def make_zip(times: list[int], header: bool = False) -> bytes:
    lines = ["open_time,open,high,low,close,volume,a,b,c,d,e,f"] if header else []
    lines += [f"{t},100.5,101.00000001,99,100,12.5,{t},1,1,1,1,0" for t in times]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("x.csv", "\n".join(lines) + "\n")
    return buffer.getvalue()


@pytest.mark.parametrize("header", [False, True])
@pytest.mark.parametrize("unit", [1, 1000])
def test_timestamp_unit_is_detected(unit: int, header: bool) -> None:  # Instruction test 18
    candles = bulk_loader.parse_zip(make_zip([MONDAY * unit], header), "BTCUSDT", "1m")
    assert candles.open_time.tolist() == [MONDAY]
    bar = candles.bars()[0]
    assert (bar.open, bar.high, bar.close_time) == (
        D("100.5"),
        D("101.00000001"),
        MONDAY + MINUTE,
    )


def test_mixed_units_are_rejected() -> None:
    with pytest.raises(ValueError, match="mixes"):
        bulk_loader.normalise_ms(np.array([MONDAY, MONDAY * 1000]))


def archive_client(files: dict[str, bytes], corrupt: str = "") -> httpx.Client:
    def respond(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        content = files.get(name.removesuffix(".CHECKSUM"))
        if content is None:
            return httpx.Response(404)
        if name.endswith(".CHECKSUM"):
            digest = hashlib.sha256(b"other" if name.startswith(corrupt or "-") else content)
            return httpx.Response(200, text=f"{digest.hexdigest()}  {name}\n")
        return httpx.Response(200, content=content)

    return httpx.Client(transport=httpx.MockTransport(respond))


def test_history_uses_monthly_then_daily_files() -> None:
    files = {
        "BTCUSDT-1m-2020-01.zip": make_zip([MONDAY]),
        "BTCUSDT-1m-2020-02-01.zip": make_zip([MONDAY + MINUTE]),
    }
    parts = bulk_loader.load_history(
        archive_client(files), "BTCUSDT", "1m", date(2019, 12, 1), date(2020, 2, 3)
    )
    assert merge("BTCUSDT", "1m", parts).open_time.tolist() == [MONDAY, MONDAY + MINUTE]


def test_missing_month_inside_the_history_is_an_error() -> None:
    files = {f"BTCUSDT-1m-2020-{m}.zip": make_zip([MONDAY]) for m in ("01", "03")}
    with pytest.raises(RuntimeError, match="missing"):
        bulk_loader.load_history(
            archive_client(files), "BTCUSDT", "1m", date(2020, 1, 1), date(2020, 4, 2)
        )


def test_checksum_mismatch_is_an_error() -> None:
    files = {"BTCUSDT-1m-2020-01.zip": make_zip([MONDAY])}
    client = archive_client(files, corrupt="BTCUSDT")
    with pytest.raises(bulk_loader.ChecksumError):
        bulk_loader.download(client, "monthly", "BTCUSDT", "1m", "2020-01")


def keep(candles: Candles, mask: np.ndarray) -> Candles:
    return Candles(candles.symbol, candles.interval, *(c[mask] for c in candles.columns()))


def test_gaps_are_found_and_flagged_not_filled() -> None:
    full = minute_candles("BTCUSDT", 1, 1)
    mask = np.ones(len(full), dtype=bool)
    mask[10:13] = False
    candles = keep(full, mask)
    gap = quality.Gap(MONDAY + 10 * MINUTE, MONDAY + 13 * MINUTE, 3)
    assert quality.find_gaps(candles) == [gap]
    assert quality.inspect(candles).missing == 3
    assert [i for i, bar in enumerate(candles.bars()) if bar.gap_before] == [10]


def test_misaligned_candles_become_gaps() -> None:
    full = minute_candles("BTCUSDT", 1, 1)
    full.open_time[5:7] += 40_799
    candles, dropped = quality.drop_misaligned(full)
    assert dropped == 2
    assert quality.find_gaps(candles)[0].missing == 2


def test_impossible_candles_are_counted() -> None:
    candles = minute_candles("BTCUSDT", 1, 1)
    candles.high[3] = candles.low[3] - 1
    assert quality.inspect(candles).invalid == 1


def test_merge_upserts_and_store_round_trips(tmp_path: Path) -> None:
    old = minute_candles("BTCUSDT", 1, 1)
    new = keep(minute_candles("BTCUSDT", 1, 2), np.arange(1440) >= 1400)
    merged = merge("BTCUSDT", "1m", [old, new])
    assert len(merged) == 1440
    assert merged.close[1399] == old.close[1399]
    assert merged.close[1400] == new.close[0]

    store = CandleStore(tmp_path)
    store.write(merged)
    assert store.read("BTCUSDT", "1m").digest() == merged.digest()
    part = store.read("BTCUSDT", "1m", MONDAY + MINUTE, MONDAY + 3 * MINUTE)
    assert part.open_time.tolist() == [MONDAY + MINUTE, MONDAY + 2 * MINUTE]


def test_fixed_point_is_exact() -> None:
    assert from_fixed(to_fixed(D("67123.12345678"))) == D("67123.12345678")
    with pytest.raises(ValueError):
        to_fixed(D("0.123456789"))


def test_rest_never_returns_an_open_candle() -> None:
    rows = [[MONDAY + i * MINUTE, "1", "2", "0.5", "1.5", "3", 0] for i in range(3)]

    def respond(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params["startTime"])
        return httpx.Response(200, json=[row for row in rows if row[0] >= start])

    client = httpx.Client(transport=httpx.MockTransport(respond))
    now = MONDAY + 2 * MINUTE + 30_000  # the third candle is still open
    parts = rest_klines.fetch_range(client, "BTCUSDT", "1m", MONDAY, MONDAY + 9 * MINUTE, now)
    assert merge("BTCUSDT", "1m", parts).open_time.tolist() == [MONDAY, MONDAY + MINUTE]
