"""Typed writes to SQLite. Decimals are stored as TEXT to stay exact."""

import json
import math
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from tradebot.core.enums import ActionKind
from tradebot.core.types import Signal, Verdict
from tradebot.portfolio.portfolio import ClosedTrade
from tradebot.risk.sizer import SizeResult


@dataclass(frozen=True, slots=True)
class Run:
    run_id: str
    mode: str
    started_ms: int
    git_sha: str
    config_hash: str
    dataset_hash: str | None


class HoldoutSpentError(RuntimeError):
    pass


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def dump_json(values: Mapping[str, Any]) -> str:
    """JSON without NaN or Infinity, which SQLite and other readers reject."""

    def clean(value: Any) -> Any:
        return None if isinstance(value, float) and not math.isfinite(value) else value

    return json.dumps({key: clean(value) for key, value in values.items()}, default=str)


class RunRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def add(self, run: Run) -> None:
        self._db.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?)",
            (run.run_id, run.mode, run.started_ms, run.git_sha, run.config_hash, run.dataset_hash),
        )


class SqliteDecisionRecorder:
    """Buffers decisions and risk checks. Call `flush` when the run ends."""

    def __init__(self, connection: sqlite3.Connection, run_id: str) -> None:
        self._db = connection
        self._run_id = run_id
        self._decisions: list[tuple[object, ...]] = []
        self._checks: list[tuple[object, ...]] = []

    def decision(self, signal: Signal) -> None:
        self._decisions.append(
            (
                self._run_id,
                signal.signal_id,
                signal.symbol,
                signal.close_time,
                signal.action.value,
                signal.reason_code,
                dump_json(signal.features),
            )
        )

    def risk_check(
        self,
        signal: Signal,
        kind: ActionKind,
        now_ms: int,
        size: SizeResult | None,
        verdict: Verdict,
    ) -> None:
        details: dict[str, object] = {**verdict.checks, "warnings": list(verdict.warnings)}
        if size:
            details["binding_limit"] = size.binding_limit
        sized = size is not None and size.reject_code is None
        self._checks.append(
            (
                self._run_id,
                signal.signal_id,
                kind.value,
                int(verdict.approved),
                verdict.reject_code,
                str(size.qty) if size and sized else None,
                str(size.effective_risk_pct) if size and sized else None,
                dump_json(details),
                now_ms,
            )
        )

    def flush(self) -> None:
        with transaction(self._db):
            self._db.executemany(
                "INSERT INTO decisions VALUES (?, ?, ?, ?, ?, ?, ?)", self._decisions
            )
            self._db.executemany(
                "INSERT INTO risk_checks (run_id, signal_id, kind, approved, reject_code, qty, "
                "effective_risk_pct, checks_json, ts_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                self._checks,
            )
        self._decisions.clear()
        self._checks.clear()


class ResearchRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def add_backtest(
        self,
        run_id: str,
        label: str,
        period: tuple[int, int],
        metrics: Mapping[str, Any],
        trades: Sequence[ClosedTrade],
    ) -> None:
        with transaction(self._db):
            self._db.execute(
                "INSERT INTO backtest_runs VALUES (?, ?, ?, ?, ?)",
                (run_id, label, *period, dump_json(metrics)),
            )
            self._db.executemany(
                "INSERT INTO backtest_trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        label,
                        t.signal_id,
                        t.symbol,
                        t.opened_ms,
                        t.closed_ms,
                        *(str(v) for v in (t.qty, t.entry_price, t.exit_price)),
                        t.exit_reason,
                        str(t.net_pnl),
                        str(t.r_multiple),
                    )
                    for t in trades
                ],
            )

    def add_fold(
        self,
        run_id: str,
        fold: int,
        times: tuple[int, int, int],
        chosen: str,
        trials: Sequence[tuple[str, float, Mapping[str, Any]]],
    ) -> None:
        with transaction(self._db):
            self._db.execute(
                "INSERT INTO wf_folds VALUES (?, ?, ?, ?, ?, ?)", (run_id, fold, *times, chosen)
            )
            self._db.executemany(
                "INSERT INTO wf_trials VALUES (?, ?, ?, ?, ?)",
                [
                    (run_id, fold, params, score if math.isfinite(score) else None, dump_json(m))
                    for params, score, m in trials
                ],
            )

    def claim_holdout(self, strategy: str, run_id: str, now_ms: int) -> None:
        """Mark the holdout as used, before it runs. A second claim fails."""
        try:
            self._db.execute(
                "INSERT INTO holdout_claims VALUES (?, ?, ?)", (strategy, run_id, now_ms)
            )
        except sqlite3.IntegrityError as error:
            raise HoldoutSpentError(
                f"the holdout was already used for {strategy}; it may be used only once"
            ) from error


class RiskStateRepository:
    """Single-row snapshot of the RiskManager, so locks and the kill latch survive restarts."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def save(self, state: str, kill_level: int, snapshot: Mapping[str, Any], now_ms: int) -> None:
        self._db.execute(
            "INSERT INTO risk_state VALUES (1, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "trading_state = excluded.trading_state, kill_level = excluded.kill_level, "
            "locks_json = excluded.locks_json, updated_ms = excluded.updated_ms",
            (state, kill_level, json.dumps(snapshot), now_ms),
        )

    def load(self) -> dict[str, Any] | None:
        row = self._db.execute("SELECT locks_json FROM risk_state WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else None
