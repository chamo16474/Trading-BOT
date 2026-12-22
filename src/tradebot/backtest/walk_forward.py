"""Rolling walk-forward test, its go / no-go gates and the single-use holdout."""

from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import product
from pathlib import Path

from tradebot.backtest import metrics
from tradebot.backtest.engine import BacktestResult, load_dataset, run_backtest
from tradebot.backtest.metrics import Metrics
from tradebot.backtest.monte_carlo import MonteCarloResult, bootstrap
from tradebot.config.settings import Settings, WalkForwardSettings
from tradebot.core.clock import DAY_MS, add_months, to_datetime, to_ms
from tradebot.data.candle_store import CandleStore


@dataclass(frozen=True, slots=True, order=True)
class Params:
    entry_lookback: int
    exit_lookback: int
    stop_atr: Decimal

    def label(self) -> str:
        return f"entry={self.entry_lookback} exit={self.exit_lookback} stop={self.stop_atr}"


@dataclass(frozen=True, slots=True)
class Fold:
    index: int
    in_start: int
    out_start: int
    out_end: int


@dataclass(frozen=True, slots=True)
class Plan:
    folds: tuple[Fold, ...]
    holdout: Fold  # its in-sample window only chooses the parameters


@dataclass(frozen=True, slots=True)
class Trial:
    params: Params
    metrics: Metrics
    score: float


@dataclass(frozen=True, slots=True)
class FoldResult:
    fold: Fold
    trials: tuple[Trial, ...]  # every combination, including failures
    chosen: Trial
    out: BacktestResult  # drawdown breaker off
    out_breaker_on: BacktestResult
    out_stress: BacktestResult
    neighbours: tuple[BacktestResult, ...]
    hold_growth: float
    hold_drawdown: float


@dataclass(frozen=True, slots=True)
class Gate:
    name: str
    required: str
    actual: str
    passed: bool | None  # None: not evaluated


@dataclass(frozen=True, slots=True)
class WalkForwardResult:
    folds: tuple[FoldResult, ...]
    pooled: Metrics
    pooled_breaker_on: Metrics
    stress: Metrics
    hold_return: float
    hold_drawdown: float
    efficiency: float
    neighbour_profit_factor: float
    monte_carlo: MonteCarloResult | None
    gates: tuple[Gate, ...]

    @property
    def passed(self) -> bool:
        return all(gate.passed for gate in self.gates)


def grid(config: WalkForwardSettings) -> list[Params]:
    g = config.grid
    return [Params(*combo) for combo in product(g.entry_lookback, g.exit_lookback, g.stop_atr)]


def neighbours(params: Params, config: WalkForwardSettings) -> list[Params]:
    """Combinations one grid step away in exactly one parameter."""
    result: list[Params] = []
    for name in ("entry_lookback", "exit_lookback", "stop_atr"):
        options = sorted(getattr(config.grid, name))
        position = options.index(getattr(params, name))
        result += [
            replace(params, **{name: options[near]})
            for near in (position - 1, position + 1)
            if 0 <= near < len(options)
        ]
    return result


def with_params(settings: Settings, params: Params, breaker: bool) -> Settings:
    strategy = settings.strategy.model_copy(
        update={
            "entry_lookback": params.entry_lookback,
            "exit_lookback": params.exit_lookback,
            "stop_atr": params.stop_atr,
        }
    )
    risk = settings.risk.model_copy(update={"drawdown_breaker": breaker})
    return settings.model_copy(update={"strategy": strategy, "risk": risk})


def make_plan(config: WalkForwardSettings, trend_sma: int, first_ms: int, end_ms: int) -> Plan:
    """Split history. The holdout is the most recent part; folds end where it begins."""
    span = end_ms - first_ms
    boundary = to_datetime(end_ms - int(span * config.holdout_pct))
    holdout_start = to_ms(boundary.replace(day=1, hour=0, minute=0, second=0, microsecond=0))
    tradable = first_ms + (trend_sma + 1) * DAY_MS
    ins, outs = config.in_sample_months, config.out_of_sample_months

    folds: list[Fold] = []
    out_end = holdout_start
    while True:
        out_start = add_months(out_end, -outs)
        in_start = add_months(out_start, -ins)
        if in_start < tradable:
            break
        folds.append(Fold(0, in_start, out_start, out_end))
        out_end = out_start
    folds.reverse()
    if len(folds) < config.min_folds:
        raise ValueError(f"history allows {len(folds)} folds, {config.min_folds} are required")
    numbered = tuple(
        Fold(i, f.in_start, f.out_start, f.out_end) for i, f in enumerate(folds, start=1)
    )
    holdout = Fold(0, add_months(holdout_start, -ins), holdout_start, end_ms)
    return Plan(numbered, holdout)


def score(result: Metrics, config: WalkForwardSettings) -> float:
    if result.trades < config.min_in_sample_trades:
        return float("-inf")
    return result.annual_return / max(result.max_drawdown, float(config.score_drawdown_floor))


def select(settings: Settings, data_dir: Path, fold: Fold) -> tuple[Trial, ...]:
    """Score every combination on the in-sample window only."""
    config = _walk_forward(settings)
    data = load_dataset(CandleStore(data_dir), settings, fold.in_start, fold.out_start)
    trials = []
    for params in grid(config):
        run = run_backtest(
            with_params(settings, params, breaker=False), data, fold.in_start, fold.out_start
        )
        measured = metrics.of_result(run)
        trials.append(Trial(params, measured, score(measured, config)))
    return tuple(trials)


def best(trials: Sequence[Trial]) -> Trial:
    # Ties are broken by the parameters, so the choice never depends on run order.
    return max(trials, key=lambda trial: (trial.score, trial.params))


def run_fold(settings: Settings, data_dir: Path, fold: Fold) -> FoldResult:
    config = _walk_forward(settings)
    trials = select(settings, data_dir, fold)
    chosen = best(trials)

    store = CandleStore(data_dir)
    data = load_dataset(store, settings, fold.out_start, fold.out_end)
    window = (data, fold.out_start, fold.out_end)
    breaker_off = with_params(settings, chosen.params, breaker=False)
    growth, drawdown = metrics.buy_and_hold(
        data.bars,
        settings.strategy.trend_timeframe,
        fold.out_start,
        fold.out_end,
        float(settings.costs.taker_fee),
    )
    return FoldResult(
        fold=fold,
        trials=trials,
        chosen=chosen,
        out=run_backtest(breaker_off, *window, keep_curve=True),
        out_breaker_on=run_backtest(
            with_params(settings, chosen.params, breaker=True), *window, keep_curve=True
        ),
        out_stress=run_backtest(
            breaker_off,
            *window,
            cost_multiplier=config.gates.stress_cost_multiplier,
            keep_curve=True,
        ),
        neighbours=tuple(
            run_backtest(with_params(settings, params, breaker=False), *window)
            for params in neighbours(chosen.params, config)
        ),
        hold_growth=growth,
        hold_drawdown=drawdown,
    )


def run_walk_forward(
    settings: Settings, data_dir: Path, plan: Plan, progress: Callable[[str], None]
) -> WalkForwardResult:
    config = _walk_forward(settings)
    results: list[FoldResult] = []
    with ProcessPoolExecutor(min(config.max_workers, len(plan.folds))) as pool:
        futures = [pool.submit(run_fold, settings, data_dir, fold) for fold in plan.folds]
        for future in futures:
            done = future.result()
            results.append(done)
            progress(
                f"fold {done.fold.index}/{len(plan.folds)}: {done.chosen.params.label()}, "
                f"{len(done.out.trades)} out-of-sample trades"
            )
    return evaluate(results, settings, data_dir)


def evaluate(folds: Sequence[FoldResult], settings: Settings, data_dir: Path) -> WalkForwardResult:
    config = _walk_forward(settings)
    start, end = folds[0].fold.out_start, folds[-1].fold.out_end
    pooled = _pool([f.out for f in folds], end - start)
    breaker_on = _pool([f.out_breaker_on for f in folds], end - start)
    stress = _pool([f.out_stress for f in folds], end - start)

    in_sample = sum(f.chosen.metrics.annual_return for f in folds) / len(folds)
    out_sample = sum(metrics.of_result(f.out).annual_return for f in folds) / len(folds)
    efficiency = out_sample / in_sample if in_sample > 0 else 0.0
    around = metrics.profit_factor([t for f in folds for run in f.neighbours for t in run.trades])

    trend = settings.strategy.trend_timeframe
    held = load_dataset(CandleStore(data_dir), settings, start, end)
    hold_growth, hold_drawdown = metrics.buy_and_hold(
        held.bars, trend, start, end, float(settings.costs.taker_fee)
    )

    returns = [float(t.return_pct) for f in folds for t in f.out.trades]
    mc = config.monte_carlo
    simulation = (
        bootstrap(returns, mc.runs, mc.trades_per_run, mc.seed, float(mc.streak_probability))
        if returns
        else None
    )

    g = config.gates
    similar = around >= float(g.neighbour_min_profit_factor) and around >= (
        pooled.profit_factor * float(g.neighbour_min_ratio)
    )
    gates = (
        Gate("Trades", f">= {g.min_trades}", str(pooled.trades), pooled.trades >= g.min_trades),
        Gate(
            "Profit factor after costs",
            f">= {g.min_profit_factor}",
            f"{pooled.profit_factor:.2f}",
            pooled.profit_factor >= float(g.min_profit_factor),
        ),
        Gate(
            f"Profitable at {g.stress_cost_multiplier}x costs",
            "> 0%",
            f"{stress.total_return:.1%}",
            stress.net_profitable,
        ),
        Gate(
            "Walk-forward efficiency",
            f">= {g.min_efficiency:.0%}",
            f"{efficiency:.0%}",
            efficiency >= float(g.min_efficiency),
        ),
        Gate(
            "Max drawdown, breaker off",
            f"<= {g.max_drawdown:.0%}",
            f"{pooled.max_drawdown:.1%}",
            pooled.max_drawdown <= float(g.max_drawdown),
        ),
        Gate(
            "Beats buy-and-hold on return or drawdown",
            f"return > {hold_growth - 1:.0%} or drawdown < {hold_drawdown:.0%}",
            f"{pooled.total_return:.1%}, {pooled.max_drawdown:.1%}",
            pooled.total_return > hold_growth - 1 or pooled.max_drawdown < hold_drawdown,
        ),
        Gate(
            "Neighbouring parameters similar",
            f"PF >= {g.neighbour_min_profit_factor} and >= {g.neighbour_min_ratio:.0%} of chosen",
            f"{around:.2f}",
            similar,
        ),
    )
    return WalkForwardResult(
        folds=tuple(folds),
        pooled=pooled,
        pooled_breaker_on=breaker_on,
        stress=stress,
        hold_return=hold_growth - 1,
        hold_drawdown=hold_drawdown,
        efficiency=efficiency,
        neighbour_profit_factor=around,
        monte_carlo=simulation,
        gates=gates,
    )


def run_holdout(settings: Settings, data_dir: Path, plan: Plan) -> tuple[Trial, BacktestResult]:
    """The caller must first claim the holdout in the research database."""
    fold = plan.holdout
    chosen = best(select(settings, data_dir, fold))
    data = load_dataset(CandleStore(data_dir), settings, fold.out_start, fold.out_end)
    result = run_backtest(
        with_params(settings, chosen.params, breaker=False),
        data,
        fold.out_start,
        fold.out_end,
        keep_curve=True,
    )
    return chosen, result


def _pool(runs: Sequence[BacktestResult], duration_ms: int) -> Metrics:
    growth, drawdown = metrics.stitch(runs)
    trades = [trade for run in runs for trade in run.trades]
    return metrics.summarise(trades, growth, drawdown, duration_ms)


def _walk_forward(settings: Settings) -> WalkForwardSettings:
    if settings.walk_forward is None:
        raise ValueError("walk_forward settings are missing")
    return settings.walk_forward
