"""SQLite bootstrap; user_version is reserved for future migrations."""

import sqlite3
from contextlib import closing
from pathlib import Path


def initialize_database(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "volleycuts.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        # Do not modify the schema or user_version until a migration exists.
        connection.execute("PRAGMA user_version").fetchone()
    return path
