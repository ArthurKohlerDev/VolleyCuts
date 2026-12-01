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
            version = 1
        if version == 1:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                # Another process may have migrated while this connection waited.
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 1:
                    connection.execute("""CREATE TABLE IF NOT EXISTS clip_config (
                        id INTEGER PRIMARY KEY CHECK (id=1), enabled INTEGER NOT NULL DEFAULT 0,
                        duration REAL NOT NULL DEFAULT 30, auto_download INTEGER NOT NULL DEFAULT 1,
                        directory TEXT NOT NULL DEFAULT '', storage_limit INTEGER NOT NULL DEFAULT 5368709120
                    )""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS clips (
                        id TEXT PRIMARY KEY, request_key TEXT NOT NULL UNIQUE, twitch_id TEXT UNIQUE,
                        broadcaster_id TEXT NOT NULL, stream_id TEXT, session_id INTEGER,
                        title TEXT NOT NULL DEFAULT '', requested_title TEXT NOT NULL DEFAULT '', requested_duration REAL NOT NULL,
                        actual_duration REAL, origin TEXT NOT NULL, requested_at TEXT NOT NULL,
                        twitch_created_at TEXT, state TEXT NOT NULL, relative_path TEXT,
                        file_size INTEGER, error_category TEXT, approval TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
                        last_attempt_at TEXT, storage_root TEXT NOT NULL, storage_limit INTEGER NOT NULL,
                        download_requested INTEGER NOT NULL DEFAULT 1, metadata_ready INTEGER NOT NULL DEFAULT 0,
                        FOREIGN KEY(session_id) REFERENCES stream_sessions(id)
                    )""")
                    connection.execute("INSERT OR IGNORE INTO clip_config(id) VALUES(1)")
                    connection.execute("PRAGMA user_version = 2")
            version = 2
        if version == 2:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 2:
                    connection.execute(
                        "ALTER TABLE clip_config ADD COLUMN request_ttl_seconds INTEGER NOT NULL DEFAULT 30"
                    )
                    connection.execute(
                        "ALTER TABLE clips ADD COLUMN request_ttl_seconds INTEGER NOT NULL DEFAULT 30"
                    )
                    connection.execute("PRAGMA user_version = 3")
            version = 3
        if version == 3:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 3:
                    connection.execute("""CREATE TABLE IF NOT EXISTS capture_config (
                        id INTEGER PRIMARY KEY CHECK (id=1), enabled INTEGER NOT NULL DEFAULT 0,
                        consent INTEGER NOT NULL DEFAULT 0, auto_start INTEGER NOT NULL DEFAULT 0,
                        quality TEXT NOT NULL DEFAULT '720p60', buffer_seconds INTEGER NOT NULL DEFAULT 180,
                        max_bytes INTEGER NOT NULL DEFAULT 536870912, min_free_bytes INTEGER NOT NULL DEFAULT 1073741824,
                        directory TEXT NOT NULL DEFAULT ''
                    )""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS capture_segments (
                        id INTEGER PRIMARY KEY, stream_id TEXT NOT NULL, broadcaster_id TEXT NOT NULL,
                        epoch TEXT NOT NULL, sequence INTEGER NOT NULL, relative_path TEXT NOT NULL UNIQUE,
                        size INTEGER NOT NULL, video_codec TEXT NOT NULL, audio_codec TEXT NOT NULL,
                        video_start REAL NOT NULL, video_end REAL NOT NULL,
                        audio_start REAL NOT NULL, audio_end REAL NOT NULL, duration REAL NOT NULL,
                        integrity TEXT NOT NULL, observed_at TEXT NOT NULL, utc_start TEXT,
                        monotonic_start REAL, UNIQUE(epoch,sequence)
                    )""")
                    connection.execute("INSERT OR IGNORE INTO capture_config(id) VALUES(1)")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_capture_segments ON capture_segments(epoch,sequence)"
                    )
                    connection.execute("PRAGMA user_version = 4")
    return path
