# ADR-0002: Store candles as fixed-point integers and scan minutes in bulk

**Status:** Proposed; implemented and awaiting the owner's review
**Date:** 2026-12-22
**Deciders:** Owner

## Context
Loss limits must be checked on closed 1m candles in backtests too. That is about 5 million minutes per symbol,
and the walk-forward test runs about 300 backtests. Prices must stay exact.

## Decision
Store prices as 64-bit integers scaled by 10^8. Use NumPy to find the few minutes that could trip a limit, then
let the shared `RiskManager` decide those minutes on exact `Decimal` values.

## Options considered

| | Decimal on every minute | Floats throughout | Integers with a bulk scan |
|---|---|---|---|
| Exact decisions | Yes | No | Yes |
| Speed | Too slow for 300 runs | Fast | Fast: the full test takes about 40 s |
| Complexity | Low | Low | Medium |

## Trade-offs
The scan is the most intricate code in the engine. A test compares it with the plain every-minute loop on eight
synthetic runs and requires identical trades, equity and risk state.

## Consequences
- The whole walk-forward test can be repeated in under a minute.
- Anyone changing loss limits must also check `_first_candidate` in `backtest/engine.py`.
