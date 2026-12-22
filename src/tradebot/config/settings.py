"""Typed configuration. Unknown keys and out-of-range values stop startup."""

from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradebot.core.clock import INTERVAL_MS
from tradebot.core.enums import Mode
from tradebot.core.ids import stable_hash
from tradebot.core.types import SymbolFilters
from tradebot.risk.limits import CostParams, RiskLimits
from tradebot.strategies.donchian_breakout import DonchianParams

Fraction = Annotated[Decimal, Field(gt=0, lt=1)]
Positive = Annotated[Decimal, Field(gt=0)]
Count = Annotated[int, Field(ge=1)]


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StrategySettings(Section):
    name: str
    entry_timeframe: str
    trend_timeframe: str
    trend_sma: Count
    entry_lookback: Count
    exit_lookback: Count
    atr_period: Count
    stop_atr: Positive
    take_profit_r: Positive
    entry_buffer: Annotated[Decimal, Field(ge=0, lt=Decimal("0.05"))]

    @model_validator(mode="after")
    def _known(self) -> Self:
        if self.name != "donchian_breakout":
            raise ValueError(f"unknown strategy: {self.name}")
        for timeframe in (self.entry_timeframe, self.trend_timeframe):
            if timeframe not in INTERVAL_MS:
                raise ValueError(f"unknown timeframe: {timeframe}")
        return self

    def params(self) -> DonchianParams:
        return DonchianParams(**self.model_dump(exclude={"name"}))


class CostSettings(Section):
    taker_fee: Annotated[Decimal, Field(ge=0, lt=Decimal("0.05"))]
    round_trip_slippage: Annotated[Decimal, Field(ge=0, lt=Decimal("0.05"))]
    max_cost_in_r: Fraction
    fees_in_bnb: bool

    def params(self) -> CostParams:
        return CostParams(**self.model_dump())


class RiskSettings(Section):
    risk_pct: Annotated[Decimal, Field(gt=0, le=Decimal("0.02"))]  # hard maximum 2%
    max_position_pct: Annotated[Decimal, Field(gt=0, le=1)]
    max_exposure_pct: Annotated[Decimal, Field(gt=0, le=1)]
    cash_use_pct: Annotated[Decimal, Field(gt=0, le=1)]
    protection_notional_margin: Annotated[Decimal, Field(ge=1)]
    max_open_positions: Count
    daily_loss_pct: Fraction
    weekly_loss_pct: Fraction
    max_drawdown_pct: Fraction
    drawdown_breaker: bool
    max_losing_streak: Count | None
    max_orders_per_minute: Count
    max_orders_per_day: Count
    max_rejects: Count
    reject_window_s: Count
    cooldown_s: Annotated[int, Field(ge=0)]
    max_data_age_s: Count
    max_clock_offset_ms: Count
    max_spread_pct: Fraction
    max_price_deviation_pct: Fraction
    min_depth_ratio: Annotated[Decimal, Field(ge=0)]

    def limits(self) -> RiskLimits:
        return RiskLimits(**self.model_dump())


class FilterSettings(Section):
    tick: Positive
    step: Positive
    min_qty: Positive
    min_notional: Positive

    def filters(self) -> SymbolFilters:
        return SymbolFilters(**self.model_dump())


class BacktestSettings(Section):
    initial_equity: Positive
    filters: dict[str, FilterSettings]


class GridSettings(Section):
    entry_lookback: Annotated[list[Count], Field(min_length=1)]
    exit_lookback: Annotated[list[Count], Field(min_length=1)]
    stop_atr: Annotated[list[Positive], Field(min_length=1)]


class GateSettings(Section):
    min_trades: Count
    min_profit_factor: Positive
    stress_cost_multiplier: Annotated[Decimal, Field(ge=1)]
    min_efficiency: Positive
    max_drawdown: Fraction
    neighbour_min_profit_factor: Positive
    neighbour_min_ratio: Positive


class MonteCarloSettings(Section):
    runs: Count
    trades_per_run: Count
    seed: int
    streak_probability: Fraction


class WalkForwardSettings(Section):
    holdout_pct: Fraction
    in_sample_months: Count
    out_of_sample_months: Count
    min_folds: Count
    max_combinations: Count
    max_workers: Count
    min_in_sample_trades: Count
    score_drawdown_floor: Fraction
    grid: GridSettings
    gates: GateSettings
    monte_carlo: MonteCarloSettings

    @model_validator(mode="after")
    def _grid_size(self) -> Self:
        grid = self.grid
        size = len(grid.entry_lookback) * len(grid.exit_lookback) * len(grid.stop_atr)
        if size > self.max_combinations:
            raise ValueError(f"{size} parameter combinations exceed {self.max_combinations}")
        return self


class Settings(Section):
    mode: Mode
    symbols: Annotated[list[str], Field(min_length=1)]
    strategy: StrategySettings
    costs: CostSettings
    risk: RiskSettings
    backtest: BacktestSettings | None = None
    walk_forward: WalkForwardSettings | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.mode is Mode.BACKTEST:
            if self.backtest is None or self.walk_forward is None:
                raise ValueError("backtest mode needs backtest and walk_forward sections")
            missing = set(self.symbols) - set(self.backtest.filters)
            if missing:
                raise ValueError(f"no exchange filters for {sorted(missing)}")
            return self
        if self.risk.max_losing_streak is None:
            raise ValueError("max_losing_streak must be set from the Phase 4 simulation")
        if not self.risk.drawdown_breaker:
            raise ValueError("the drawdown breaker can only be switched off in backtests")
        return self

    def hash(self) -> str:
        return stable_hash(self.model_dump(mode="json"), 16)


def load_settings(config_dir: Path, mode: Mode) -> Settings:
    merged = _merge(
        _read(config_dir / "base.yaml"), _read(config_dir / f"{mode.value.lower()}.yaml")
    )
    settings = Settings.model_validate(merged)
    if settings.mode is not mode:
        raise ValueError(f"config file declares {settings.mode}, expected {mode}")
    return settings


def _read(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping")
    return data


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        current = result.get(key)
        both = isinstance(current, dict) and isinstance(value, dict)
        result[key] = _merge(current, value) if both else value  # type: ignore[arg-type]
    return result
