"""The decision cycle shared by every mode. It returns actions and never sends orders."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from tradebot.core.bar_window import BarWindow
from tradebot.core.enums import ActionKind, SignalAction
from tradebot.core.types import AccountView, Action, Bar, Signal, Verdict
from tradebot.risk.manager import RiskManager
from tradebot.risk.sizer import Sizer, SizeResult
from tradebot.strategies.base import BarContext, Strategy


class DecisionRecorder(Protocol):
    """Receives every decision, including HOLD. Implementations live in the I/O layer."""

    def decision(self, signal: Signal) -> None: ...
    def risk_check(
        self,
        signal: Signal,
        kind: ActionKind,
        now_ms: int,
        size: SizeResult | None,
        verdict: Verdict,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class Timeframes:
    entry: str
    trend: str


class TradingCore:
    def __init__(
        self,
        symbols: Sequence[str],
        timeframes: Timeframes,
        strategy: Strategy,
        sizer: Sizer,
        risk: RiskManager,
        recorder: DecisionRecorder | None = None,
    ) -> None:
        self._symbols = tuple(symbols)
        self._timeframes = timeframes
        self._strategy = strategy
        self._sizer = sizer
        self._risk = risk
        self._recorder = recorder
        warmup: Mapping[str, int] = strategy.warmup()
        self._windows = {
            (symbol, timeframe): BarWindow(size)
            for symbol in self._symbols
            for timeframe, size in warmup.items()
        }

    def ingest(self, bars: Sequence[Bar]) -> set[str]:
        """Store closed bars. Returns symbols with a new entry-timeframe bar."""
        fresh = set()
        for bar in bars:
            added = self._windows[bar.symbol, bar.timeframe].append(bar)
            if added and bar.timeframe == self._timeframes.entry:
                fresh.add(bar.symbol)
        return fresh

    def on_bar_group(self, bars: Sequence[Bar], view: AccountView) -> list[Action]:
        """Run one decision cycle for bars that closed at `view.now_ms`."""
        fresh = self.ingest(bars)
        actions: list[Action] = []
        for symbol in self._symbols:  # fixed order, so runs are reproducible
            if symbol not in fresh:
                continue
            action = self._decide(symbol, view)
            if action is None:
                continue
            actions.append(action)
            if action.kind is ActionKind.ENTRY:
                assert action.qty is not None and action.limit_price is not None
                view = view.with_reservation(symbol, action.qty * action.limit_price)
        return actions

    def _decide(self, symbol: str, view: AccountView) -> Action | None:
        position = view.positions.get(symbol)
        signal = self._strategy.on_bar(
            BarContext(
                symbol=symbol,
                now_ms=view.now_ms,
                entry_bars=self._windows[symbol, self._timeframes.entry].recent(),
                trend_bars=self._windows[symbol, self._timeframes.trend].recent(),
                in_position=position is not None,
                tick=view.filters[symbol].tick,
            )
        )
        if self._recorder:
            self._recorder.decision(signal)

        size: SizeResult | None = None
        if signal.action is SignalAction.SELL and position is not None:
            action = Action(
                kind=ActionKind.EXIT,
                symbol=symbol,
                signal_id=signal.signal_id,
                reason=signal.reason_code,
                qty=position.qty,
            )
        elif signal.action is SignalAction.BUY and position is None:
            size = self._sizer.size(signal, view)
            if size.reject_code is not None:
                self._record(signal, ActionKind.ENTRY, view, size, Verdict(False, size.reject_code))
                return None
            action = Action(
                kind=ActionKind.ENTRY,
                symbol=symbol,
                signal_id=signal.signal_id,
                reason=signal.reason_code,
                qty=size.qty,
                limit_price=signal.entry_ref,
                stop=signal.stop,
                take_profit=signal.take_profit,
                risk_amount=size.risk_amount,
            )
        else:
            return None

        verdict = self._risk.check(action, view)
        self._record(signal, action.kind, view, size, verdict)
        return action if verdict.approved else None

    def _record(
        self,
        signal: Signal,
        kind: ActionKind,
        view: AccountView,
        size: SizeResult | None,
        verdict: Verdict,
    ) -> None:
        if self._recorder:
            self._recorder.risk_check(signal, kind, view.now_ms, size, verdict)
