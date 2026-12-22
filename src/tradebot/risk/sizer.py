"""Turns a BUY signal into a quantity or a rejection. Never rounds up."""

from dataclasses import dataclass
from decimal import Decimal

from tradebot.core.money import floor_to
from tradebot.core.types import ZERO, AccountView, Signal
from tradebot.risk.limits import CostParams, RiskLimits


@dataclass(frozen=True, slots=True)
class SizeResult:
    qty: Decimal
    binding_limit: str
    risk_amount: Decimal  # quote lost, with costs, if the stop is hit
    effective_risk_pct: Decimal
    reject_code: str | None = None


class Sizer:
    def __init__(self, limits: RiskLimits, costs: CostParams) -> None:
        self._limits = limits
        self._costs = costs

    def size(self, signal: Signal, view: AccountView) -> SizeResult:
        entry, stop = signal.entry_ref, signal.stop
        if entry is None or stop is None or not ZERO < stop < entry:
            return _reject("INVALID_STOP")
        if view.equity <= 0:
            return _reject("NO_EQUITY")

        stop_dist = entry - stop
        cost_pct = self._costs.cost_pct
        if cost_pct * entry / stop_dist > self._costs.max_cost_in_r:
            return _reject("COST_TOO_HIGH")

        stop_dist_eff = stop_dist + entry * cost_pct
        limits = self._limits
        exposure_left = view.equity * limits.max_exposure_pct - view.open_notional
        candidates = {
            "RISK": view.equity * limits.risk_pct / stop_dist_eff,
            "POSITION_CAP": view.equity * limits.max_position_pct / entry,
            "CASH": view.free_quote * limits.cash_use_pct / entry,
            "EXPOSURE_CAP": exposure_left / entry,
        }
        binding = min(candidates, key=lambda name: candidates[name])
        filters = view.filters[signal.symbol]
        qty = max(ZERO, floor_to(candidates[binding], filters.step))

        if qty <= 0 or qty < filters.min_qty or qty * entry < filters.min_notional:
            return _reject("SIZE_BELOW_MIN", binding)
        net_qty = floor_to(qty * (1 - self._costs.base_fee), filters.step)
        needed = filters.min_notional * limits.protection_notional_margin
        if net_qty < filters.min_qty or net_qty * stop < needed:
            return _reject("PROTECTION_BELOW_MIN", binding)

        risk_amount = qty * stop_dist_eff
        return SizeResult(qty, binding, risk_amount, risk_amount / view.equity)


def _reject(code: str, binding: str = "") -> SizeResult:
    return SizeResult(ZERO, binding, ZERO, ZERO, code)
