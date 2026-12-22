"""4h Donchian breakout, allowed only while the daily close is above its SMA."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from decimal import Decimal

from tradebot.core.clock import INTERVAL_MS
from tradebot.core.enums import SignalAction
from tradebot.core.ids import signal_id, stable_hash
from tradebot.core.money import floor_to
from tradebot.core.types import Signal
from tradebot.indicators import ta
from tradebot.strategies.base import BarContext


@dataclass(frozen=True, slots=True)
class DonchianParams:
    entry_timeframe: str
    trend_timeframe: str
    trend_sma: int
    entry_lookback: int
    exit_lookback: int
    atr_period: int
    stop_atr: Decimal
    take_profit_r: Decimal
    entry_buffer: Decimal


class DonchianBreakout:
    name = "donchian_breakout"
    version = "1"

    def __init__(self, params: DonchianParams, mode: str) -> None:
        self._p = params
        self._mode = mode
        self._params_hash = stable_hash(asdict(params))
        self._entry_need = max(params.entry_lookback, params.atr_period, params.exit_lookback) + 1

    def warmup(self) -> Mapping[str, int]:
        return {
            self._p.entry_timeframe: self._entry_need,
            self._p.trend_timeframe: self._p.trend_sma,
        }

    def on_bar(self, ctx: BarContext) -> Signal:
        bars = ctx.entry_bars
        if len(bars) < self._entry_need:
            return self._signal(ctx, SignalAction.HOLD, "WARMUP")
        if bars[-1].close_time != ctx.now_ms or ta.has_gap(bars, self._entry_need):
            return self._signal(ctx, SignalAction.HOLD, "DATA_GAP")
        return self._exit_signal(ctx) if ctx.in_position else self._entry_signal(ctx)

    def _exit_signal(self, ctx: BarContext) -> Signal:
        close = ctx.entry_bars[-1].close
        channel_low = ta.prior_low(ctx.entry_bars, self._p.exit_lookback)
        features = {"close": close, "channel_low": channel_low}
        if close < channel_low:
            return self._signal(ctx, SignalAction.SELL, "CHANNEL_EXIT", features=features)
        return self._signal(ctx, SignalAction.HOLD, "IN_POSITION", features=features)

    def _entry_signal(self, ctx: BarContext) -> Signal:
        close = ctx.entry_bars[-1].close
        channel_high = ta.prior_high(ctx.entry_bars, self._p.entry_lookback)
        features = {"close": close, "channel_high": channel_high}
        if close <= channel_high:
            return self._signal(ctx, SignalAction.HOLD, "NO_BREAKOUT", features=features)

        daily = ctx.trend_bars
        if len(daily) < self._p.trend_sma:
            return self._signal(ctx, SignalAction.HOLD, "WARMUP", features=features)
        interval = INTERVAL_MS[self._p.trend_timeframe]
        latest_close = ctx.now_ms // interval * interval
        if daily[-1].close_time > ctx.now_ms:
            raise ValueError("a trend bar is visible before its close")
        if daily[-1].close_time != latest_close or ta.has_gap(daily, self._p.trend_sma):
            return self._signal(ctx, SignalAction.HOLD, "DATA_GAP", features=features)

        trend = ta.sma_close(daily, self._p.trend_sma)
        features |= {"trend_close": daily[-1].close, "trend_sma": trend}
        if daily[-1].close <= trend:
            return self._signal(ctx, SignalAction.HOLD, "TREND_FILTER", features=features)

        average_range = ta.atr(ctx.entry_bars, self._p.atr_period)
        features["atr"] = average_range
        entry_ref = floor_to(close * (1 + self._p.entry_buffer), ctx.tick)
        stop = floor_to(entry_ref - self._p.stop_atr * average_range, ctx.tick)
        if stop <= 0 or stop >= entry_ref:
            return self._signal(ctx, SignalAction.HOLD, "INVALID_STOP", features=features)
        target = floor_to(entry_ref + self._p.take_profit_r * (entry_ref - stop), ctx.tick)
        return self._signal(
            ctx, SignalAction.BUY, "BREAKOUT", entry_ref, stop, target, features=features
        )

    def _signal(
        self,
        ctx: BarContext,
        action: SignalAction,
        reason: str,
        entry_ref: Decimal | None = None,
        stop: Decimal | None = None,
        take_profit: Decimal | None = None,
        features: Mapping[str, Decimal] | None = None,
    ) -> Signal:
        return Signal(
            signal_id=signal_id(
                self._mode,
                self.name,
                self.version,
                self._params_hash,
                ctx.symbol,
                self._p.entry_timeframe,
                ctx.now_ms,
                action,
            ),
            symbol=ctx.symbol,
            close_time=ctx.now_ms,
            action=action,
            reason_code=reason,
            entry_ref=entry_ref,
            stop=stop,
            take_profit=take_profit,
            features=features or {},
        )
