"""Markdown reports."""

from collections.abc import Sequence

from tradebot.backtest.engine import BacktestResult
from tradebot.backtest.metrics import Metrics, of_result
from tradebot.backtest.walk_forward import Gate, Plan, Trial, WalkForwardResult
from tradebot.core.clock import to_datetime

_COLUMNS = (
    "| Run | Trades | Win rate | Profit factor | Avg R | Return | Annual | Max drawdown |\n"
    "|---|---|---|---|---|---|---|---|"
)


def day(ms: int) -> str:
    return f"{to_datetime(ms):%Y-%m-%d}"


def metrics_row(name: str, m: Metrics) -> str:
    return (
        f"| {name} | {m.trades} | {m.win_rate:.0%} | {m.profit_factor:.2f} | "
        f"{m.expectancy_r:+.2f} | {m.total_return:+.1%} | {m.annual_return:+.1%} | "
        f"{m.max_drawdown:.1%} |"
    )


def backtest_report(
    provenance: Sequence[str], breaker_off: BacktestResult, breaker_on: BacktestResult
) -> str:
    halted = breaker_on.halted_at_ms
    lines = [
        "# Backtest report",
        "",
        f"Period: {day(breaker_off.start_ms)} to {day(breaker_off.end_ms)}",
        *provenance,
        "",
        "This run covers the whole period with fixed parameters, so it is in-sample.",
        "Use the walk-forward report to judge the strategy.",
        "",
        _COLUMNS,
        metrics_row("Drawdown breaker off", of_result(breaker_off)),
        metrics_row("Drawdown breaker on", of_result(breaker_on)),
        "",
        f"Unfilled limit entries (breaker off): {breaker_off.entries_unfilled}",
        f"Breaker tripped: {day(halted) if halted else 'never'}",
        "",
    ]
    return "\n".join(lines)


def walk_forward_report(
    provenance: Sequence[str],
    plan: Plan,
    result: WalkForwardResult,
    gates: Sequence[Gate],
    holdout: tuple[Trial, BacktestResult] | None,
) -> str:
    passed = all(gate.passed for gate in gates)
    lines = [
        "# Walk-forward report",
        "",
        f"## Result: {'GO criteria met' if passed else 'NO-GO'}",
        "",
        "The owner makes the final decision. Phase 5 needs written approval.",
        "",
        *provenance,
        "",
        "## Criteria",
        "",
        "| Criterion | Required | Actual | Result |",
        "|---|---|---|---|",
    ]
    names = {True: "pass", False: "**FAIL**", None: "not run"}
    lines += [f"| {g.name} | {g.required} | {g.actual} | {names[g.passed]} |" for g in gates]
    lines += [
        "",
        "## Pooled out-of-sample results",
        "",
        _COLUMNS,
        metrics_row("Drawdown breaker off (judged)", result.pooled),
        metrics_row("Drawdown breaker on", result.pooled_breaker_on),
        metrics_row("Stressed costs", result.stress),
        "",
        f"Buy-and-hold, 50/50 on daily closes: {result.hold_return:+.1%}, "
        f"drawdown {result.hold_drawdown:.1%}. It is almost always fully invested, while the "
        "strategy holds at most 40%, so the drawdown comparison is easy to pass.",
        "",
        "## Folds",
        "",
        "| # | In-sample | Out-of-sample | Chosen | IS annual | OOS annual | OOS trades | "
        "OOS PF | OOS drawdown | Buy-and-hold |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for f in result.folds:
        out = of_result(f.out)
        lines.append(
            f"| {f.fold.index} | {day(f.fold.in_start)} to {day(f.fold.out_start)} | "
            f"{day(f.fold.out_start)} to {day(f.fold.out_end)} | {f.chosen.params.label()} | "
            f"{f.chosen.metrics.annual_return:+.1%} | {out.annual_return:+.1%} | {out.trades} | "
            f"{out.profit_factor:.2f} | {out.max_drawdown:.1%} | {f.hold_growth - 1:+.1%} |"
        )
    trials = sum(len(f.trials) for f in result.folds)
    lines += ["", f"{trials} in-sample trials were run and all are stored in `research.db`.", ""]

    if result.monte_carlo:
        mc = result.monte_carlo
        lines += [
            "## Monte Carlo",
            "",
            f"{mc.runs:,} bootstrap runs of {mc.trades_per_run} trades.",
            "",
            f"- Losing streak reached in fewer than 5% of runs: **{mc.max_losing_streak}** "
            f"(median longest streak {mc.median_streak})",
            f"- Drawdown, 95th percentile: {mc.drawdown_p95:.1%}",
            f"- Profit factor, 5th percentile: {mc.profit_factor_p05:.2f}",
            f"- Runs that lose money: {mc.probability_of_loss:.0%}",
            "",
        ]
    lines += ["## Holdout", ""]
    period = f"{day(plan.holdout.out_start)} to {day(plan.holdout.out_end)}"
    if holdout is None:
        lines.append(
            f"Not run ({period}). Another criterion already failed, so the holdout stays unused "
            "and can still test a future strategy."
        )
    else:
        trial, run = holdout
        lines += [
            f"{period}, parameters {trial.params.label()}. This holdout is now spent.",
            "",
            _COLUMNS,
            metrics_row("Holdout", of_result(run)),
        ]
    return "\n".join([*lines, ""])
