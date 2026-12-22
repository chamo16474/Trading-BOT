# ADR-0003: Small departures from the architecture document

**Status:** Proposed; implemented and awaiting the owner's review
**Date:** 2026-12-22
**Deciders:** Owner

## Context
A few details in the document conflict with its own dependency rules, or with information that is only
available elsewhere.

## Decision

| Document | Built | Reason |
|---|---|---|
| `data/bar_window.py` | `core/bar_window.py` | `TradingCore` uses it, and the decision layer may not import `data/` |
| `app/backtest_runner.py` | `backtest/engine.py` and `app/research_runner.py` | The walk-forward code needs the engine and should not import `app/` |
| `RiskManager.on_minute(view, now)` | `on_minute(equity, now)` | Equity is the only field it uses |
| `RiskManager.on_fill` | `on_trade_closed(net_pnl, now)` | A losing streak needs the result of a trade, not one fill |
| Binance URLs only in `exchange/` | Public data URLs in `data/` | `exchange/` may not exist before Phase 4 passes; move them in Phase 5 |
| `persistence/models.py` | Not built | See ADR-0001 |

## Options considered
Following the document literally would break its import rules or need unused parameters. Changing the rules
instead would weaken the guarantee that backtest and live make the same decisions.

## Consequences
- The import rules hold and `tests/unit/test_architecture.py` enforces them.
- The architecture document should be updated if the owner accepts these changes.
