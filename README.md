# tradebot

A long-only Binance Spot trend-following bot for BTCUSDT and ETHUSDT. **Phases 0 to 4 are built: research
only.** It cannot place orders, needs no API key, and has no paper, demo, testnet or live mode yet.

Rules are in `Instruction.md`, structure in `architecture (2).md`, and the current status in
[docs/PHASE4_RESULT.md](docs/PHASE4_RESULT.md).

## Set up

Needs Python 3.13 and [uv](https://docs.astral.sh/uv/).

```
uv sync
```

## Use

| Command | What it does |
|---|---|
| `uv run tradebot data update` | Downloads all history (about 450 MB of zips), checks every checksum, lists gaps. Later runs fetch only new days |
| `uv run tradebot data verify` | Checks stored candles against the manifest |
| `uv run tradebot backtest` | One run with the parameters in `config/`. Accepts `--start` and `--end`. Refuses holdout dates |
| `uv run tradebot walkforward` | Folds, criteria and report. Exit code 0 = criteria met, 2 = NO-GO, 1 = error |

The holdout for `donchian_breakout` version 1 has been used. If every other criterion passes again,
`walkforward` stops with an error instead of testing it a second time.

Reports go to `reports/`. Every run, trade, decision and trial goes to `state/research.db`. Both folders and
`data/` are ignored by git, so back up `state/research.db`: it also records that the holdout was used.

## Check changes

```
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -n auto
```

After an intended change in backtest results, run the golden test with `UPDATE_GOLDEN=1` and review the diff.

## Documents

- [docs/PLAN.md](docs/PLAN.md): build plan, and choices made where the specification was silent
- [docs/PHASE4_RESULT.md](docs/PHASE4_RESULT.md): walk-forward result and the decision the owner has to make
- [docs/TECH_DEBT.md](docs/TECH_DEBT.md): known gaps, in priority order
- [docs/adr/](docs/adr/): architecture decisions

Nothing here is financial advice.
