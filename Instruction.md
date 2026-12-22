# Binance Trading Bot: Build Instructions (v2)

Instructions for the coding agent. This file corrects the original plan, `Binance_trading_bot_application_plan.md` ("the plan").

**Precedence:** where the two disagree, this file wins. Where this file is silent, follow the plan, but only for features in the v1 scope below.

Values marked **[D]** are engineering defaults. Put them in config, never in code.

---

## 1. Rules for the coding agent

1. Build one phase at a time (section 10). Do not start a phase until the previous phase's exit criteria pass.
2. Stop after Phase 4 and report the walk-forward result. Do not continue without the owner's written approval.
3. Never enable LIVE mode, place a live order, or ask for a live key. The owner does this.
4. Never put keys, secrets or `.env` files in git, logs or test fixtures.
5. Use `Decimal` for every price, quantity and balance. Floats are allowed only inside indicators and statistics.
6. Check Binance endpoint names, parameters and symbol flags against the current official docs before coding them. Do not rely on memory.
7. If a requirement is unclear or contradictory, stop and ask. Do not guess in risk or execution code.
8. Every fix in section 11 needs a passing test.

---

## 2. Scope of v1

| In v1 | Not in v1 |
|---|---|
| Binance Spot, long-only | Futures, margin, shorting |
| BTCUSDT and ETHUSDT | Other symbols |
| One strategy: `donchian_breakout` [D] | `ma_cross`, `rsi_revert` |
| 4h entries with a 1d trend filter [D] | 15m and 1h entries |
| Python 3.13 | Rust, numba |
| SQLite (WAL) and Parquet | PostgreSQL, Redis, TimescaleDB |
| Telegram alerts and commands, CLI | Web dashboard |
| Backtest, Testnet, Demo, Paper; Live code locked | Regime detection, leaderboard, PBO |

1m candles are used only for backtest drill-down and loss-limit checks, never for signals.

---

## 3. Market data

No API key is needed for any source here.

| Use | Source |
|---|---|
| Backtest history | Monthly and daily zips from `https://data.binance.vision` |
| Recent candles and gap filling | `GET https://data-api.binance.vision/api/v3/klines` (max 1,000 per call) |
| Paper trading, live prices | `wss://data-stream.binance.vision` |

**History**
- Load all available BTCUSDT and ETHUSDT history for 1m, 4h and 1d. Three years is not enough.
- Verify each zip against its `.CHECKSUM` file.
- Detect the timestamp unit per file and normalise to milliseconds. Spot files from 2025-01-01 use microseconds.
- Upsert on `(symbol, interval, open_time)`.
- Flag missing candles. Never forward-fill prices.
- Save a hash of the dataset with every backtest, because history can be revised.

**Live streams** (per symbol)
- `@kline_4h`, `@kline_1d`, `@kline_1m`: act only when `x == true`
- `@bookTicker`: bid, ask and spread
- `@trade`: required for paper stop and limit fills (missing from the plan's subscription list)

**Connection rules**
- Reconnect with exponential backoff and jitter, and before the 24-hour connection limit.
- After every reconnect, backfill candles through REST before evaluating signals.
- If data is stale, block new entries. Never block exits or protection.
- Record `@bookTicker` during paper trading to calibrate slippage.

Do not judge strategy performance on Testnet prices. Testnet is only for testing order mechanics.

---

## 4. Strategy

Default parameters [D]:

| Rule | Definition |
|---|---|
| Permission (1d) | Last closed 1d candle: `close > SMA200` |
| Entry (4h) | `close[t] > max(high[t-20 .. t-1])` and flat |
| Signal exit (4h) | `close[t] < min(low[t-10 .. t-1])` |
| Stop | `entry_ref - 2 x ATR20` |
| Take-profit | `entry_ref + 3 x (entry_ref - stop)` |

- Permission **and** entry are both required. Remove the plan's `confidence = agreeing_TFs / 3` score: it was always at least 2/3, so it filtered nothing.
- A 1d candle is visible only at or after its close time.
- The strategy is a pure function of closed candles: no network, clock or exchange access.
- Return HOLD with a reason code during warm-up and after data gaps.

**Entry reference**

```text
limit_price = floor_to_tick(signal_close x (1 + entry_buffer))   # entry_buffer = 0.2% [D]
entry_ref   = limit_price        # used for sizing, stop and take-profit
```

---

## 5. Position sizing

```text
risk_amount   = equity x risk_pct                      # 1.0% [D], hard max 2.0%
stop_dist     = entry_ref - stop                       # must be > 0
cost_pct      = 2 x taker_fee + round_trip_slippage    # 0.2% + 0.05% [D]
stop_dist_eff = stop_dist + entry_ref x cost_pct

qty = min(
    risk_amount / stop_dist_eff,
    equity x 20% / entry_ref,                          # position cap [D]
    free_quote x 0.98 / entry_ref,
    (equity x 40% - open_notional) / entry_ref         # total exposure cap [D]
)
qty = floor_to_step(qty)
```

**Reject the entry when:**
- `cost_in_R = cost_pct / (stop_dist / entry_ref)` is above `0.10` [D]: code `COST_TOO_HIGH`
- quantity or entry notional is below the exchange minimum: code `SIZE_BELOW_MIN`
- the protective order would be too small: code `PROTECTION_BELOW_MIN`

```text
net_qty = floor_to_step(qty x (1 - base_fee))          # base_fee = 0 if fees are paid in BNB
require net_qty x stop >= min_notional x 1.05
```

Never round a quantity up. Log which limit was binding and the **effective risk %** for every trade. The 20% cap means real risk is below 1% whenever the stop is closer than about 4.75%.

---

## 6. Risk manager

### 6.1 Gates depend on the order type

The plan's single gate list would reject valid stops and block exits. Use this table instead.

| Check | ENTRY | EXIT | PROTECT | CANCEL | EMERGENCY_EXIT |
|---|---|---|---|---|---|
| Mode, adapter and key match | Yes | Yes | Yes | Yes | Yes |
| Allowed by trading state (6.2) | Yes | Yes | Yes | Yes | Yes |
| Fresh data, clock offset | Yes | Log only | Log only | No | Log only |
| Daily, weekly, drawdown limits | Yes | No | No | No | No |
| Cooldowns, internal order rate | Yes | No | No | No | No |
| Position count, exposure, size, risk | Yes | No | No | No | No |
| Price deviation, spread, depth | Yes | Log only | **No** | No | Log only |
| Exchange filters (tick, step, notional) | Yes | Yes | Yes | No | Yes |
| Balance | Quote | Base, after the OCO is cancelled | Base | No | Base, after cancel |
| Stop and target defined | Yes | No | Yes | No | No |

If the clock offset would make Binance reject an exit, resync the clock and retry. Do not drop the exit.

### 6.2 Trading states

| State | Allowed |
|---|---|
| ACTIVE | Everything |
| REDUCE_ONLY | EXIT, PROTECT, CANCEL, EMERGENCY_EXIT |
| HALTED | PROTECT, CANCEL, EMERGENCY_EXIT |

### 6.3 RiskManager does no I/O

`check()`, `on_fill()`, `on_bar()` and `trip()` return a list of actions. The OrderManager carries them out. For a kill, persist the latch **before** any network call.

### 6.4 Limits

| Limit | Default [D] | Action |
|---|---|---|
| Open positions | 1 per symbol, 2 total | Reject entry |
| Daily loss (mark-to-market, resets 00:00 UTC) | -2% | REDUCE_ONLY |
| Weekly loss | -5% | REDUCE_ONLY |
| Drawdown from equity high | -15% | HALTED, manual reset |
| New orders | 10/min, 100/day | HALTED |
| Exchange rejects | 5 in 5 min | HALTED |
| Losing streak | From simulation, see below | Alert, then REDUCE_ONLY |

- **Losing streaks:** do not use the plan's fixed "3 losses" and "5 losses" rules. A profitable strategy with a 40% win rate has about a 98% chance of five straight losses within 100 trades. Bootstrap the out-of-sample trades and choose the streak length reached in fewer than 5% of 100-trade runs.
- **Acknowledgement:** daily and weekly locks need a manual acknowledgement in Paper, Demo, Testnet and Live. In Backtest they auto-acknowledge at the next UTC day or ISO week.
- **Parity:** check loss limits on closed 1m candles in both backtest and live.

---

## 7. Order execution

### 7.1 Entry with protection attached

Do not use a MARKET entry with a separate OCO as the main path, and do not use OTOCO. Use **OPOCO**, which sizes the OCO from the quantity actually received.

1. Check `otoAllowed`, `opoAllowed` and `ocoAllowed` for the symbol in `exchangeInfo`.
2. Place the OPOCO: working leg `LIMIT` BUY at `limit_price`; pending legs `LIMIT_MAKER` at the take-profit and `STOP_LOSS` at the stop.
3. The OCO appears only after a **full** fill. If the entry is not fully filled in 10 s [D]:
   1. cancel the order list and confirm the cancel;
   2. re-read the fills and the balance;
   3. nothing filled: drop the signal;
   4. partly filled: place an OCO for the net quantity at once;
   5. partly filled but below the minimum notional: record it as dust and send an alert.
4. Confirm that protection is active through the user stream, or by query.
5. If protection fails twice, run EMERGENCY_EXIT and send a CRITICAL alert.

**Fallback** if OPOCO is not allowed: `LIMIT` IOC entry, then an OCO for the net filled quantity.

If price is already above the take-profit or below the stop when an OCO is placed, sell at market instead.

### 7.2 Exit on a signal

The coins are locked by the OCO, so it must be cancelled first.

```text
1. Take the per-symbol lock. Persist state = EXITING.
2. Cancel the OCO.
   - If it is already gone, query it. If the stop or target filled, record the close and finish.
3. Confirm the cancel. Re-read the free base balance.
4. Market-sell the bot-owned quantity, floored to step size.
5. Confirm the fill. Persist state = CLOSED. Release the lock.
6. If the sell definitely failed, restore the OCO at once and send a CRITICAL alert.
   If the result is unknown, follow 7.4.
```

- The watchdog must skip a symbol while its lock is held.
- If `EXITING` lasts longer than 15 s [D], send a CRITICAL alert and start recovery.
- On restart in `EXITING`, read the real balance and open orders, then finish the sale or restore protection.
- EMERGENCY_EXIT uses the same procedure.

### 7.3 Client order IDs

```text
signal_id       = sha1(mode|strategy|version|params_hash|symbol|tf|close_time|action)[:12]
client_order_id = b1-{strat3}-{signal_id}-{leg}-{attempt}
example           b1-don-7f3a9c2d10ab-sl-02
```

- Maximum 36 characters. Legs: `ent`, `tp`, `sl`, `ext`, `emg`, `lst`.
- Every new placement increments `attempt`, so replaced stops do not clash with the `orders` primary key.
- Write the order to the DB before sending it.

### 7.4 Unknown order results (timeout, 5xx, -1006, -1007)

Do **not** rely on Binance rejecting a duplicate ID. An ID can be reused after the earlier order fills.

**Entries: never resubmit.**
1. Query the order and list by client ID for up to 30 s, while watching the user stream.
2. Found: adopt it and confirm protection.
3. Not found: try to cancel by ID, then compare balances and `myTrades`.
4. Still nothing: mark it `ABANDONED` and drop the signal. Keep the symbol blocked until two clean reconciliations pass.
5. If the order appears later, reconciliation adopts and protects it.

**Exits:** query the order and re-read the balance. Retry with a new attempt number only if the coins are still there and no sell order is open.

### 7.5 Watchdog and reconciliation

- Watchdog: at startup and every 30 s [D]. Every bot-owned position must have an active OCO, unless its symbol lock is held.
- Reconciler: at startup, before any trading, and every 60 s [D]. Compare orders, balances and fills with the exchange.
- Any unexplained mismatch moves the bot to REDUCE_ONLY.
- Treat only `b1-` orders as the bot's own. Never touch the owner's other orders or coins.

---

## 8. Kill switch

| Level | Action |
|---|---|
| L1 Pause | Latched REDUCE_ONLY. Protection stays. |
| L2 Halt (default) | HALTED. Cancel unfilled entries **one by one**. Protection stays. |
| L3 Flatten | HALTED. Cancel everything the bot owns and market-sell its positions. Needs confirmation. |

- Never call `DELETE /api/v3/openOrders`. It also cancels the protective OCOs.
- At L2, handle a partly filled entry as in 7.1 step 3.
- Triggers: Telegram, CLI and automatic limits.
- The latch survives restarts. Reset is manual and logged.

**Standalone kill script** (`tools/kill.py`), for when the bot itself hangs:
- Talks directly to Binance. It must work without the bot process or the database.
- Uses its own trade-only API key with withdrawals disabled.
- Order of work: write a latch file, stop the bot container, then cancel or flatten.
- The bot checks the latch file at boot and before every ENTRY.
- `--flatten` requires a typed confirmation.
- Runbook fallback: use the Binance app to cancel orders, then disable the API key.

---

## 9. Backtester

Reuse the live strategy, sizer and RiskManager code.

**Process bars grouped by close time**, so BTC and ETH share cash correctly:

```text
for close_time, bars in group_by_close_time(feed):
    1. fill or expire entries and exits queued at the previous close
    2. attach protection to new fills
    3. match stops and targets inside these bars
    4. mark the whole portfolio to market
    5. update risk limits and daily or weekly resets
    6. evaluate signals in a fixed symbol order
    7. size, risk-check and queue orders for the next bar
```

**Fill rules**
- Entry: if `open x (1 + slip) <= limit_price`, fill there. Otherwise record it as unfilled. This matches the live limit entry.
- Signal exit: next open x `(1 - slip)`.
- Stop: `min(stop, open) x (1 - slip)`.
- Take-profit: only when `high > take_profit`.
- Stop and target in the same bar: use 1m candles to find which came first. If still unclear, assume the stop.
- Fees: 0.1% per side, charged in the asset received.

**Drawdown reporting.** Run every final backtest twice: with the 15% breaker off, to see the true drawdown, and with it on, to see live behaviour. Judge the drawdown gate on the breaker-off run.

### Walk-forward test

| Setting | Default [D] |
|---|---|
| Final holdout | Most recent 20%, used exactly once |
| In-sample / out-of-sample | 24 months / 6 months, rolling |
| Folds | At least 8 |
| Parameter combinations | At most 30. Log every one. |

**Go / no-go criteria** (out-of-sample, pooled across folds and both symbols) [D]:
- at least 100 trades
- profit factor at least 1.2 after costs
- still profitable at 2x fees and slippage
- walk-forward efficiency at least 50%
- max drawdown at most 10%
- beats buy-and-hold on return or on drawdown
- similar results from neighbouring parameters
- positive result on the single holdout run

**If it fails, stop.** Do not build execution, loosen the criteria, or tune against the holdout. Report the result to the owner.

---

## 10. Build order

| Phase | Build | Exit criteria |
|---|---|---|
| 0. Foundations | Repo, CI, config, logging with redaction, SQLite, Decimal helpers | CI green, no secrets in git |
| 1. Data | Loader, checksum, unit normalisation, gap detection, indicators | Full history loaded, gaps listed, indicator tests pass |
| 2. Strategy and backtester | Strategy, engine, fills, fees, report | Lookahead, hand-calculated and golden tests pass |
| 3. Risk | Sizer, gate table, limits, states | Unit and property tests pass, risk on in every backtest |
| 4. Walk-forward | Runner, holdout, Monte Carlo, report | **GO / NO-GO decision by the owner** |
| 5. Execution | Adapter, OPOCO, exits, IDs, reconciler, watchdog, kill script | Fault-injection tests pass; every order path and kill level works on Testnet and Demo |
| 6. Paper | Streams, PaperBroker, Telegram, heartbeat | 72 hours unattended with no unexplained errors, then the paper gate |
| 7. Small live | Go-live checklist, owner enables LIVE | Owner approval |
| 8. Later | Dashboard, more strategies, regimes, leaderboard | Only after stable live results |

### Paper gate

- At least 8 weeks **and** 30 trades. On 4h candles this may take several months.
- Replay the same period through the backtester. Signals must match exactly, and every fill difference must be explained.
- Win rate inside the 95% binomial range for the backtest win rate. Do not use the plan's fixed +/-10 points: a healthy strategy fails that about 19% of the time over 30 trades.
- Drawdown below the Monte Carlo 95th percentile.
- Measured slippage no worse than modelled.

### Live demotion

Return to paper when live drawdown exceeds the Monte Carlo 95th percentile, or when the profit factor over the last 100 trades falls below the 5th percentile of the bootstrap. Do not use "30-trade profit factor below 1": a healthy strategy has about an 89% chance of hitting that within 100 trades.

---

## 11. Required tests for the fixes

| # | Test | Expected result |
|---|---|---|
| 1 | Take-profit 8% from mid | PROTECT approved |
| 2 | Exit with stale data and a 2% spread | EXIT approved, warning logged |
| 3 | Signal exit with an active OCO | OCO cancelled, then sold, exactly once |
| 4 | Stop fills while the exit is cancelling the OCO | One close, no second sell |
| 5 | Watchdog runs during EXITING | Does not re-place the OCO |
| 6 | Crash after cancel, before sell | Restart finishes the sale or restores protection |
| 7 | Timeout on an entry that really filled | One position, protected |
| 8 | Timeout on an entry that never arrived | No resubmit, signal dropped |
| 9 | Protection replaced three times | Three unique IDs, no DB clash |
| 10 | OPOCO entry only 40% filled | Remainder cancelled, filled part protected or logged as dust |
| 11 | Bot process frozen | `tools/kill.py` still works |
| 12 | L2 kill with an open position | Entry orders cancelled, OCO untouched |
| 13 | Small account, notional valid at entry but not at stop | `PROTECTION_BELOW_MIN` |
| 14 | Stop 0.6% away | `COST_TOO_HIGH` |
| 15 | BTC and ETH signals at the same close, cash for one | Second is capped or rejected, cash never negative |
| 16 | Daily limit hit in a backtest | No entries until the next UTC day, then auto-resume |
| 17 | 1d filter false, 4h breakout true | No entry |
| 18 | File with microsecond timestamps | Correct dates after loading |
| 19 | `RiskManager` module | No network or database imports |

Also keep the plan's lookahead, warm-up, golden-regression, property and fault-injection tests where they fit the v1 scope.

---

## 12. Owner checklist before live

- [ ] Phase 4 passed and the paper gate passed
- [ ] Dedicated sub-account containing only money you can afford to lose
- [ ] API keys: read and spot trading only, withdrawals off, IP-whitelisted
- [ ] 2FA and withdrawal whitelist on the main account
- [ ] All kill levels and the standalone script tested
- [ ] Database backup restored successfully
- [ ] Telegram alerts and the external heartbeat reach your phone
- [ ] `max_live_capital` set
- [ ] Sri Lankan rules on crypto, tax and funding confirmed with a local professional. The plan's note is out of date: Act No. 17 of 2026 now covers virtual asset service providers, and licensing rules are still being developed.

---

## 13. Verify on Testnet and Demo before relying on it

- [ ] OPOCO parameter names and accepted order types for both symbols
- [ ] What happens to received coins when a partly filled OPOCO is cancelled
- [ ] Protective quantity when fees are paid in BTC/ETH and when paid in BNB
- [ ] Error codes for cancelling an already-filled OCO
- [ ] Current rate limits, read from `exchangeInfo`

**Official docs**
- Trading endpoints: https://developers.binance.com/docs/binance-spot-api-docs/rest-api/trading-endpoints
- OPO and OPOCO: https://developers.binance.com/docs/binance-spot-api-docs/faqs/opo
- Streams: https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams
- Public data: https://github.com/binance/binance-public-data
- Changelog: https://developers.binance.com/docs/binance-spot-api-docs

---

These instructions aim to make the bot safe and its test results honest. They do not guarantee profit, and nothing here is financial advice.
