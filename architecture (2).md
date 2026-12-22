# Binance Trading Bot: Application Architecture (v1)

How the application is structured and how its parts work together. Read it with `instruction.md`, which defines the trading rules, limits, tests and build phases.

**Order of authority:** `instruction.md`, then this file, then the original plan.
**[D]** marks a default that belongs in config.

## Contents

1. Architecture goals
2. System overview
3. Processes and storage
4. Layers and dependency rules
5. Folder structure
6. Core data types
7. Interfaces
8. Live runtime and concurrency
9. Main workflows
10. State machines
11. Database
12. Configuration and modes
13. Exchange adapter
14. Failure handling
15. Alerts, logs and health
16. Security
17. Deployment
18. Where each part is tested and built
19. Key decisions

---

## 1. Architecture goals

| Goal | How the design achieves it |
|---|---|
| Backtest and live make the same decisions | One `TradingCore` is used in every mode |
| No position without a stop | Protection lives on Binance and is checked by a watchdog |
| No duplicate orders | Orders are saved before sending; uncertain entries are never resubmitted |
| Survive crashes | All important state is in the database and compared with Binance at startup |
| Stop even if the bot hangs | A separate kill script talks directly to Binance |
| Buildable by one person | One process, one language, SQLite |

---

## 2. System overview

```mermaid
flowchart LR
    owner["Owner"]
    subgraph vps["VPS"]
        bot["bot process"]
        kill["tools/kill.py"]
        db[("SQLite, one file per mode")]
        latch["latch file"]
    end
    subgraph research["Research, on demand"]
        bt["backtest and walk-forward CLI"]
        pq[("Parquet candles")]
    end
    subgraph binance["Binance"]
        pub["Public market data"]
        priv["Trading API and user stream"]
        zip["Bulk history files"]
    end
    tg["Telegram"]
    hb["External heartbeat monitor"]

    zip --> pq --> bt
    pub --> bot
    bot <--> priv
    bot <--> db
    latch --> bot
    bot <--> tg
    tg <--> owner
    bot --> hb
    hb --> owner
    owner --> kill
    kill --> latch
    kill --> priv
```

In Paper mode the bot uses only public market data. The trading API is replaced by a local simulator.

---

## 3. Processes and storage

| Process | Runs | Purpose |
|---|---|---|
| `bot` | Continuously | Paper, Demo, Testnet or Live. One asyncio process. |
| `backtest` CLI | On demand | One backtest and its report |
| `walkforward` CLI | On demand | Folds, holdout, go / no-go report |
| `data` CLI | On demand | Download, verify and update history |
| `tools/kill.py` | Emergency | Stop and flatten without the bot or the database |

| Storage | Contents |
|---|---|
| Parquet, `data/candles/` | 1m, 4h and 1d history for research |
| Parquet, `data/quotes/` | Bid/ask recorded in paper trading, for slippage calibration |
| SQLite, `state/{mode}.db` | Orders, fills, positions, decisions, risk state |
| SQLite, `state/research.db` | Backtest runs, trials and results |
| `state/{mode}.latch` | Kill latch written by the kill script |

Only the bot process writes to its own mode database.

---

## 4. Layers and dependency rules

```mermaid
flowchart TB
    app["app: CLI, live runner, backtest runner"]
    subgraph io["I/O layer: async, talks to the outside"]
        feed["data feeds"]
        exec["execution: OrderManager, Watchdog, Reconciler"]
        brokers["brokers"]
        exch["exchange adapter"]
        store["persistence"]
        ops["alerts and health"]
    end
    subgraph core["Decision layer: sync, no I/O"]
        tc["TradingCore"]
        strat["strategy"]
        ind["indicators"]
        size["sizer"]
        risk["RiskManager"]
        port["portfolio"]
    end
    types["core types, money, clock"]

    app --> io
    app --> core
    exec --> brokers --> exch
    tc --> strat --> ind
    tc --> size
    tc --> risk
    tc --> port
    io --> types
    core --> types
```

**Rules, enforced by an import check in CI:**

1. The decision layer never imports the I/O layer, `httpx`, `websockets`, `sqlalchemy` or `asyncio`.
2. The decision layer never reads the system clock. Time is passed in.
3. Strategies import only `core` and `indicators`.
4. Only `exchange/` contains Binance URLs, parameter names or error codes.
5. Only `execution/` calls broker methods in live modes.

### What each component does

| Component | Responsibility | Must not |
|---|---|---|
| `TradingCore` | Runs one decision cycle and returns actions | Send orders |
| `Strategy` | Turns closed candles into BUY, SELL or HOLD | Know the account size |
| `Sizer` | Turns a BUY into a quantity, or a rejection | Round up |
| `RiskManager` | Applies the gate table, limits and trading state | Do I/O |
| `Portfolio` | Tracks cash, positions, equity and drawdown | Talk to Binance |
| `OrderManager` | Carries out actions, owns order state and locks | Decide what to trade |
| `Watchdog` | Checks every position has an active OCO | Act on a locked symbol |
| `Reconciler` | Compares local state with Binance | Touch orders that are not the bot's |
| `Broker` | Places and queries orders for one mode | Contain risk logic |

---

## 5. Folder structure

```text
tradebot/
├── instruction.md
├── architecture.md
├── pyproject.toml
├── uv.lock
├── config/
│   ├── base.yaml
│   ├── backtest.yaml
│   ├── paper.yaml
│   ├── demo.yaml
│   ├── testnet.yaml
│   └── live.yaml
├── src/tradebot/
│   ├── core/
│   │   ├── types.py           # Bar, Signal, Action, Fill
│   │   ├── enums.py           # Mode, TradingState, OrderState, PositionState
│   │   ├── money.py           # Decimal rounding helpers
│   │   ├── clock.py           # SystemClock, SimClock
│   │   ├── ids.py             # signal and client order IDs
│   │   └── trading_core.py    # shared decision cycle
│   ├── config/settings.py     # typed config and validation
│   ├── data/
│   │   ├── bulk_loader.py     # zip, checksum, timestamp unit
│   │   ├── rest_klines.py     # gap filling
│   │   ├── candle_store.py    # Parquet read and write
│   │   ├── quality.py         # gaps, duplicates, outliers
│   │   ├── bar_window.py      # recent closed bars in memory
│   │   ├── bar_aligner.py     # groups bars by close time
│   │   ├── live_feed.py       # WebSocket streams
│   │   └── replay_feed.py     # historical replay
│   ├── indicators/ta.py       # SMA, ATR, channels, warm-up
│   ├── strategies/
│   │   ├── base.py
│   │   └── donchian_breakout.py
│   ├── portfolio/portfolio.py
│   ├── risk/
│   │   ├── sizer.py
│   │   ├── manager.py
│   │   ├── gates.py           # gate table per order type
│   │   └── limits.py          # loss, drawdown, streak, rate
│   ├── execution/
│   │   ├── order_manager.py
│   │   ├── entry_flow.py      # OPOCO and partial fills
│   │   ├── exit_flow.py       # cancel OCO, then sell
│   │   ├── unknown_flow.py    # uncertain results
│   │   ├── state_machine.py
│   │   ├── locks.py           # one lock per symbol
│   │   ├── watchdog.py
│   │   └── reconciler.py
│   ├── brokers/
│   │   ├── base.py
│   │   ├── backtest_broker.py
│   │   ├── paper_broker.py
│   │   └── binance_broker.py
│   ├── exchange/
│   │   ├── environments.py    # URLs per mode
│   │   ├── rest.py
│   │   ├── user_stream.py
│   │   ├── filters.py
│   │   ├── rate_limiter.py
│   │   ├── errors.py
│   │   └── time_sync.py
│   ├── backtest/
│   │   ├── fills.py
│   │   ├── metrics.py
│   │   ├── walk_forward.py
│   │   ├── monte_carlo.py
│   │   └── report.py
│   ├── persistence/
│   │   ├── models.py
│   │   ├── repositories.py
│   │   └── migrations/
│   ├── ops/
│   │   ├── logging.py         # JSON logs and redaction
│   │   ├── alerts.py
│   │   ├── telegram.py
│   │   └── health.py
│   └── app/
│       ├── cli.py
│       ├── live_runner.py
│       └── backtest_runner.py
├── tools/kill.py              # standalone, does not import tradebot
├── tests/
│   ├── unit/
│   ├── property/
│   ├── golden/
│   ├── lookahead/
│   ├── fault_injection/
│   └── integration/
├── docker/
│   ├── Dockerfile
│   └── compose.yaml
└── docs/
    ├── adr/
    └── runbooks/
```

`data/`, `state/`, `secrets/` and `.env` are git-ignored.

---

## 6. Core data types

```python
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class Mode(str, Enum):
    BACKTEST = "BACKTEST"
    PAPER = "PAPER"
    DEMO = "DEMO"
    TESTNET = "TESTNET"
    LIVE = "LIVE"


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class SignalAction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


class ActionKind(str, Enum):
    ENTRY = "ENTRY"
    EXIT = "EXIT"
    PROTECT = "PROTECT"
    CANCEL = "CANCEL"
    EMERGENCY_EXIT = "EMERGENCY_EXIT"


class TradingState(str, Enum):
    ACTIVE = "ACTIVE"
    REDUCE_ONLY = "REDUCE_ONLY"
    HALTED = "HALTED"


@dataclass(frozen=True, slots=True)
class Bar:
    symbol: str
    timeframe: str
    open_time: int          # UTC milliseconds
    close_time: int         # open_time + interval; visible only from here
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    gap_before: bool = False


@dataclass(frozen=True, slots=True)
class Signal:
    signal_id: str
    symbol: str
    close_time: int
    action: SignalAction
    reason_code: str
    entry_ref: Decimal | None = None     # limit price, required for BUY
    stop: Decimal | None = None          # required for BUY
    take_profit: Decimal | None = None   # required for BUY


@dataclass(frozen=True, slots=True)
class Action:
    kind: ActionKind
    symbol: str
    signal_id: str
    reason: str
    qty: Decimal | None = None
    limit_price: Decimal | None = None
    stop: Decimal | None = None
    take_profit: Decimal | None = None
    risk_amount: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Fill:
    trade_id: int
    client_order_id: str
    symbol: str
    side: Side
    price: Decimal
    qty: Decimal
    fee: Decimal
    fee_asset: str
    is_maker: bool
    time_ms: int
```

**Conventions:** times are UTC milliseconds, money is `Decimal`, and types are immutable. `Bar.close_time` is calculated as `open_time + interval`. Binance's own close-time field is 1 ms earlier.

---

## 7. Interfaces

```python
from collections.abc import AsyncIterator, Sequence
from decimal import Decimal
from typing import Protocol


class Strategy(Protocol):
    name: str
    version: str

    def warmup(self) -> dict[str, int]: ...
    def on_bar(self, ctx: "BarContext") -> "Signal": ...


class RiskManager(Protocol):
    def check(self, action: "Action", view: "AccountView") -> "Verdict": ...
    def on_minute(self, view: "AccountView", now_ms: int) -> "list[RiskAction]": ...
    def on_fill(self, fill: "Fill", view: "AccountView") -> "list[RiskAction]": ...
    def trip(self, level: int, reason: str, by: str) -> "list[RiskAction]": ...


class TradingCore(Protocol):
    def on_bar_group(
        self, bars: "Sequence[Bar]", view: "AccountView"
    ) -> "list[Action]": ...


class DataFeed(Protocol):
    def bar_groups(self) -> "AsyncIterator[Sequence[Bar]]": ...


class Broker(Protocol):
    async def place_entry(self, plan: "EntryPlan") -> "OrderAck": ...
    async def place_protection(self, plan: "ProtectionPlan") -> "OrderAck": ...
    async def market_sell(
        self, symbol: str, qty: Decimal, client_id: str
    ) -> "OrderAck": ...
    async def cancel(self, symbol: str, client_id: str) -> "CancelResult": ...
    async def query(self, symbol: str, client_id: str) -> "OrderSnapshot | None": ...
    async def account(self) -> "AccountSnapshot": ...
    def events(self) -> "AsyncIterator[BrokerEvent]": ...
```

### How modes share code

| Part | Backtest | Paper | Demo, Testnet, Live |
|---|---|---|---|
| `TradingCore`, strategy, sizer, risk, portfolio | Same | Same | Same |
| Feed | `ReplayFeed` | `LiveFeed` | `LiveFeed` |
| Order handling | `BacktestBroker`, synchronous | `OrderManager` | `OrderManager` |
| Broker | Fill simulator | `PaperBroker` | `BinanceBroker` |
| Watchdog and reconciler | No | Yes | Yes |

`BacktestBroker` is driven directly by the backtest runner through a simpler synchronous interface. It does not test order handling, so `OrderManager` must be proven by the fault-injection tests, Paper, Testnet and Demo.

---

## 8. Live runtime and concurrency

One asyncio event loop runs these tasks:

| Task | Trigger | Job |
|---|---|---|
| `market_stream` | WebSocket | Receives candles, quotes and trades |
| `bar_aligner` | Closed candle | Emits complete bar groups |
| `decision_loop` | Bar group | Runs `TradingCore`, queues actions |
| `order_worker` | Action queue, one per symbol | Runs entry and exit flows |
| `user_stream` | WebSocket | Receives order and balance events |
| `minute_check` | Closed 1m candle | Loss limits and equity snapshot |
| `watchdog` | 30 s [D] | Checks protection |
| `reconciler` | 60 s [D] | Compares state with Binance |
| `telegram` | Messages | Alerts and owner commands |
| `heartbeat` | 60 s [D] | Pings the external monitor |

### Rules

1. **One lock per symbol.** Entry, exit, protection changes and reconciliation repairs must hold it.
2. **Never wait on the user stream while blocking it.** The `user_stream` task only stores events and wakes waiting flows.
3. **Kill commands skip the queue.** They set the state first, then act.
4. **Re-check at the last moment.** `OrderManager` checks the trading state and the latch file again just before sending an ENTRY.
5. **If a critical task crashes,** the bot moves to REDUCE_ONLY, sends a CRITICAL alert and restarts the task. If it crashes 3 times in 10 minutes [D], the bot halts.
6. **CPU work stays short.** Backtests never run inside the bot process.

### Bar alignment

At 00:00 UTC the 4h and 1d candles close together, but their messages arrive separately, in any order.

1. The aligner waits until every expected candle for that close time has arrived.
2. After 5 s [D], it requests missing candles through REST.
3. If a candle is still missing after 30 s [D], that symbol returns HOLD with `DATA_GAP`. The other symbol continues.
4. A group is processed once. Late or repeated candles never trigger a second decision.

---

## 9. Main workflows

### 9.1 One decision cycle

```mermaid
flowchart TB
    a["Bar group closed"] --> b["Update bar windows and indicators"]
    b --> c["Strategy returns a signal"]
    c --> d["Save the decision, including HOLD"]
    d --> e{"Signal"}
    e -- "HOLD" --> z["Finish"]
    e -- "SELL, in position" --> x["EXIT action"]
    e -- "BUY, flat" --> s["Sizer"]
    s -- "too small or too costly" --> r["Save the rejection"]
    s -- "quantity" --> g["RiskManager gates"]
    x --> g
    g -- "rejected" --> r
    g -- "approved" --> q["Queue the action"]
    r --> z
    q --> z
```

### 9.2 Entry with protection

```mermaid
sequenceDiagram
    participant C as TradingCore
    participant O as OrderManager
    participant D as Database
    participant B as Binance
    C->>O: ENTRY action
    O->>O: Take symbol lock, re-check state
    O->>D: Save orders as SUBMITTING
    O->>B: Place OPOCO
    alt Filled within 10 s
        B-->>O: Entry filled, OCO active
        O->>D: Position OPEN
    else Partly filled or not filled
        O->>B: Cancel order list
        O->>B: Read fills and balance
        alt Some quantity filled
            O->>B: Place OCO for net quantity
            O->>D: Position OPEN
        else Nothing filled
            O->>D: Drop signal
        end
    else No clear answer
        O->>D: Mark UNKNOWN, start unknown flow
    end
    O->>O: Release symbol lock
```

If the filled quantity is below the minimum order value, it is recorded as dust and an alert is sent.

### 9.3 Exit on a signal

```mermaid
sequenceDiagram
    participant C as TradingCore
    participant O as OrderManager
    participant D as Database
    participant B as Binance
    C->>O: EXIT action
    O->>O: Take symbol lock
    O->>D: Position EXITING
    O->>B: Cancel OCO
    alt Stop or target already filled
        O->>B: Query result
        O->>D: Position CLOSED
    else OCO cancelled
        O->>B: Read free balance
        O->>D: Save sell order as SUBMITTING
        O->>B: Market sell
        alt Sold
            B-->>O: Filled
            O->>D: Position CLOSED
        else Definitely failed
            O->>B: Restore OCO
            O->>D: Position OPEN, CRITICAL alert
        else No clear answer
            O->>D: Mark UNKNOWN, start unknown flow
        end
    end
    O->>O: Release symbol lock
```

### 9.4 Uncertain order result

```mermaid
flowchart TB
    a["Timeout, 5xx, -1006 or -1007"] --> b["Mark order UNKNOWN, block symbol"]
    b --> c["Query by client ID for up to 30 s"]
    c --> d{"Found?"}
    d -- "Yes" --> e["Adopt it and confirm protection"]
    d -- "No" --> f{"Order type"}
    f -- "Entry" --> g["Try to cancel, compare balance and trades"]
    g --> h["Mark ABANDONED, never resubmit"]
    h --> i["Unblock after two clean reconciliations"]
    f -- "Exit" --> j{"Coins still there and no open sell?"}
    j -- "Yes" --> k["Retry with a new attempt number"]
    j -- "No" --> l["Reconcile and record the close"]
```

### 9.5 Startup

```mermaid
flowchart TB
    a["Load and validate config"] --> b["Check mode, key and URL match"]
    b --> c["Get the single-instance lease"]
    c --> d["Load risk state, latch and open positions"]
    d --> e["Sync time, load exchange filters"]
    e --> f["Connect the user stream"]
    f --> g["Reconcile orders, fills and balances"]
    g --> h["Finish interrupted entries and exits"]
    h --> i["Check every position is protected"]
    i --> j["Load warm-up candles, connect market streams"]
    j --> k{"Latch set or mismatch?"}
    k -- "Yes" --> l["Stay HALTED or REDUCE_ONLY, alert"]
    k -- "No" --> m["ACTIVE"]
```

The user stream connects **before** reconciliation, so fills that happen during the check are not missed. Any failure up to the time sync stops the program with a clear message. A deployment sets the kill latch first, so the new version starts HALTED until the owner sends `/reset CONFIRM`. A restart after a crash resumes by itself only if every check passes.

### 9.6 Kill

```mermaid
flowchart LR
    subgraph normal["Bot is responding"]
        t["Telegram, CLI or automatic limit"] --> p["Save latch"] --> s["Set state"] --> o["OrderManager acts"]
    end
    subgraph hung["Bot is frozen"]
        k["tools/kill.py"] --> l["Write latch file"] --> c["Stop bot container"] --> b["Cancel or flatten on Binance"]
    end
```

### 9.7 Backtest and walk-forward

```mermaid
flowchart LR
    pq[("Parquet")] --> rf["ReplayFeed"] --> br["BacktestRunner"]
    br <--> tc["TradingCore"]
    br <--> bb["BacktestBroker"]
    br --> m["Metrics and report"]
    m --> wf["Walk-forward folds"]
    wf --> hold["Single holdout run"]
    hold --> gate{"Go or no-go"}
```

---

## 10. State machines

### Order

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> SUBMITTING
    SUBMITTING --> WAITING: pending OCO leg
    SUBMITTING --> OPEN
    SUBMITTING --> FILLED
    SUBMITTING --> REJECTED
    SUBMITTING --> UNKNOWN
    WAITING --> OPEN: entry fully filled
    WAITING --> CANCELED
    OPEN --> PARTIAL
    OPEN --> FILLED
    OPEN --> CANCELED
    OPEN --> EXPIRED
    PARTIAL --> FILLED
    PARTIAL --> CANCELED
    PARTIAL --> EXPIRED
    UNKNOWN --> WAITING: found
    UNKNOWN --> OPEN: found
    UNKNOWN --> PARTIAL: found
    UNKNOWN --> FILLED: found
    UNKNOWN --> CANCELED: found
    UNKNOWN --> REJECTED: found
    UNKNOWN --> EXPIRED: found
    UNKNOWN --> ABANDONED: not found
    ABANDONED --> UNKNOWN: appears later
```

Events may arrive late, twice or out of order. Ignore an event that would move an order backwards, and use a REST query when unsure. If local state conflicts with Binance, Binance is right.

### Position

```mermaid
stateDiagram-v2
    [*] --> ENTERING
    ENTERING --> OPEN: filled and protected
    ENTERING --> UNPROTECTED: filled, no active OCO
    ENTERING --> CLOSED: nothing filled
    UNPROTECTED --> OPEN: OCO placed
    UNPROTECTED --> EXITING: protection failed twice
    OPEN --> UNPROTECTED: OCO missing
    OPEN --> EXITING: exit signal or flatten
    OPEN --> CLOSED: stop or target filled
    EXITING --> CLOSED: sold
    EXITING --> UNPROTECTED: sell failed
```

### Trading state

```mermaid
stateDiagram-v2
    [*] --> HALTED: boot
    HALTED --> ACTIVE: checks pass and no latch
    HALTED --> REDUCE_ONLY: mismatch or active lock
    ACTIVE --> REDUCE_ONLY: loss limit, mismatch or L1
    ACTIVE --> HALTED: drawdown, L2 or L3
    REDUCE_ONLY --> ACTIVE: cause cleared and acknowledged
    REDUCE_ONLY --> HALTED: drawdown, L2 or L3
```

If several locks are active, the strictest one applies.

---

## 11. Database

Decimals are stored as `TEXT` to keep them exact. Times are UTC milliseconds.

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;

CREATE TABLE runs (
    run_id        TEXT PRIMARY KEY,
    mode          TEXT NOT NULL,
    started_ms    INTEGER NOT NULL,
    git_sha       TEXT NOT NULL,
    config_hash   TEXT NOT NULL,
    dataset_hash  TEXT
);

CREATE TABLE decisions (
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    signal_id     TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    close_time    INTEGER NOT NULL,
    action        TEXT NOT NULL,
    reason_code   TEXT NOT NULL,
    features_json TEXT NOT NULL,
    PRIMARY KEY (run_id, symbol, close_time)
);

CREATE TABLE risk_checks (
    id            INTEGER PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    signal_id     TEXT NOT NULL,
    kind          TEXT NOT NULL,
    approved      INTEGER NOT NULL,
    reject_code   TEXT,
    qty           TEXT,
    effective_risk_pct TEXT,
    checks_json   TEXT NOT NULL,
    ts_ms         INTEGER NOT NULL
);

CREATE TABLE positions (
    position_id   INTEGER PRIMARY KEY,
    symbol        TEXT NOT NULL,
    signal_id     TEXT NOT NULL UNIQUE,
    state         TEXT NOT NULL,
    qty           TEXT NOT NULL DEFAULT '0',
    entry_price   TEXT,
    stop          TEXT NOT NULL,
    take_profit   TEXT NOT NULL,
    opened_ms     INTEGER,
    closed_ms     INTEGER,
    exit_price    TEXT,
    exit_reason   TEXT,
    net_pnl       TEXT,
    r_multiple    TEXT
);

CREATE UNIQUE INDEX one_active_position_per_symbol
    ON positions(symbol) WHERE state <> 'CLOSED';

CREATE TABLE orders (
    client_order_id   TEXT PRIMARY KEY,
    position_id       INTEGER REFERENCES positions(position_id),
    exchange_order_id INTEGER,
    order_list_id     INTEGER,
    symbol            TEXT NOT NULL,
    kind              TEXT NOT NULL,
    leg               TEXT NOT NULL,
    attempt           INTEGER NOT NULL,
    side              TEXT NOT NULL,
    order_type        TEXT NOT NULL,
    qty               TEXT,
    price             TEXT,
    stop_price        TEXT,
    state             TEXT NOT NULL,
    created_ms        INTEGER NOT NULL,
    updated_ms        INTEGER NOT NULL
);

CREATE INDEX orders_by_state ON orders(state);

CREATE TABLE order_events (
    id              INTEGER PRIMARY KEY,
    client_order_id TEXT NOT NULL REFERENCES orders(client_order_id),
    from_state      TEXT,
    to_state        TEXT NOT NULL,
    source          TEXT NOT NULL,
    raw_json        TEXT,
    ts_ms           INTEGER NOT NULL
);

CREATE TABLE fills (
    symbol          TEXT NOT NULL,
    trade_id        INTEGER NOT NULL,
    client_order_id TEXT NOT NULL REFERENCES orders(client_order_id),
    side            TEXT NOT NULL,
    price           TEXT NOT NULL,
    qty             TEXT NOT NULL,
    fee             TEXT NOT NULL,
    fee_asset       TEXT NOT NULL,
    is_maker        INTEGER NOT NULL,
    ts_ms           INTEGER NOT NULL,
    PRIMARY KEY (symbol, trade_id)
);

CREATE TABLE equity (
    ts_ms         INTEGER PRIMARY KEY,
    cash          TEXT NOT NULL,
    equity        TEXT NOT NULL,
    high_water    TEXT NOT NULL,
    day_start     TEXT NOT NULL,
    week_start    TEXT NOT NULL
);

CREATE TABLE risk_state (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    trading_state TEXT NOT NULL,
    kill_level    INTEGER NOT NULL DEFAULT 0,
    locks_json    TEXT NOT NULL,
    updated_ms    INTEGER NOT NULL
);

CREATE TABLE risk_events (
    id            INTEGER PRIMARY KEY,
    event         TEXT NOT NULL,
    reason        TEXT NOT NULL,
    triggered_by  TEXT NOT NULL,
    ts_ms         INTEGER NOT NULL
);

CREATE TABLE exchange_filters (
    symbol        TEXT NOT NULL,
    snapshot_ms   INTEGER NOT NULL,
    raw_json      TEXT NOT NULL,
    PRIMARY KEY (symbol, snapshot_ms)
);

CREATE TABLE instance_lease (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    holder        TEXT NOT NULL,
    heartbeat_ms  INTEGER NOT NULL
);
```

`research.db` also holds `backtest_runs`, `backtest_trades`, `wf_folds` and `wf_trials`. Every trial is kept, including failures.

**Transaction rules**
- Commit the order row **before** the network call.
- Save a fill, the order state and the position change in **one** transaction.
- Fills are unique by `(symbol, trade_id)`, so a repeated event has no effect.
- The database itself blocks two active positions on one symbol.

---

## 12. Configuration and modes

`base.yaml` holds shared values. Each mode file overrides only what differs. Unknown keys and out-of-range values stop startup.

```yaml
symbols: [BTCUSDT, ETHUSDT]

strategy:
  name: donchian_breakout
  entry_timeframe: 4h
  trend_timeframe: 1d
  trend_sma: 200
  entry_lookback: 20
  exit_lookback: 10
  atr_period: 20
  stop_atr: "2.0"
  take_profit_r: "3.0"
  entry_buffer: "0.002"

costs:
  taker_fee: "0.001"
  round_trip_slippage: "0.0005"
  max_cost_in_r: "0.10"

risk:
  risk_pct: "0.01"
  max_position_pct: "0.20"
  max_exposure_pct: "0.40"
  max_open_positions: 2
  daily_loss_pct: "0.02"
  weekly_loss_pct: "0.05"
  max_drawdown_pct: "0.15"
  max_losing_streak: null      # set from the Phase 4 simulation
  max_orders_per_minute: 10
  max_orders_per_day: 100

execution:
  entry_timeout_s: 10
  exit_timeout_s: 15
  unknown_query_s: 30
  watchdog_interval_s: 30
  reconcile_interval_s: 60
```

Paper, Demo, Testnet and Live refuse to start while `max_losing_streak` is null.

| | Backtest | Paper | Demo / Testnet | Live |
|---|---|---|---|---|
| Market data | Parquet | Mainnet, live | That environment | Mainnet, live |
| API key | None | None | Its own key | Live key |
| Orders | Simulated | Simulated | Real API, test money | Real |
| Loss-lock acknowledgement | Automatic | Manual | Manual | Manual |
| Extra start check | None | None | None | See below |

**Live starts only if** the `--live` flag is given, a confirmation phrase is typed, `max_live_capital` is set, and the go-live checklist is complete. The bot also refuses any mode, key and URL combination that does not match.

---

## 13. Exchange adapter

| Module | Job |
|---|---|
| `environments.py` | The only place with URLs. Maps each mode to its hosts. |
| `rest.py` | Signed requests through the official SDK |
| `user_stream.py` | Ed25519 logon, account event subscription, reconnect |
| `filters.py` | Tick, step and notional rules; refreshed hourly [D] |
| `rate_limiter.py` | Reads limits from `exchangeInfo`; reserves capacity for exits and cancels |
| `time_sync.py` | Tracks the clock offset |
| `errors.py` | Converts Binance errors into the groups below |

| Error group | Examples | Response |
|---|---|---|
| Unknown result | Timeout, 5xx, -1006, -1007 | Unknown flow (9.4) |
| Temporary | 429, -1003 | Wait as instructed, then retry |
| Clock | -1021 | Resync, retry once |
| Permanent | -1013, -1111, -2010, -2015 | Do not retry; alert |
| Already gone | -2011 on cancel | Query the order |
| Banned | 418 | Halt and alert |

**User stream reconnect:** reconnect, subscribe, then reconcile through REST. Events can be lost while disconnected, so new entries stay blocked until reconciliation passes.

---

## 14. Failure handling

| Failure | Detected by | Response | Position safe because |
|---|---|---|---|
| Market stream drops | No data within the limit | Block entries, reconnect, backfill | OCO is on Binance |
| User stream drops | Disconnect or missed ping | Block entries, reconnect, reconcile | OCO is on Binance |
| Bot crashes | Heartbeat, Docker restart | Startup recovery (9.5) | OCO is on Binance |
| Crash in the middle of an exit | `EXITING` in the database | Finish the sale or restore the OCO | Recovery runs before trading. **There is a short unprotected gap.** |
| Bot freezes | Heartbeat stops | Owner runs the kill script | OCO is on Binance |
| OCO missing | Watchdog | Re-place; exit after two failures | Emergency exit |
| Database write fails | Exception | Send no new entries, alert, halt | OCO is on Binance |
| VPS lost | Heartbeat stops | Owner uses the Binance app | OCO is on Binance |
| Binance outage | Request errors | Halt entries, keep reconciling | **Not guaranteed.** Stops may not run during an outage. |
| Price gaps through the stop | Fill price | Record the slippage | **Loss can exceed the planned risk.** |

Docker restarts the bot after a crash. A frozen process is not a crash, so Docker's health check alone does not restart it. The external heartbeat is what alerts the owner.

---

## 15. Alerts, logs and health

| Level | Examples |
|---|---|
| INFO | Position opened or closed, daily summary |
| WARN | Rejected entry, reconnect, 50% and 80% of the daily limit |
| CRITICAL | Unprotected position, kill, mismatch, unknown order, ban, restart |

- Repeated identical alerts are grouped for 10 minutes [D]. The first CRITICAL alert is always sent immediately.
- A failed alert never blocks trading or an exit.
- Logs are JSON with `ts`, `level`, `mode`, `run_id`, `symbol`, `event`, `signal_id` and `client_order_id`.
- Keys, signatures and tokens are removed before writing.

| Telegram command | Effect |
|---|---|
| `/status`, `/positions`, `/pnl` | Read only |
| `/pause` | L1 |
| `/kill` | L2 |
| `/flatten CONFIRM` | L3 |
| `/ack` | Acknowledge a daily or weekly lock |
| `/reset CONFIRM` | Clear a pause, kill latch or latch file after a clean reconciliation |

Commands are accepted only from the owner's user ID, and every one is logged.

---

## 16. Security

| Asset | Protection |
|---|---|
| Bot API key | Ed25519, read and spot trading only, withdrawals off, IP-whitelisted |
| Kill script key | A separate key with the same limits |
| Key files | Encrypted; the master key is supplied as a Docker secret |
| Funds | Dedicated sub-account and `max_live_capital` |
| VPS | SSH keys only, firewall, automatic security updates, no public ports |
| Container | Non-root user, read-only filesystem except `data/` and `state/` |
| Code | Pinned dependencies, secret scan and vulnerability scan in CI |

In Live mode the bot checks its key permissions at startup and refuses to run if withdrawals are enabled.

Encryption does not protect against someone who controls the running server. The withdrawal block, IP whitelist and sub-account limit that damage.

---

## 17. Deployment

```yaml
services:
  bot:
    image: tradebot:${GIT_SHA}
    command: ["tradebot", "run", "--mode", "paper"]
    restart: unless-stopped
    init: true
    read_only: true
    tmpfs: [/tmp]
    stop_grace_period: 60s
    volumes:
      - ./data:/app/data
      - ./state:/app/state
      - ./config:/app/config:ro
    secrets: [master_key, telegram_token]
    healthcheck:
      test: ["CMD", "tradebot", "health"]
      interval: 30s
      timeout: 5s
      retries: 3

secrets:
  master_key:
    file: ./secrets/master_key
  telegram_token:
    file: ./secrets/telegram_token
```

- **Host:** Linux VPS with a static IP and time sync. No open ports are needed, because Telegram uses outgoing polling.
- **Kill script:** installed on the VPS host, outside the container.
- **Safe shutdown:** stop new entries, finish any running exit, keep OCOs active, then close.
- **Deploy:** set the latch, stop, back up the database, start HALTED, reconcile, owner sends `/reset CONFIRM`.
- **Backup:** daily SQLite online backup, copied off the server. Do not copy the live `.db` file directly.

---

## 18. Where each part is tested and built

| Part | Main tests | Phase |
|---|---|---|
| Config, types, database | Unit | 0 |
| Data and indicators | Unit, golden | 1 |
| Strategy, core, backtester | Lookahead, golden | 2 |
| Sizer and RiskManager | Unit, property | 3 |
| Walk-forward | Reproducibility | 4, **go / no-go** |
| Execution, adapter, kill script | Fault injection, Testnet, Demo | 5 |
| Live feed, PaperBroker, Telegram | Integration, 72-hour run | 6 |
| Live mode | Owner checklist | 7 |

Do not build `execution/`, `exchange/` or `ops/telegram.py` before Phase 4 passes.

---

## 19. Key decisions

| Decision | Reason | Cost |
|---|---|---|
| One process | Simple state and fewer failure points | A freeze stops everything, so the kill script is separate |
| SQLite | One writer, no server to run | Move to PostgreSQL if several writers are needed |
| Decision layer without I/O | Same decisions in every mode, easy to test | More types to pass around |
| Limit entry through OPOCO | Protection is attached to the entry | Some entries will not fill |
| Stops on Binance | Work while the bot is down | Must be cancelled before a signal exit |
| Never resubmit an uncertain entry | A missed trade is cheaper than a double position | Some trades are missed |
| No web dashboard in v1 | Smaller system | Telegram and reports only |

Record any change to these decisions in `docs/adr/`.

---

This architecture reduces technical risk. It does not make a strategy profitable, and it is not financial advice.
