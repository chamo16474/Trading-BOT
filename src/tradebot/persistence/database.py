"""SQLite connection and forward-only migrations."""

import sqlite3
from importlib import resources
from pathlib import Path

TRADING = ("trading_0001.sql",)
RESEARCH = ("trading_0001.sql", "research_0001.sql")


def connect(path: Path, migrations: tuple[str, ...]) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, isolation_level=None)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = FULL")
    connection.execute("PRAGMA foreign_keys = ON")
    _migrate(connection, migrations)
    return connection


def _migrate(connection: sqlite3.Connection, migrations: tuple[str, ...]) -> None:
    done: int = connection.execute("PRAGMA user_version").fetchone()[0]
    if done > len(migrations):
        raise RuntimeError("the database is newer than this program")
    folder = resources.files("tradebot.persistence") / "migrations"
    for number, name in enumerate(migrations[done:], start=done + 1):
        script = (folder / name).read_text(encoding="utf-8")
        try:
            connection.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
