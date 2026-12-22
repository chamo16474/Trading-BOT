"""Backtest loop. It drives the same TradingCore and RiskManager as live trading."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import numpy.typing as npt

from tradebot.backtest.fills import FillCosts
from tradebot.brokers.backtest_broker import BacktestBroker
from tradebot.config.settings import Settings
from tradebot.core.clock import DAY_MS, MINUTE_MS
from tradebot.core.enums import ActionKind, Mode
from tradebot.core.ids import stable_hash
from tradebot.core.trading_core import DecisionRecorder, Timeframes, TradingCore
from tradebot.core.types import Action, Bar
from tradebot.data.candle_store import SCALE, Candles, CandleStore, from_fixed
from tradebot.data.replay_feed import group_by_close_time
from tradebot.portfolio.portfolio import ClosedTrade, Portfolio, Position
from tradebot.risk.manager import DRAWDOWN, RiskManager
from tradebot.risk.sizer import Sizer
from tradebot.strategies.donchian_breakout import DonchianBreakout

FloatArray = npt.NDArray[np.float64]
IntArray = npt.NDArray[np.int64]

# The float scan only nominates minutes; the RiskManager decides on exact Decimals.
_SCAN_TOLERANCE = 1e-9


@dataclass(frozen=True, slots=True)
class Dataset:
    bars: Sequence[Bar]  # entry and trend bars of every symbol
    minutes: Mapping[str, Candles]
    digest: str


@dataclass(frozen=True, slots=True)
class BacktestResult:
    start_ms: int
    end_ms: int
    initial_equity: Decimal
    final_equity: Decimal
    max_drawdown: float
    trades: tuple[ClosedTrade, ...]
    entries_unfilled: int
    halted_at_ms: int | None
    curve_times: IntArray
    curve: FloatArray


def load_dataset(
    store: CandleStore, settings: Settings, start_ms: int | None = None, end_ms: int | None = None
) -> Dataset:
    """Load bars, with warm-up before `start_ms`, and minutes for the period itself."""
    trend = settings.strategy.trend_timeframe
    warm = None
    if start_ms is not None:
        warm = start_ms - (settings.strategy.trend_sma + 5) * DAY_MS
    bars: list[Bar] = []
    minutes: dict[str, Candles] = {}
    digests = []
    for symbol in settings.symbols:
        for timeframe in (trend, settings.strategy.entry_timeframe):
            candles = store.read(symbol, timeframe, warm, end_ms)
            digests.append(candles.digest())
            bars += candles.bars()
        minutes[symbol] = store.read(symbol, "1m", start_ms, end_ms)
        digests.append(minutes[symbol].digest())
    return Dataset(bars, minutes, stable_hash({"parts": digests}, 16))


def run_backtest(
    settings: Settings,
    data: Dataset,
    start_ms: int,
    end_ms: int,
    cost_multiplier: Decimal = Decimal(1),
    recorder: DecisionRecorder | None = None,
    keep_curve: bool = False,
) -> BacktestResult:
    """Trade from `start_ms` to `end_ms`. Earlier bars only warm up the indicators."""
    engine = _Engine(settings, data, cost_multiplier, recorder, keep_curve)
    return engine.run(start_ms, end_ms)


class _Engine:
    def __init__(
        self,
        settings: Settings,
        data: Dataset,
        cost_multiplier: Decimal,
        recorder: DecisionRecorder | None,
        keep_curve: bool,
    ) -> None:
        if settings.mode is not Mode.BACKTEST or settings.backtest is None:
            raise ValueError("the backtester needs BACKTEST settings")
        costs, limits = settings.costs.params(), settings.risk.limits()
        self._data = data
        self._symbols = tuple(settings.symbols)
        self._entry_timeframe = settings.strategy.entry_timeframe
        self._initial = settings.backtest.initial_equity
        self._portfolio = Portfolio(
            self._initial, {s: f.filters() for s, f in settings.backtest.filters.items()}
        )
        self._risk = RiskManager(Mode.BACKTEST, limits, costs)
        self._core = TradingCore(
            self._symbols,
            Timeframes(self._entry_timeframe, settings.strategy.trend_timeframe),
            DonchianBreakout(settings.strategy.params(), settings.mode),
            Sizer(limits, costs),
            self._risk,
            recorder,
        )
        self._broker = BacktestBroker(
            FillCosts(
                fee=costs.taker_fee * cost_multiplier,
                slip=costs.round_trip_slippage / 2 * cost_multiplier,
                fees_in_bnb=costs.fees_in_bnb,
            )
        )
        self._keep_curve = keep_curve
        self._marks: dict[str, Decimal] = {}
        self._last_bar: dict[str, Bar] = {}
        self._trades: list[ClosedTrade] = []
        self._unfilled = 0
        self._halted_at: int | None = None
        self._peak = float(self._initial)
        self._max_drawdown = 0.0
        self._times: list[IntArray] = []
        self._equity: list[FloatArray] = []

    def run(self, start_ms: int, end_ms: int) -> BacktestResult:
        previous = start_ms
        self._risk.on_minute(self._initial, start_ms)
        for close_time, bars in group_by_close_time(self._data.bars):
            if close_time > end_ms:
                break
            entry_bars = {b.symbol: b for b in bars if b.timeframe == self._entry_timeframe}
            if close_time < start_ms:
                self._core.ingest(bars)
                continue
            if close_time > start_ms and entry_bars:
                self._advance(entry_bars, previous, close_time)
                previous = close_time
            for symbol, bar in entry_bars.items():
                self._marks[symbol] = bar.close
                self._last_bar[symbol] = bar
            if close_time == end_ms:
                break
            view = self._portfolio.view(close_time, Mode.BACKTEST, self._marks)
            for action in self._core.on_bar_group(bars, view):
                self._broker.submit(action)
        self._close_all()
        return BacktestResult(
            start_ms=start_ms,
            end_ms=end_ms,
            initial_equity=self._initial,
            final_equity=self._portfolio.cash,
            max_drawdown=self._max_drawdown,
            trades=tuple(self._trades),
            entries_unfilled=self._unfilled,
            halted_at_ms=self._halted_at,
            curve_times=_join(self._times, np.int64),
            curve=_join(self._equity, np.float64),
        )

    def _advance(self, bars: Mapping[str, Bar], window_start: int, close_time: int) -> None:
        """Fill queued orders at the open, match protection, then check limits per minute."""
        for symbol in self._symbols:
            bar = bars.get(symbol)
            if bar is None:
                # No candle: the limit entry times out, an exit waits for the next open.
                if self._broker.take_queued(symbol, ActionKind.ENTRY):
                    self._unfilled += 1
                continue
            if self._broker.take_queued(symbol, ActionKind.EXIT):
                position = self._portfolio.positions[symbol]
                fill = self._broker.fill_market_exit(position, bar)
                self._record(self._portfolio.close(fill, "SIGNAL"))
            entry = self._broker.take_queued(symbol, ActionKind.ENTRY)
            if entry:
                self._enter(entry, bar)

        cash_at_open = self._portfolio.cash
        held = dict(self._portfolio.positions)
        closes: dict[str, tuple[int, Decimal]] = {}  # symbol -> (time, proceeds)
        for symbol, position in held.items():
            bar = bars.get(symbol)
            if bar is None:
                continue
            minutes = self._minutes(symbol, bar.open_time, close_time)
            match = self._broker.match(position, bar, minutes)
            if match:
                fill, hit = match
                before = self._portfolio.cash
                self._record(self._portfolio.close(fill, hit.reason))
                closes[symbol] = (hit.time_ms, self._portfolio.cash - before)
        self._mark_minutes(cash_at_open, held, closes, bars, window_start, close_time)
        if self._halted_at is None and DRAWDOWN in self._risk.locks:
            self._halted_at = close_time

    def _enter(self, action: Action, bar: Bar) -> None:
        fill = self._broker.fill_entry(action, bar)
        if fill is None:
            self._unfilled += 1
            return
        self._portfolio.open(action, fill, self._portfolio.equity(self._marks))

    def _record(self, trade: ClosedTrade) -> None:
        self._trades.append(trade)
        self._risk.on_trade_closed(trade.net_pnl, trade.closed_ms)

    def _mark_minutes(
        self,
        cash: Decimal,
        held: Mapping[str, Position],
        closes: Mapping[str, tuple[int, Decimal]],
        bars: Mapping[str, Bar],
        window_start: int,
        close_time: int,
    ) -> None:
        """Mark the portfolio on every closed minute and pass limit breaches on.

        A plain loop over all minutes would call the RiskManager 240 times per bar. Only
        minutes that could change its state matter: new highs before a breach, possible
        breaches, and the last minute. `tests/unit/test_engine.py` compares this with the
        plain loop.
        """
        if not held:
            self._risk.on_minute(cash, close_time)
            self._track(np.array([close_time]), np.array([float(cash)]))
            return

        times = np.arange(window_start + MINUTE_MS, close_time + 1, MINUTE_MS, dtype=np.int64)
        prices: dict[str, IntArray] = {}
        equity = np.full(len(times), float(cash))
        for symbol, position in held.items():
            prices[symbol] = self._price_path(symbol, times)
            if symbol in bars:  # the bar close is authoritative at the end of the window
                prices[symbol][-1] = int(bars[symbol].close * SCALE)
            value = prices[symbol] * (float(position.qty) / SCALE)
            if symbol in closes:
                closed_at, proceeds = closes[symbol]
                value = np.where(times < closed_at, value, float(proceeds))
            equity += value

        def exact(index: int) -> Decimal:
            total = cash
            for symbol, position in held.items():
                if symbol in closes and times[index] >= closes[symbol][0]:
                    total += closes[symbol][1]
                else:
                    total += position.qty * from_fixed(int(prices[symbol][index]))
            return total

        def notify(index: int) -> None:
            self._risk.on_minute(exact(index), int(times[index]))

        last = len(times) - 1
        start = 0
        while start < last:
            breach = self._first_candidate(equity[start:last])
            stop = last if breach is None else start + breach
            high = start + int(equity[start:stop].argmax()) if stop > start else stop
            if high < stop and equity[high] > float(self._risk.high_water):
                notify(high)
            if breach is None:
                break
            notify(stop)
            start = stop + 1
        notify(last)
        self._track(times, equity)

    def _first_candidate(self, equity: FloatArray) -> int | None:
        """First minute at which a limit that is not locked yet might trip."""
        floors = self._risk.loss_floors()
        mask = np.zeros(len(equity), dtype=bool)
        for name, floor in floors.items():
            level: float | FloatArray = float(floor)
            if name == DRAWDOWN:
                high_water = float(self._risk.high_water)
                peaks = np.maximum(np.maximum.accumulate(equity), high_water)
                level = peaks * (float(floor) / high_water)
            mask |= equity <= level * (1 + _SCAN_TOLERANCE)
        return int(mask.argmax()) if mask.any() else None

    def _price_path(self, symbol: str, times: IntArray) -> IntArray:
        """Last known close at each minute. Missing minutes keep the previous mark."""
        candles = self._data.minutes[symbol]
        index = np.searchsorted(candles.open_time, times - MINUTE_MS, side="right") - 1
        mark = int(self._marks[symbol] * SCALE)
        if len(candles) == 0:
            return np.full(len(times), mark, dtype=np.int64)
        known = (index >= 0) & (candles.open_time[index] >= times[0] - MINUTE_MS)
        return np.where(known, candles.close[index], mark)

    def _minutes(self, symbol: str, start_ms: int, end_ms: int) -> Candles:
        return self._data.minutes[symbol].between(start_ms, end_ms)

    def _track(self, times: IntArray, equity: FloatArray) -> None:
        peaks = np.maximum(np.maximum.accumulate(equity), self._peak)
        self._max_drawdown = max(self._max_drawdown, float((1 - equity / peaks).max()))
        self._peak = float(peaks[-1])
        if self._keep_curve:
            self._times.append(times)
            self._equity.append(equity)

    def _close_all(self) -> None:
        for symbol in list(self._portfolio.positions):
            fill = self._broker.close_at_end(
                self._portfolio.positions[symbol], self._last_bar[symbol]
            )
            self._record(self._portfolio.close(fill, "END_OF_TEST"))
            self._track(
                np.array([fill.time_ms]), np.array([float(self._portfolio.equity(self._marks))])
            )


def _join(parts: list, dtype: type) -> np.ndarray:  # type: ignore[type-arg]
    return np.concatenate(parts) if parts else np.empty(0, dtype=dtype)
