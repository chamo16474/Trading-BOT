"""Strategy interface: a pure function of closed candles."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from tradebot.core.types import Bar, Signal


@dataclass(frozen=True, slots=True)
class BarContext:
    symbol: str
    now_ms: int
    entry_bars: Sequence[Bar]
    trend_bars: Sequence[Bar]
    in_position: bool
    tick: Decimal


class Strategy(Protocol):
    name: str
    version: str

    def warmup(self) -> Mapping[str, int]: ...
    def on_bar(self, ctx: BarContext) -> Signal: ...
