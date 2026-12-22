"""Which checks apply to which order type (Instruction.md section 6.1).

One gate list for every order would reject valid stops and block exits, so the
table is explicit: ENFORCE rejects, LOG only warns, SKIP does not run.
"""

from enum import StrEnum

from tradebot.core.enums import ActionKind, TradingState


class Check(StrEnum):
    MODE = "MODE_MISMATCH"
    STATE = "TRADING_STATE"
    DATA = "STALE_DATA"
    LOSS_LIMITS = "LOSS_LIMIT"
    RATE = "COOLDOWN_OR_RATE"
    EXPOSURE = "EXPOSURE"
    PRICE = "PRICE_QUALITY"
    FILTERS = "EXCHANGE_FILTER"
    BALANCE = "BALANCE"
    PROTECTION = "PROTECTION_MISSING"


class Policy(StrEnum):
    ENFORCE = "ENFORCE"
    LOG = "LOG"
    SKIP = "SKIP"


_E, _L, _S = Policy.ENFORCE, Policy.LOG, Policy.SKIP

_COLUMNS = (
    ActionKind.ENTRY,
    ActionKind.EXIT,
    ActionKind.PROTECT,
    ActionKind.CANCEL,
    ActionKind.EMERGENCY_EXIT,
)
_ROWS = {
    Check.MODE: (_E, _E, _E, _E, _E),
    Check.STATE: (_E, _E, _E, _E, _E),
    Check.DATA: (_E, _L, _L, _S, _L),
    Check.LOSS_LIMITS: (_E, _S, _S, _S, _S),
    Check.RATE: (_E, _S, _S, _S, _S),
    Check.EXPOSURE: (_E, _S, _S, _S, _S),
    Check.PRICE: (_E, _L, _S, _S, _L),
    Check.FILTERS: (_E, _E, _E, _S, _E),
    Check.BALANCE: (_E, _E, _E, _S, _E),
    Check.PROTECTION: (_E, _S, _E, _S, _S),
}
GATES: dict[ActionKind, dict[Check, Policy]] = {
    kind: {check: row[column] for check, row in _ROWS.items()}
    for column, kind in enumerate(_COLUMNS)
}

ALLOWED: dict[TradingState, frozenset[ActionKind]] = {
    TradingState.ACTIVE: frozenset(ActionKind),
    TradingState.REDUCE_ONLY: frozenset(ActionKind) - {ActionKind.ENTRY},
    TradingState.HALTED: frozenset(
        {ActionKind.PROTECT, ActionKind.CANCEL, ActionKind.EMERGENCY_EXIT}
    ),
}
