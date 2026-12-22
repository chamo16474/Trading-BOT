# Technical debt

Audited 2026-12-22 with the code graph (857 nodes, no import cycles), lint, strict types and a dependency
scan (no known vulnerabilities). Priority = (impact + risk) x (6 - effort), each scored 1 to 5.

| # | Item | Type | Impact | Risk | Effort | Priority | When |
|---|---|---|---|---|---|---|---|
| 1 | CI has never run: there is no remote repository or commit yet | Infrastructure | 3 | 4 | 1 | 35 | Now |
| 2 | `state/research.db` has no backup, and it holds the proof that the holdout was used | Infrastructure | 2 | 4 | 1 | 30 | Now |
| 3 | Download retries have no delay between attempts | Code | 2 | 2 | 1 | 20 | Phase 5 |
| 4 | `RiskManager` is the main hub (374 lines, 56 graph links): limits and gate checks share one class | Code | 2 | 3 | 2 | 20 | Before Phase 5 |
| 5 | Public Binance URLs are in `data/`; rule 4 wants them in `exchange/environments.py` | Architecture | 2 | 2 | 1 | 20 | Phase 5 |
| 6 | Backtests use today's exchange filters for all years | Test accuracy | 1 | 2 | 3 | 9 | Accept |
| 7 | Slippage is an assumption until paper trading records real quotes | Test accuracy | 3 | 4 | 4 | 14 | Phase 6 |
| 8 | Runbooks for kill, restore and deploy do not exist | Documentation | 2 | 5 | 3 | 21 | Phase 5 |

## Plan

1. **Now:** commit, push to a private repository, confirm CI is green, copy `state/research.db` off this machine.
2. **Start of Phase 5:** items 3, 4 and 5, before `execution/` begins to depend on them.
3. **During Phases 5 and 6:** runbooks with the kill script, slippage calibration with the paper data.

Not debt: `RiskManager.snapshot`, `restore`, `acknowledge`, `reset`, `on_exchange_reject` and
`RiskStateRepository` have no production caller yet. The specification requires them, they are tested, and
Phase 5 uses them.
