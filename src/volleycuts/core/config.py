"""Validated, non-secret application configuration."""

import os
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class Settings:
    name: str
    version: str
    environment: str
    host: str
    port: int
    data_dir: Path
    log_dir: Path
    log_level: str


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    values = os.environ if env is None else env
    name = values.get("VOLLEYCUTS_NAME", "VolleyCuts").strip()
    environment = values.get("VOLLEYCUTS_ENVIRONMENT", "development")
    host = values.get("VOLLEYCUTS_HOST", "127.0.0.1")
    level = values.get("VOLLEYCUTS_LOG_LEVEL", "INFO").upper()
    try:
        port = int(values.get("VOLLEYCUTS_PORT", "8000"))
    except ValueError as exc:
        raise ValueError("Invalid API port") from exc
    data_dir = values.get("VOLLEYCUTS_DATA_DIR", "data").strip()
    log_dir = values.get("VOLLEYCUTS_LOG_DIR", "logs").strip()
    if not name or not data_dir or not log_dir:
        raise ValueError("Name and directories must not be empty")
    if environment not in {"development", "test", "production"}:
        raise ValueError("Invalid environment")
    if host != "127.0.0.1":
        raise ValueError("Only 127.0.0.1 is permitted")
    if not 1 <= port <= 65535:
        raise ValueError("Invalid API port")
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError("Invalid log level")
    return Settings(
        name, version("volleycuts"), environment, host, port, Path(data_dir), Path(log_dir), level
    )
