# Build plan

Sources: `Instruction.md` (rules) and `architecture (2).md` (structure). Instruction.md wins on conflict.

**This build covers Phases 0 to 4 and then stops.** Instruction.md section 1.2 requires the owner's written
approval after the walk-forward result, and architecture section 18 forbids building `execution/`, `exchange/`
or `ops/telegram.py` before Phase 4 passes.

| Phase | Deliverable | Exit check |
|---|---|---|
| 0 Foundations | Typed config, redacted JSON logs, SQLite schema, Decimal helpers, IDs, CI | Lint, types and tests pass; no secrets |
| 1 Data | Bulk loader with checksum and unit detection, REST gap fill, quality report, indicators | Full BTC and ETH history loaded, gaps listed |
| 2 Strategy, backtester | Donchian strategy, shared `TradingCore`, fill simulator, report | Lookahead, hand-calculated, golden tests |
| 3 Risk | Sizer, gate table, limits, trading states, kill levels (decisions only) | Unit and property tests; risk on in every backtest |
| 4 Walk-forward | Folds, neighbours, cost stress, Monte Carlo, guarded holdout, report | **Owner's GO / NO-GO** |
| 5 to 8 | Not built | Blocked on Phase 4 |

## Choices the specification leaves open

These were fixed **before** any walk-forward result was seen. All live in `config/`.

| Topic | Choice |
|---|---|
| Starting equity | 10,000 USDT; each fold restarts from it and fold returns are compounded |
| ATR | Simple mean of true range. It depends on a finite window, so live and backtest agree exactly |
| Slippage per side | Half of `round_trip_slippage` |
| Parameter grid | entry 15/20/30, exit 7/10/15, stop 1.5/2.0/2.5 ATR: 27 combinations around the defaults |
| In-sample selection score | Annual return / max(drawdown, 2%), with at least 15 in-sample trades |
| Walk-forward efficiency | Mean annual out-of-sample return / mean annual in-sample return of the chosen parameters |
| "Similar neighbours" | Trades pooled from all one-step neighbours: profit factor >= 1.0 and >= 75% of the chosen one |
| 2x cost stress | Fills pay double; sizing and entry decisions are unchanged |
| Holdout | Run only if every other criterion passes, so a NO-GO does not spend it |
| Gap in a lookback window | HOLD with `DATA_GAP` until the gap leaves the window |
| Dust | Under one step, kept in the portfolio and rolled into the next position |
