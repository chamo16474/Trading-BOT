"""Identify the exact code, so a stored result can be traced back to it."""

import hashlib
import subprocess
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]


def code_version() -> str:
    """Commit hash when the tree is clean, otherwise a hash of the source files."""
    commit = _git("rev-parse", "HEAD")
    if commit and _git("status", "--porcelain", "--", str(PACKAGE)) == "":
        return commit
    sha = hashlib.sha256()
    for path in sorted(PACKAGE.rglob("*")):
        if path.suffix in {".py", ".sql"}:
            sha.update(path.relative_to(PACKAGE).as_posix().encode())
            sha.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return f"src-{sha.hexdigest()[:16]}"


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(PACKAGE), *args], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None
