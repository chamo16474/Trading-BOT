# Phase 4 result: owner's decision needed

**Status:** every criterion passed on 2026-12-22, some only narrowly. Phase 5 is not started and needs the
owner's written approval.

Run `ca44c0715736`, code `src-8f9d3ca34173ee51`, config `33a4ac32a16a01f5`. Full report:
`reports/walkforward-ca44c0715736.md`.

| Criterion | Required | Actual |
|---|---|---|
| Out-of-sample trades | at least 100 | 198 |
| Profit factor after costs | at least 1.2 | 1.41 |
| Return at 2x costs | above 0% | +27.2% |
| Walk-forward efficiency | at least 50% | 72% |
| Max drawdown, breaker off | at most 10% | **9.7%** |
| Beats buy-and-hold on return or drawdown | either | drawdown only (9.7% against 77.1%) |
| Neighbouring parameters, profit factor | at least 1.0 and 75% of chosen | 1.36 |
| Holdout, Feb 2025 to Dec 2026 | above 0% | **+2.6%**, 37 trades |

Out-of-sample return was +38.9% over 4.5 years (7.6% a year). Buy-and-hold made +826.5%.

## Reasons for caution

1. **Recent results are weak.** The holdout earned 1.4% a year with an average of +0.03R per trade.
   BTCUSDT lost money in it; ETHUSDT made the profit.
2. **Early folds carry the result.** Folds 1 and 2 (Aug 2020 to Jul 2021, a strong bull market) made about 70%
   of the profit. Without them the profit factor is 1.20, exactly at the limit.
3. **Efficiency depends on fold 1.** Without it, efficiency is about 45%, which would fail.
4. **A few trades decide everything.** The ten best of 198 trades made 89% of the net profit. That is normal
   for trend following, but missing a few trades live would matter.
5. **Drawdown has almost no margin.** At 2x costs it was 10.3%. The Monte Carlo 95th percentile is 14.2%, just
   under the 15% breaker, and 9% of simulated 100-trade runs lost money.
6. **The buy-and-hold test is easy to pass**, because the strategy never invests more than 40%.

Points 2 and 3 are after-the-fact checks. They do not change the formal result.

## Options

| Option | What it means |
|---|---|
| **Go to Phases 5 and 6 (recommended)** | Build execution, then paper trade for at least 8 weeks and 30 trades. No real money is at risk, and the paper gate tests the weak points above |
| Stop here | Reasonable if 1 to 8% a year does not justify the work |
| Change the strategy | Needs a new version. The holdout is used up, so a fair new test needs data from after 2026-12-22 |

If the answer is go, set `max_losing_streak: 15` in `config/base.yaml`. The simulation reached 15 straight
losses in fewer than 5% of 100-trade runs.
