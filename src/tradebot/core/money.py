"""Exact rounding helpers. Quantities are never rounded up."""

from decimal import ROUND_FLOOR, Decimal


def floor_to(value: Decimal, increment: Decimal) -> Decimal:
    """Largest multiple of `increment` that is not above `value`."""
    if increment <= 0:
        raise ValueError("increment must be positive")
    return (value / increment).to_integral_value(rounding=ROUND_FLOOR) * increment


def is_multiple(value: Decimal, increment: Decimal) -> bool:
    return value % increment == 0
