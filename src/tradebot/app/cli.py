"""Command line: data, backtest and walkforward."""

import argparse
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from tradebot.app import data_update, research_runner
from tradebot.app.research_runner import Paths
from tradebot.config.settings import load_settings
from tradebot.core.clock import INTERVAL_MS, to_datetime, to_ms
from tradebot.core.enums import Mode
from tradebot.ops import logging as json_logging


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    json_logging.configure(context={"mode": Mode.BACKTEST.value})
    root: Path = args.root
    paths = Paths(root / "data" / "candles", root / "state", root / "reports")
    try:
        settings = load_settings(root / "config", Mode.BACKTEST)
        if args.command == "data":
            intervals = args.interval or list(INTERVAL_MS)
            if args.action == "verify":
                problems = data_update.verify(settings, paths.data, intervals)
                print("\n".join(problems) or "All stored candles match the manifest.")
                return int(bool(problems))
            for r in data_update.update(settings, paths.data, intervals):
                print(
                    f"{r.symbol} {r.interval}: {r.rows:,} candles, "
                    f"{to_datetime(r.first_ms):%Y-%m-%d} to {to_datetime(r.last_ms):%Y-%m-%d}, "
                    f"{len(r.gaps)} gaps ({r.missing:,} candles), {r.outliers} outliers"
                )
        elif args.command == "backtest":
            path = research_runner.backtest(settings, paths, args.start, args.end)
            print(path.read_text(encoding="utf-8"))
        else:
            path, passed = research_runner.run_walk_forward(settings, paths)
            print(path.read_text(encoding="utf-8"))
            print(f"Report: {path}")
            return 0 if passed else 2  # 2 means NO-GO, not a program error
    except (ValueError, RuntimeError, OSError) as error:
        logging.getLogger(__name__).error("%s: %s", type(error).__name__, error)
        return 1
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tradebot",
        description="Research tools (Phases 0 to 4). Trading modes are not built yet.",
    )
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="project folder")
    commands = parser.add_subparsers(dest="command", required=True)

    data = commands.add_parser("data", help="download or verify candle history")
    data.add_argument("action", choices=["update", "verify"])
    data.add_argument("--interval", action="append", choices=list(INTERVAL_MS))

    backtest = commands.add_parser("backtest", help="one backtest with the configured parameters")
    backtest.add_argument("--start", type=_date, help="UTC date, YYYY-MM-DD")
    backtest.add_argument("--end", type=_date, help="UTC date, YYYY-MM-DD")

    commands.add_parser("walkforward", help="folds, gates, holdout and go / no-go report")
    return parser


def _date(text: str) -> int:
    return to_ms(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC))


if __name__ == "__main__":
    sys.exit(main())
