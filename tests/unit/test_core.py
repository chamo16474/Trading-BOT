from decimal import Decimal

import pytest
from helpers import MONDAY, D

from tradebot.core.bar_window import BarWindow
from tradebot.core.clock import DAY_MS, add_months, iso_week, to_datetime, utc_day
from tradebot.core.ids import client_order_id, signal_id
from tradebot.core.money import floor_to, is_multiple
from tradebot.core.types import Bar


@pytest.mark.parametrize(
    ("value", "increment", "expected"),
    [("1.239", "0.01", "1.23"), ("1.23", "0.01", "1.23"), ("0.009", "0.01", "0"),
     ("-0.001", "0.01", "-0.01")],
)  # fmt: skip
def test_floor_to(value: str, increment: str, expected: str) -> None:
    assert floor_to(D(value), D(increment)) == D(expected)


def test_is_multiple_is_exact() -> None:
    assert is_multiple(D("0.3"), D("0.1"))  # false with binary floats
    assert not is_multiple(D("0.35"), D("0.1"))


def test_weeks_start_on_monday() -> None:
    assert to_datetime(MONDAY).weekday() == 0
    assert iso_week(MONDAY - 1) == iso_week(MONDAY) - 1
    assert iso_week(MONDAY + 7 * DAY_MS - 1) == iso_week(MONDAY)
    assert utc_day(MONDAY - 1) == utc_day(MONDAY) - 1


def test_add_months_crosses_years() -> None:
    assert f"{to_datetime(add_months(MONDAY, -13)):%Y-%m-%d}" == "2018-12-06"
    assert f"{to_datetime(add_months(MONDAY, 12)):%Y-%m-%d}" == "2021-01-06"


def test_client_order_ids_are_unique_per_attempt_and_short() -> None:
    signal = signal_id("LIVE", "donchian_breakout", "1", "abc", "BTCUSDT", "4h", 1, "BUY")
    assert len(signal) == 12
    ids = {client_order_id("donchian_breakout", signal, "sl", n) for n in (1, 2, 3)}
    assert len(ids) == 3
    assert all(i.startswith("b1-don-") and len(i) <= 36 for i in ids)
    assert client_order_id("donchian", "7f3a9c2d10ab", "sl", 2) == "b1-don-7f3a9c2d10ab-sl-02"
    with pytest.raises(ValueError):
        client_order_id("donchian", signal, "bad", 1)


def test_window_ignores_repeated_and_late_bars() -> None:
    def bar(time: int) -> Bar:
        one = Decimal(1)
        return Bar("X", "4h", time, time + 1, one, one, one, one, one)

    window = BarWindow(3)
    assert [window.append(bar(t)) for t in (1, 2, 2, 1, 3, 4)] == [
        True, True, False, False, True, True,
    ]  # fmt: skip
    assert [b.open_time for b in window.recent()] == [2, 3, 4]
    for t in range(5, 500):
        window.append(bar(t))
    assert [b.open_time for b in window.recent()] == [497, 498, 499]
