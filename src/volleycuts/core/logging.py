"""Structured application logs with conservative redaction."""

import json
import logging
import re
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRET = re.compile(
    r"(?i)(token|password|senha|secret|authorization|credential)([\s:=]+)([^\s,;]+)"
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Never serialize arbitrary extras or exception text, which can contain secrets.
        message = re.sub(r"(?i)bearer\s+[^\s,;]+", "Bearer [REDACTED]", record.getMessage())
        message = _SECRET.sub(r"\1\2[REDACTED]", message)
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "module": record.name,
                "message": message,
            },
            ensure_ascii=False,
        )


def configure_logging(directory: Path, level: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("volleycuts")
    logger.setLevel(level)
    logger.propagate = False
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(
        directory / "volleycuts.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
