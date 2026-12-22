"""Enumerations shared by every layer."""

from enum import StrEnum


class Mode(StrEnum):
    BACKTEST = "BACKTEST"
    PAPER = "PAPER"
    DEMO = "DEMO"
    TESTNET = "TESTNET"
    LIVE = "LIVE"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class SignalAction(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class ActionKind(StrEnum):
    ENTRY = "ENTRY"
    EXIT = "EXIT"
    PROTECT = "PROTECT"
    CANCEL = "CANCEL"
    EMERGENCY_EXIT = "EMERGENCY_EXIT"


class TradingState(StrEnum):
    ACTIVE = "ACTIVE"
    REDUCE_ONLY = "REDUCE_ONLY"
    HALTED = "HALTED"


class RiskActionKind(StrEnum):
    PERSIST_STATE = "PERSIST_STATE"
    CANCEL_ENTRIES = "CANCEL_ENTRIES"
    FLATTEN = "FLATTEN"
    ALERT = "ALERT"
