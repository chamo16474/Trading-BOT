"""Results on fixed data must not change unnoticed.

After an intended change, run with UPDATE_GOLDEN=1 and review the diff of the JSON file.
"""

import json
import os
from pathlib import Path

from helpers import dataset, day, fast_strategy, settings

from tradebot.backtest.engine import run_backtest

FILE = Path(__file__).with_name("synthetic.json")


def test_golden_run() -> None:
    result = run_backtest(settings(strategy=fast_strategy()), dataset(60, 1), day(7), day(60))
    actual = {
        "final_equity": str(result.final_equity),
        "unfilled": result.entries_unfilled,
        "trades": [
            [t.symbol, t.opened_ms, t.closed_ms, t.exit_reason, str(t.qty), str(t.net_pnl)]
            for t in result.trades
        ],
    }
    if os.environ.get("UPDATE_GOLDEN"):
        FILE.write_text(json.dumps(actual, indent=1) + "\n", encoding="utf-8")
    assert actual == json.loads(FILE.read_text(encoding="utf-8"))
