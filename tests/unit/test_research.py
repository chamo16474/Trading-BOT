import math
from datetime import UTC, datetime

import pytest
from helpers import D, dataset, day, fast_strategy, settings

from tradebot.backtest import metrics
from tradebot.backtest.engine import run_backtest
from tradebot.backtest.monte_carlo import bootstrap
from tradebot.backtest.walk_forward import Params, Trial, best, grid, make_plan, neighbours, score
from tradebot.core.clock import add_months, to_ms

CONFIG = settings().walk_forward
assert CONFIG is not None


def ms(year: int, month: int, day_: int = 1) -> int:
    return to_ms(datetime(year, month, day_, tzinfo=UTC))


def test_plan_covers_history_without_touching_the_holdout() -> None:
    first, end = ms(2017, 8, 17), ms(2026, 12, 22)
    plan = make_plan(CONFIG, 200, first, end)
    assert len(plan.folds) >= 8
    assert plan.holdout.out_start == ms(2025, 2)
    assert plan.holdout.out_end == end
    assert (end - plan.holdout.out_start) / (end - first) >= 0.20
    for fold in plan.folds:
        assert fold.out_start == add_months(fold.in_start, 24)
        assert fold.out_end == add_months(fold.out_start, 6)
        assert fold.out_end <= plan.holdout.out_start
    for a, b in zip(plan.folds, plan.folds[1:], strict=False):
        assert a.out_end == b.out_start


def test_plan_needs_enough_folds() -> None:
    with pytest.raises(ValueError, match="folds"):
        make_plan(CONFIG, 200, ms(2021, 1), ms(2026, 12))


def test_grid_and_neighbours() -> None:
    assert len(grid(CONFIG)) == 27
    centre = neighbours(Params(20, 10, D("2.0")), CONFIG)
    assert len(centre) == 6
    assert Params(15, 10, D("2.0")) in centre
    assert len(neighbours(Params(15, 7, D("1.5")), CONFIG)) == 3


def measured(annual: float, drawdown: float, trades: int = 50) -> metrics.Metrics:
    return metrics.Metrics(trades, 0.4, 1.3, 0.1, annual, annual, drawdown)


def test_score_floors_drawdown_and_needs_trades() -> None:
    assert score(measured(0.1, 0.05), CONFIG) == pytest.approx(2)
    assert score(measured(0.1, 0.001), CONFIG) == pytest.approx(5)
    assert score(measured(0.1, 0.05, trades=14), CONFIG) == -math.inf


def test_selection_does_not_depend_on_order() -> None:
    trials = [Trial(p, measured(0.1, 0.05), 1.0) for p in grid(CONFIG)]
    assert best(trials) == best(trials[::-1])


def test_stitching_compounds_and_spans_runs() -> None:
    config = settings(strategy=fast_strategy())
    runs = [
        run_backtest(config, dataset(40, seed), day(7), day(40), keep_curve=True) for seed in (1, 2)
    ]
    growth, drawdown = metrics.stitch(runs)
    assert growth == pytest.approx(metrics.growth_of(runs[0]) * metrics.growth_of(runs[1]))
    assert drawdown >= max(r.max_drawdown for r in runs) - 1e-12


def test_buy_and_hold() -> None:
    data = dataset(20, 1)
    growth, drawdown = metrics.buy_and_hold(data.bars, "1d", day(1), day(20), 0.0)
    ratios = []
    for symbol in ("BTCUSDT", "ETHUSDT"):
        closes = {
            b.close_time: b.close for b in data.bars if b.timeframe == "1d" and b.symbol == symbol
        }
        ratios.append(float(closes[day(20)] / closes[day(1)]))
    assert growth == pytest.approx(sum(ratios) / 2)
    assert 0 <= drawdown < 1


def test_bootstrap_streaks_match_theory() -> None:
    # A 40% win rate gives five straight losses in about 98% of 100-trade runs.
    returns = [0.02] * 40 + [-0.01] * 60
    result = bootstrap(returns, 20_000, 100, 1, 0.05)
    assert 13 <= result.max_losing_streak <= 17
    assert result == bootstrap(returns, 20_000, 100, 1, 0.05)
    assert result.profit_factor_p05 < 4 / 3
    always = bootstrap([0.01], 10, 10, 1, 0.05)
    assert (always.max_losing_streak, always.drawdown_p95) == (1, 0.0)


def test_profit_factor_edges() -> None:
    assert metrics.profit_factor([]) == 0
