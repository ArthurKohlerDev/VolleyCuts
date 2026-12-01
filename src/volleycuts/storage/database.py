"""Transactional SQLite schema initialization."""

import sqlite3
from contextlib import closing
from pathlib import Path


def initialize_database(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "volleycuts.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            # Transaction includes schema and version; existing data remains intact.
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("""CREATE TABLE IF NOT EXISTS monitor_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1), broadcaster_id TEXT NOT NULL,
                    login TEXT NOT NULL, display_name TEXT NOT NULL, profile_image_url TEXT NOT NULL,
                    canonical_url TEXT NOT NULL, game_profile TEXT NOT NULL, auto_monitor INTEGER NOT NULL
                )""")
                connection.execute("""CREATE TABLE IF NOT EXISTS stream_sessions (
                    id INTEGER PRIMARY KEY, stream_id TEXT NOT NULL, broadcaster_id TEXT NOT NULL,
                    title TEXT NOT NULL, game_name TEXT NOT NULL, twitch_started_at TEXT NOT NULL,
                    monitored_at TEXT NOT NULL, confirmed_offline_at TEXT, interruption_reason TEXT,
                    UNIQUE(stream_id, broadcaster_id)
                )""")
                connection.execute("PRAGMA user_version = 1")
    return path
