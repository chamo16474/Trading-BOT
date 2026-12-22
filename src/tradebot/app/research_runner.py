"""Runs backtests and the walk-forward test, stores every result and writes reports."""

import logging
import time
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from tradebot.app.provenance import code_version
from tradebot.backtest import metrics, report, walk_forward
from tradebot.backtest.engine import BacktestResult, load_dataset, run_backtest
from tradebot.backtest.walk_forward import Gate, Params, Trial
from tradebot.config.settings import Settings
from tradebot.core.clock import DAY_MS
from tradebot.data.candle_store import CandleStore
from tradebot.persistence.database import RESEARCH, connect
from tradebot.persistence.repositories import (
    ResearchRepository,
    Run,
    RunRepository,
    SqliteDecisionRecorder,
)
from tradebot.strategies.donchian_breakout import DonchianBreakout

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Paths:
    data: Path
    state: Path
    reports: Path


def available_period(settings: Settings, store: CandleStore) -> tuple[int, int]:
    """First candle and last full UTC day that every symbol has."""
    firsts, lasts = [], []
    for symbol in settings.symbols:
        for timeframe in (settings.strategy.entry_timeframe, settings.strategy.trend_timeframe):
            bars = store.read(symbol, timeframe)
            firsts.append(int(bars.open_time[0]))
            lasts.append(int(bars.open_time[-1]))
        lasts.append(int(store.read(symbol, "1m").open_time[-1]))
    return max(firsts), min(last // DAY_MS * DAY_MS + DAY_MS for last in lasts)


def backtest(
    settings: Settings, paths: Paths, start_ms: int | None = None, end_ms: int | None = None
) -> Path:
    store = CandleStore(paths.data)
    first, last = available_period(settings, store)
    plan = _plan(settings, first, last)
    start = start_ms if start_ms is not None else first + (settings.strategy.trend_sma + 1) * DAY_MS
    end = end_ms if end_ms is not None else plan.holdout.out_start
    if not first < start < end <= last:
        raise ValueError("the period is outside the stored history")
    if end > plan.holdout.out_start:
        raise ValueError(
            f"the period must end by {report.day(plan.holdout.out_start)}: "
            "later data is the walk-forward holdout"
        )
    data = load_dataset(store, settings, start, end)
    run = _new_run(settings, data.digest)
    params = Params(
        settings.strategy.entry_lookback,
        settings.strategy.exit_lookback,
        settings.strategy.stop_atr,
    )
    with closing(connect(paths.state / "research.db", RESEARCH)) as db:
        RunRepository(db).add(run)
        recorder = SqliteDecisionRecorder(db, run.run_id)
        off = run_backtest(
            walk_forward.with_params(settings, params, breaker=False), data, start, end
        )
        on = run_backtest(
            walk_forward.with_params(settings, params, breaker=True),
            data, start, end, recorder=recorder,
        )  # fmt: skip
        recorder.flush()
        repository = ResearchRepository(db)
        for label, result in (("breaker_off", off), ("breaker_on", on)):
            _store(repository, run.run_id, label, result)
    text = report.backtest_report(_provenance(run), off, on)
    return _write(paths.reports, f"backtest-{run.run_id}.md", text)


def run_walk_forward(settings: Settings, paths: Paths) -> tuple[Path, bool]:
    store = CandleStore(paths.data)
    first, last = available_period(settings, store)
    plan = _plan(settings, first, last)
    digest = load_dataset(store, settings, first, last).digest
    run = _new_run(settings, digest)
    result = walk_forward.run_walk_forward(settings, paths.data, plan, log.info)

    holdout: tuple[Trial, BacktestResult] | None = None
    with closing(connect(paths.state / "research.db", RESEARCH)) as db:
        RunRepository(db).add(run)
        repository = ResearchRepository(db)
        for f in result.folds:
            repository.add_fold(
                run.run_id,
                f.fold.index,
                (f.fold.in_start, f.fold.out_start, f.fold.out_end),
                f.chosen.params.label(),
                [(t.params.label(), t.score, asdict(t.metrics)) for t in f.trials],
            )
            _store(repository, run.run_id, f"fold_{f.fold.index}", f.out)
        if result.passed:
            strategy = f"{DonchianBreakout.name}/{DonchianBreakout.version}"
            repository.claim_holdout(strategy, run.run_id, run.started_ms)
            holdout = walk_forward.run_holdout(settings, paths.data, plan)
            _store(repository, run.run_id, "holdout", holdout[1])

    gates = [*result.gates, _holdout_gate(holdout)]
    text = report.walk_forward_report(_provenance(run), plan, result, gates, holdout)
    path = _write(paths.reports, f"walkforward-{run.run_id}.md", text)
    return path, all(gate.passed for gate in gates)


def _holdout_gate(holdout: tuple[Trial, BacktestResult] | None) -> Gate:
    if holdout is None:
        return Gate("Positive holdout run", "> 0%", "not run", None)
    measured = metrics.of_result(holdout[1])
    return Gate(
        "Positive holdout run", "> 0%", f"{measured.total_return:.1%}", measured.net_profitable
    )


def _plan(settings: Settings, first: int, last: int) -> walk_forward.Plan:
    if settings.walk_forward is None:
        raise ValueError("walk_forward settings are missing")
    return walk_forward.make_plan(settings.walk_forward, settings.strategy.trend_sma, first, last)


def _new_run(settings: Settings, dataset_hash: str) -> Run:
    return Run(
        run_id=uuid.uuid4().hex[:12],
        mode=settings.mode.value,
        started_ms=int(time.time() * 1000),
        git_sha=code_version(),
        config_hash=settings.hash(),
        dataset_hash=dataset_hash,
    )


def _store(repository: ResearchRepository, run_id: str, label: str, result: BacktestResult) -> None:
    repository.add_backtest(
        run_id,
        label,
        (result.start_ms, result.end_ms),
        asdict(metrics.of_result(result)),
        result.trades,
    )


def _provenance(run: Run) -> list[str]:
    return [
        f"Run `{run.run_id}`, code `{run.git_sha}`, config `{run.config_hash}`, "
        f"dataset `{run.dataset_hash}`"
    ]


def _write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path
