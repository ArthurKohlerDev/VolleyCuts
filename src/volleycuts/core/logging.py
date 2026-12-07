"""Structured application logs with conservative redaction."""

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

# Only static, reviewed messages may reach the file. Redaction is fail-closed:
# free text, interpolation, URLs and serialized objects are never emitted.
_SAFE_MESSAGES = frozenset(
    {
        "Vision score reference reset by context",
        "Vision score reference expired",
        "Vision score reference resumed",
        "Capture window unavailable at retained boundary",
        "Capture window crosses discontinuity",
        "Score automation processing failed",
        "Application started",
        "Application stopped",
        "Database initialization failed",
        "Unexpected application error",
        "Twitch authentication response format invalid",
        "Twitch authentication communication failure",
        "Twitch authentication identity mismatch",
        "Twitch authentication request rejected",
        "Twitch authentication unexpected failure",
    }
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Exception text, stack traces, arbitrary extras and unreviewed messages can
        # contain secrets in unknown formats. Never render them into application logs.
        message = record.msg if isinstance(record.msg, str) and not record.args else None
        if message not in _SAFE_MESSAGES:
            message = "[REDACTED]"
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "module": record.name
                if record.name in {"volleycuts", "volleycuts.web"}
                else "volleycuts",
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
