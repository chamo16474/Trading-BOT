"""Historical bars grouped by close time, so all symbols share one timeline."""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence

from tradebot.core.types import Bar


def group_by_close_time(bars: Iterable[Bar]) -> Iterator[tuple[int, Sequence[Bar]]]:
    groups: dict[int, list[Bar]] = defaultdict(list)
    for bar in bars:
        groups[bar.close_time].append(bar)
    for close_time in sorted(groups):
        yield close_time, groups[close_time]
