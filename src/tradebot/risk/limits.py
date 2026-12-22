"""Plain parameter objects for the sizer and the risk manager."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class CostParams:
    taker_fee: Decimal
    round_trip_slippage: Decimal
    max_cost_in_r: Decimal
    fees_in_bnb: bool

    @property
    def cost_pct(self) -> Decimal:
        return 2 * self.taker_fee + self.round_trip_slippage

    @property
    def base_fee(self) -> Decimal:
        """Share of bought coins taken as the fee."""
        return Decimal(0) if self.fees_in_bnb else self.taker_fee


@dataclass(frozen=True, slots=True)
class RiskLimits:
    risk_pct: Decimal
    max_position_pct: Decimal
    max_exposure_pct: Decimal
    cash_use_pct: Decimal
    protection_notional_margin: Decimal
    max_open_positions: int
    daily_loss_pct: Decimal
    weekly_loss_pct: Decimal
    max_drawdown_pct: Decimal
    drawdown_breaker: bool
    max_losing_streak: int | None
    max_orders_per_minute: int
    max_orders_per_day: int
    max_rejects: int
    reject_window_s: int
    cooldown_s: int
    max_data_age_s: int
    max_clock_offset_ms: int
    max_spread_pct: Decimal
    max_price_deviation_pct: Decimal
    min_depth_ratio: Decimal
