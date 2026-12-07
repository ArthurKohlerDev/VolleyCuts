"""Transactional SQLite schema initialization."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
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
            version = 4
        if version == 4:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 4:
                    connection.execute("""CREATE TABLE IF NOT EXISTS capture_roots (
                        id INTEGER PRIMARY KEY, directory TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL, removed_segments INTEGER NOT NULL DEFAULT 0,
                        removed_bytes INTEGER NOT NULL DEFAULT 0,
                        removed_seconds REAL NOT NULL DEFAULT 0
                    )""")
                    columns = {
                        row[1] for row in connection.execute("PRAGMA table_info(capture_segments)")
                    }
                    additions = (
                        ("storage_root_id", "INTEGER"),
                        ("retention_state", "TEXT NOT NULL DEFAULT 'ACTIVE'"),
                        ("timeline_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
                        ("timeline_group", "TEXT"),
                        ("width", "INTEGER"),
                        ("height", "INTEGER"),
                        ("sample_rate", "INTEGER"),
                        ("channels", "INTEGER"),
                    )
                    for name, definition in additions:
                        if name not in columns:
                            connection.execute(
                                f"ALTER TABLE capture_segments ADD COLUMN {name} {definition}"
                            )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_capture_retention ON capture_segments(retention_state,observed_at,id)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_capture_group ON capture_segments(timeline_group,video_start)"
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS capture_reservations (
                        token TEXT PRIMARY KEY, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                        owner_pid INTEGER NOT NULL
                    )""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS capture_reservation_segments (
                        token TEXT NOT NULL, segment_id INTEGER NOT NULL,
                        PRIMARY KEY(token,segment_id),
                        FOREIGN KEY(token) REFERENCES capture_reservations(token) ON DELETE CASCADE,
                        FOREIGN KEY(segment_id) REFERENCES capture_segments(id) ON DELETE CASCADE
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_capture_reservation_segment ON capture_reservation_segments(segment_id)"
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS capture_epochs (
                        epoch TEXT PRIMARY KEY, stream_id TEXT NOT NULL, broadcaster_id TEXT NOT NULL,
                        last_sequence INTEGER NOT NULL, last_video_end REAL NOT NULL,
                        last_audio_end REAL NOT NULL, codec_signature TEXT NOT NULL,
                        timeline_group TEXT NOT NULL, gaps INTEGER NOT NULL DEFAULT 0,
                        overlaps INTEGER NOT NULL DEFAULT 0, regressions INTEGER NOT NULL DEFAULT 0,
                        format_changes INTEGER NOT NULL DEFAULT 0
                    )""")
                    connection.execute("PRAGMA user_version = 5")
            version = 5
        if version == 5:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 5:
                    columns = {
                        row[1]
                        for row in connection.execute("PRAGMA table_info(capture_reservations)")
                    }
                    additions = (
                        ("owner_instance_id", "TEXT"),
                        ("owner_process_started_at", "TEXT"),
                    )
                    for name, definition in additions:
                        if name not in columns:
                            connection.execute(
                                f"ALTER TABLE capture_reservations ADD COLUMN {name} {definition}"
                            )
                    connection.execute("PRAGMA user_version = 6")
            version = 6
        if version == 6:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 6:
                    columns = {row[1] for row in connection.execute("PRAGMA table_info(clips)")}
                    additions = (
                        ("capture_epoch", "TEXT"),
                        ("timeline_group", "TEXT"),
                        ("requested_start", "REAL"),
                        ("requested_end", "REAL"),
                        ("actual_start", "REAL"),
                        ("actual_end", "REAL"),
                        ("video_codec", "TEXT"),
                        ("audio_codec", "TEXT"),
                        ("width", "INTEGER"),
                        ("height", "INTEGER"),
                    )
                    for name, definition in additions:
                        if name not in columns:
                            connection.execute(f"ALTER TABLE clips ADD COLUMN {name} {definition}")
                    connection.execute(
                        "UPDATE clips SET origin='TWITCH_OFFICIAL' WHERE origin!='LOCAL_CAPTURE'"
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS local_render_jobs (
                        id TEXT PRIMARY KEY, request_key TEXT NOT NULL UNIQUE,
                        mode TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL, broadcaster_id TEXT NOT NULL,
                        stream_id TEXT NOT NULL, epoch TEXT NOT NULL, timeline_group TEXT NOT NULL,
                        start_pts REAL NOT NULL, end_pts REAL NOT NULL, event_pts REAL,
                        reservation_token TEXT, error_category TEXT,
                        cancel_requested INTEGER NOT NULL DEFAULT 0,
                        segment_count INTEGER NOT NULL DEFAULT 0, actual_start REAL,
                        actual_end REAL, render_seconds REAL, rendered_duration REAL,
                        file_size INTEGER, width INTEGER, height INTEGER,
                        FOREIGN KEY(id) REFERENCES clips(id) ON DELETE CASCADE
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_local_render_queue ON local_render_jobs(state,created_at)"
                    )
                    connection.execute("PRAGMA user_version = 7")
            version = 7
        if version == 7:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 7:
                    connection.execute("""CREATE TABLE IF NOT EXISTS vision_config (
                        id INTEGER PRIMARY KEY CHECK(id=1), config_json TEXT NOT NULL
                    )""")
                    connection.execute("INSERT OR IGNORE INTO vision_config VALUES(1,'{}')")
                    connection.execute("""CREATE TABLE IF NOT EXISTS vision_profiles (
                        id TEXT PRIMARY KEY, profile_json TEXT NOT NULL, updated_at TEXT NOT NULL
                    )""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS vision_progress (
                        profile_id TEXT PRIMARY KEY, segment_id INTEGER NOT NULL,
                        frame_index INTEGER NOT NULL
                    )""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS vision_events (
                        id TEXT PRIMARY KEY, event_json TEXT NOT NULL, created_at TEXT NOT NULL,
                        pts REAL NOT NULL, stream_id TEXT NOT NULL, epoch TEXT NOT NULL
                    )""")
                    connection.execute("PRAGMA user_version = 8")
            version = 8
        if version == 8:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 8:
                    connection.execute("""CREATE TABLE IF NOT EXISTS score_automation_config (
                        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
                        threshold INTEGER NOT NULL DEFAULT 60,
                        experimental INTEGER NOT NULL DEFAULT 0,
                        duration REAL NOT NULL DEFAULT 30,
                        before_seconds REAL NOT NULL DEFAULT 25,
                        after_seconds REAL NOT NULL DEFAULT 5,
                        group_window_seconds REAL NOT NULL DEFAULT 10,
                        group_quiet_seconds REAL NOT NULL DEFAULT 10,
                        updated_at TEXT NOT NULL
                    )""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS score_automation_cursor (
                        id INTEGER PRIMARY KEY CHECK(id=1), created_at TEXT NOT NULL,
                        event_id TEXT NOT NULL
                    )""")
                    connection.execute(
                        "INSERT OR IGNORE INTO score_automation_cursor VALUES(1,'','')"
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS score_automation_candidates (
                        candidate_id TEXT PRIMARY KEY, broadcaster_id TEXT NOT NULL,
                        stream_id TEXT NOT NULL, epoch TEXT NOT NULL, timeline_group TEXT NOT NULL,
                        first_pts REAL NOT NULL, last_pts REAL NOT NULL, event_pts REAL NOT NULL,
                        score INTEGER, classification TEXT, reasons_json TEXT NOT NULL DEFAULT '[]',
                        state TEXT NOT NULL, request_key TEXT NOT NULL UNIQUE,
                        job_id TEXT, error_category TEXT, retry_attempts INTEGER NOT NULL DEFAULT 0,
                        next_attempt_at TEXT, created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS score_automation_events (
                        event_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
                        event_json TEXT NOT NULL, pts REAL NOT NULL,
                        FOREIGN KEY(candidate_id) REFERENCES score_automation_candidates(candidate_id)
                        ON DELETE CASCADE
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_score_candidates_state ON score_automation_candidates(state,updated_at)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_score_events_candidate ON score_automation_events(candidate_id,pts)"
                    )
                    connection.execute("PRAGMA user_version = 9")
            version = 9
        if version == 9:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute("PRAGMA user_version").fetchone()[0]
                if current == 9:
                    columns = {
                        r[1]
                        for r in connection.execute("PRAGMA table_info(score_automation_config)")
                    }
                    if "clip_limit" not in columns:
                        connection.execute(
                            "ALTER TABLE score_automation_config ADD COLUMN clip_limit INTEGER NOT NULL DEFAULT 10"
                        )
                    connection.execute("""CREATE TABLE IF NOT EXISTS score_automation_matches (
                        id TEXT PRIMARY KEY, label TEXT NOT NULL, state TEXT NOT NULL,
                        clip_limit INTEGER NOT NULL CHECK(clip_limit BETWEEN 1 AND 10),
                        duration REAL NOT NULL CHECK(duration BETWEEN 5 AND 60),
                        started_at TEXT NOT NULL, ended_at TEXT,
                        broadcaster_id TEXT, stream_id TEXT,
                        selection_policy TEXT NOT NULL DEFAULT 'LIVE_PRIORITY'
                    )""")
                    connection.execute(
                        "CREATE UNIQUE INDEX IF NOT EXISTS idx_one_open_match ON score_automation_matches(state) WHERE state='OPEN'"
                    )
                    columns = {
                        r[1]
                        for r in connection.execute(
                            "PRAGMA table_info(score_automation_candidates)"
                        )
                    }
                    for name, definition in (
                        ("match_id", "TEXT REFERENCES score_automation_matches(id)"),
                        ("slot_reserved", "INTEGER NOT NULL DEFAULT 0"),
                        ("before_seconds", "REAL NOT NULL DEFAULT 25"),
                        ("after_seconds", "REAL NOT NULL DEFAULT 5"),
                    ):
                        if name not in columns:
                            connection.execute(
                                f"ALTER TABLE score_automation_candidates ADD COLUMN {name} {definition}"
                            )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_score_match ON score_automation_candidates(match_id,state)"
                    )
                    connection.execute("PRAGMA user_version = 10")
            version = 10
        if version == 10:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA user_version").fetchone()[0] == 10:
                    connection.execute("""CREATE TABLE IF NOT EXISTS bot_config (
                        id INTEGER PRIMARY KEY CHECK(id=1), requested INTEGER NOT NULL DEFAULT 0,
                        window_seconds INTEGER NOT NULL DEFAULT 1800,
                        window_limit INTEGER NOT NULL DEFAULT 10,
                        owned_capture INTEGER NOT NULL DEFAULT 0,
                        owned_vision INTEGER NOT NULL DEFAULT 0,
                        owned_monitor INTEGER NOT NULL DEFAULT 0,
                        last_failure TEXT, failure_at TEXT
                    )""")
                    connection.execute("INSERT OR IGNORE INTO bot_config(id) VALUES(1)")
                    connection.execute("""CREATE TABLE IF NOT EXISTS bot_runs (
                        id TEXT PRIMARY KEY, broadcaster_id TEXT NOT NULL, stream_id TEXT NOT NULL,
                        started_at REAL NOT NULL, window_seconds INTEGER NOT NULL,
                        window_limit INTEGER NOT NULL, last_window INTEGER NOT NULL DEFAULT 0,
                        state TEXT NOT NULL DEFAULT 'ACTIVE', UNIQUE(broadcaster_id,stream_id)
                    )""")
                    columns = {
                        r[1]
                        for r in connection.execute("PRAGMA table_info(score_automation_matches)")
                    }
                    for name, definition in (
                        ("scope_kind", "TEXT NOT NULL DEFAULT 'MANUAL_MATCH'"),
                        ("bot_run_id", "TEXT REFERENCES bot_runs(id)"),
                    ):
                        if name not in columns:
                            connection.execute(
                                f"ALTER TABLE score_automation_matches ADD COLUMN {name} {definition}"
                            )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_bot_run_scope ON score_automation_matches(bot_run_id)"
                    )
                    connection.execute("PRAGMA user_version=11")
            version = 11
        if version == 11:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA user_version").fetchone()[0] == 11:
                    columns = {
                        r[1]
                        for r in connection.execute(
                            "PRAGMA table_info(score_automation_candidates)"
                        )
                    }
                    for name, definition in (
                        ("confidence_json", "TEXT"),
                        ("assessment_version", "TEXT"),
                    ):
                        if name not in columns:
                            connection.execute(
                                f"ALTER TABLE score_automation_candidates ADD COLUMN {name} {definition}"
                            )
                    connection.execute("""CREATE TABLE IF NOT EXISTS highlight_reviews (
                        id INTEGER PRIMARY KEY, clip_id TEXT NOT NULL, assessment_version TEXT,
                        highlight_score INTEGER, confidence_json TEXT, reasons_json TEXT,
                        decision TEXT NOT NULL, reviewed_at TEXT NOT NULL
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_highlight_review ON highlight_reviews(clip_id,reviewed_at)"
                    )
                    connection.execute("PRAGMA user_version=12")
            version = 12
        if version == 12:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA user_version").fetchone()[0] == 12:
                    connection.execute("""CREATE TABLE IF NOT EXISTS local_clip_storage_config (
                        id INTEGER PRIMARY KEY CHECK(id=1), directory TEXT NOT NULL DEFAULT '',
                        storage_limit INTEGER NOT NULL DEFAULT 5368709120,
                        min_free_bytes INTEGER NOT NULL DEFAULT 268435456,
                        volume_serial TEXT, verified_at TEXT
                    )""")
                    connection.execute(
                        "INSERT OR IGNORE INTO local_clip_storage_config(id) VALUES(1)"
                    )
                    columns = {
                        r[1] for r in connection.execute("PRAGMA table_info(local_render_jobs)")
                    }
                    for name, definition in (
                        ("volume_serial", "TEXT"),
                        ("min_free_bytes", "INTEGER NOT NULL DEFAULT 0"),
                    ):
                        if name not in columns:
                            connection.execute(
                                f"ALTER TABLE local_render_jobs ADD COLUMN {name} {definition}"
                            )
                    connection.execute("PRAGMA user_version=13")
            version = 13
        if version == 13:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA user_version").fetchone()[0] == 13:
                    connection.execute("""CREATE TABLE IF NOT EXISTS vod_jobs (
                        id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, payload TEXT NOT NULL
                    )""")
                    connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS vod_single_active ON vod_jobs((1))
                        WHERE state IN ('ANALYZING','RANKING','RENDERING')""")
                    connection.execute("""CREATE TABLE IF NOT EXISTS vod_candidates (
                        job_id TEXT NOT NULL REFERENCES vod_jobs(id), id TEXT NOT NULL,
                        score INTEGER NOT NULL, start REAL NOT NULL, end REAL NOT NULL,
                        payload TEXT NOT NULL, PRIMARY KEY(job_id,id)
                    )""")
                    columns = {r[1] for r in connection.execute("PRAGMA table_info(clips)")}
                    for name in ("vod_metadata", "vod_volume_serial"):
                        if name not in columns:
                            connection.execute(f"ALTER TABLE clips ADD COLUMN {name} TEXT")
                    connection.execute("PRAGMA user_version=14")
            version = 14
        if version == 14:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA user_version").fetchone()[0] == 14:
                    connection.execute("""CREATE TABLE IF NOT EXISTS vod_source_segments (
                        job_id TEXT NOT NULL REFERENCES vod_jobs(id), sequence INTEGER NOT NULL,
                        evidence TEXT NOT NULL, PRIMARY KEY(job_id,sequence)
                    )""")
                    connection.execute("PRAGMA user_version=15")
            version = 15
        if version == 15:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA user_version").fetchone()[0] == 15:
                    # Additive memory for human reviews and optional local reranking.
                    connection.execute("""CREATE TABLE IF NOT EXISTS learning_examples (
                        id INTEGER PRIMARY KEY, clip_id TEXT NOT NULL UNIQUE,
                        job_id TEXT, vod_id TEXT, source TEXT NOT NULL,
                        profile_id TEXT, profile_snapshot_json TEXT,
                        classifier_version TEXT NOT NULL,
                        feature_version INTEGER NOT NULL DEFAULT 1,
                        original_score INTEGER, original_reasons_json TEXT,
                        signals_json TEXT, activity_start REAL, activity_duration REAL,
                        activity_truncated INTEGER, confidence_json TEXT,
                        decision TEXT NOT NULL CHECK(decision IN ('APPROVED','REJECTED')),
                        rating INTEGER CHECK(rating IS NULL OR (rating BETWEEN 1 AND 5)),
                        categories_json TEXT NOT NULL DEFAULT '[]', notes TEXT,
                        missed_rally_offset REAL,
                        revision INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_learning_decision ON learning_examples(decision)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_learning_vod ON learning_examples(vod_id)"
                    )
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_learning_updated ON learning_examples(updated_at)"
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS learning_example_revisions (
                        id INTEGER PRIMARY KEY, clip_id TEXT NOT NULL,
                        revision INTEGER NOT NULL, snapshot_json TEXT NOT NULL,
                        decision TEXT NOT NULL, changed_at TEXT NOT NULL
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_learning_revision_clip ON learning_example_revisions(clip_id,revision)"
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS learning_models (
                        id INTEGER PRIMARY KEY, model_id TEXT NOT NULL UNIQUE,
                        kind TEXT NOT NULL, version TEXT NOT NULL,
                        params_json TEXT NOT NULL, metrics_json TEXT NOT NULL,
                        status TEXT NOT NULL, created_at TEXT NOT NULL,
                        activated_at TEXT, retired_at TEXT, notes TEXT
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_learning_model_created ON learning_models(created_at)"
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS learning_state (
                        id INTEGER PRIMARY KEY CHECK(id=1),
                        active_model_id TEXT, updated_at TEXT NOT NULL,
                        last_message TEXT
                    )""")
                    connection.execute(
                        "INSERT OR IGNORE INTO learning_state(id,active_model_id,updated_at) VALUES(1,NULL,?)",
                        (datetime.now(timezone.utc).isoformat(),),
                    )
                    connection.execute("""CREATE TABLE IF NOT EXISTS rally_annotations (
                        id INTEGER PRIMARY KEY, clip_id TEXT NOT NULL,
                        offset_seconds REAL NOT NULL, kind TEXT NOT NULL,
                        note TEXT, created_at TEXT NOT NULL
                    )""")
                    connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_rally_clip ON rally_annotations(clip_id,created_at)"
                    )
                    connection.execute("PRAGMA user_version=16")
    return path
