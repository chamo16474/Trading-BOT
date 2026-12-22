"""Deterministic signal and client order IDs."""

import hashlib
import json
from collections.abc import Mapping

BOT_PREFIX = "b1-"
LEGS = frozenset({"ent", "tp", "sl", "ext", "emg", "lst"})
MAX_CLIENT_ID_LENGTH = 36


def stable_hash(values: Mapping[str, object], length: int = 12) -> str:
    text = json.dumps(values, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:length]


def signal_id(
    mode: str,
    strategy: str,
    version: str,
    params_hash: str,
    symbol: str,
    timeframe: str,
    close_time: int,
    action: str,
) -> str:
    text = "|".join(
        (mode, strategy, version, params_hash, symbol, timeframe, str(close_time), action)
    )
    # An identifier fixed by the specification, not a security feature.
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:12]


def client_order_id(strategy: str, signal: str, leg: str, attempt: int) -> str:
    if leg not in LEGS:
        raise ValueError(f"unknown leg: {leg}")
    if not 1 <= attempt <= 99:
        raise ValueError("attempt must be between 1 and 99")
    result = f"{BOT_PREFIX}{strategy[:3]}-{signal}-{leg}-{attempt:02d}"
    if len(result) > MAX_CLIENT_ID_LENGTH:
        raise ValueError(f"client order ID is too long: {result}")
    return result
