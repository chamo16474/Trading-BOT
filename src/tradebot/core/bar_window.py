"""Recent closed bars per symbol and timeframe."""

from tradebot.core.types import Bar


class BarWindow:
    """Keeps at least the last `size` bars and rejects anything out of order."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._bars: list[Bar] = []

    def append(self, bar: Bar) -> bool:
        """Add a bar. Late or repeated bars are ignored and return False."""
        if self._bars and bar.open_time <= self._bars[-1].open_time:
            return False
        self._bars.append(bar)
        if len(self._bars) >= 2 * self._size + 64:
            del self._bars[: -self._size]
        return True

    def recent(self) -> list[Bar]:
        return self._bars[-self._size :]
