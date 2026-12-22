"""JSON logs with secrets removed before anything is written."""

import json
import logging
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

MASK = "[REDACTED]"
FIELDS = ("mode", "run_id", "symbol", "event", "signal_id", "client_order_id")

_SECRET_NAME = r"(?:api[_-]?key|x-mbx-apikey|secret|signature|token|password|passphrase|master_key)"
_ASSIGNMENT = re.compile(
    rf"(?i)([\"']?[\w-]*{_SECRET_NAME}[\w-]*[\"']?\s*[=:]\s*[\"']?)([^\s\"'&,}}]+)"
)
_PEM = re.compile(r"-----BEGIN [^-]+-----.*?-----END [^-]+-----", re.DOTALL)
_TELEGRAM = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}")


def redact(text: str) -> str:
    text = _PEM.sub(MASK, text)
    text = _TELEGRAM.sub(MASK, text)
    return _ASSIGNMENT.sub(rf"\1{MASK}", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "message": redact(record.getMessage()),
        }
        for name in FIELDS:
            value = getattr(record, name, None)
            if value is not None:
                entry[name] = redact(str(value))
        if record.exc_info:
            entry["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False)


def configure(level: int = logging.INFO, context: Mapping[str, str] | None = None) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    fixed = dict(context or {})

    def add_context(record: logging.LogRecord) -> bool:
        for name, value in fixed.items():
            if not hasattr(record, name):
                setattr(record, name, value)
        return True

    handler.addFilter(add_context)
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # httpx logs full URLs at INFO, which would include signatures on private requests.
    logging.getLogger("httpx").setLevel(logging.WARNING)
