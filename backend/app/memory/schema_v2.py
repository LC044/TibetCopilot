"""
Agent 2.0 四层跨天时空记忆数据库自动升级与连接底座。
对既有 data/g318_roadbook.db 执行幂等增量建表，100% 保留原有 200+ G318 里程碑与补给数据。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

AGENT_V2_DDL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS telemetry_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    altitude_m REAL,
    speed_kmh REAL,
    heading_deg REAL,
    satellites INTEGER,
    network_tier TEXT,
    is_simulated INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_telemetry_trip_time ON telemetry_logs(trip_id, recorded_at);

CREATE TABLE IF NOT EXISTS trip_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    memory_type TEXT NOT NULL,
    lat REAL,
    lng REAL,
    altitude_m REAL,
    nearest_milestone TEXT,
    image_path TEXT,
    ai_caption TEXT,
    user_utterance TEXT
);

CREATE TABLE IF NOT EXISTS trip_meta (
    trip_id TEXT PRIMARY KEY,
    current_day INTEGER NOT NULL DEFAULT 1,
    started_date TEXT NOT NULL DEFAULT (date('now', 'localtime')),
    last_rollover_date TEXT NOT NULL DEFAULT (date('now', 'localtime')),
    auto_day_rollover INTEGER NOT NULL DEFAULT 1,
    trip_title TEXT DEFAULT '西安自驾川藏南线 G318 至拉萨',
    origin_name TEXT DEFAULT '西安',
    destination_name TEXT DEFAULT '拉萨',
    vehicle_nickname TEXT DEFAULT '捷途旅行者 2.0T',
    route_mode TEXT DEFAULT 'preset_g318',
    route_summary TEXT DEFAULT '从西安出发经秦岭、汉中、成都，沿川藏南线G318经康定、理塘、林芝抵达拉萨',
    custom_persona_prompt TEXT DEFAULT '',
    custom_guide_doc TEXT DEFAULT '',
    proactivity_level TEXT DEFAULT 'standard_buddy',
    archive_dir TEXT DEFAULT '',
    timelapse_interval_sec INTEGER DEFAULT 20,
    gps_dense_interval_sec REAL DEFAULT 2.5,
    enable_vision_scout INTEGER DEFAULT 1,
    estimated_range_km REAL DEFAULT 0,
    range_anchor_driven_km REAL DEFAULT 0,
    range_anchor_elevation_gain_m REAL DEFAULT 0,
    fuel_tank_full_range_km REAL DEFAULT 600,
    timelapse_min_free_gb REAL DEFAULT 2.0,
    timelapse_skip_dark INTEGER DEFAULT 1,
    timelapse_camera_mode TEXT DEFAULT 'front',
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS route_geometries (
    trip_id TEXT PRIMARY KEY,
    waypoint_hash TEXT NOT NULL DEFAULT '',
    polyline_json TEXT NOT NULL DEFAULT '[]',
    total_road_km REAL NOT NULL DEFAULT 0,
    total_duration_min INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'offline_corridor',
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS trip_expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    trip_day INTEGER NOT NULL DEFAULT 1,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    category TEXT NOT NULL DEFAULT 'other',
    amount_cny REAL NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    note TEXT DEFAULT '',
    location_name TEXT DEFAULT '',
    lat REAL DEFAULT 0,
    lng REAL DEFAULT 0,
    remaining_range_km REAL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_expenses_trip_day ON trip_expenses(trip_id, trip_day, id);

CREATE TABLE IF NOT EXISTS timelapse_videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    trip_day INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    title TEXT NOT NULL,
    frame_count INTEGER NOT NULL DEFAULT 0,
    fps INTEGER NOT NULL DEFAULT 12,
    duration_sec REAL NOT NULL DEFAULT 0,
    file_path TEXT NOT NULL,
    file_size_mb REAL NOT NULL DEFAULT 0,
    encoder TEXT NOT NULL DEFAULT 'ffmpeg_h264'
);

CREATE INDEX IF NOT EXISTS idx_tl_videos_trip ON timelapse_videos(trip_id, id);

CREATE TABLE IF NOT EXISTS custom_milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    route_order INTEGER NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'viewpoint',
    section_name TEXT NOT NULL DEFAULT '自驾路段',
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    altitude_m INTEGER NOT NULL DEFAULT 500,
    dist_to_lhasa_km REAL NOT NULL DEFAULT 0,
    winter_ice_risk TEXT NOT NULL DEFAULT 'low',
    driving_tips TEXT DEFAULT '',
    cultural_story TEXT DEFAULT '',
    photo_spot_hint TEXT DEFAULT '',
    geofence_radius_km REAL DEFAULT 3.0,
    visited_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_custom_ms_trip ON custom_milestones(trip_id, route_order);

CREATE TABLE IF NOT EXISTS timelapse_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    trip_day INTEGER NOT NULL DEFAULT 1,
    captured_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    camera_slot TEXT NOT NULL DEFAULT 'front',
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    altitude_m INTEGER NOT NULL DEFAULT 0,
    speed_kmh REAL NOT NULL DEFAULT 0,
    heading_deg REAL NOT NULL DEFAULT 0,
    nearest_place TEXT DEFAULT '',
    file_path TEXT NOT NULL,
    file_size_kb REAL DEFAULT 0,
    is_simulated INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_timelapse_trip_time ON timelapse_frames(trip_id, trip_day, captured_at);

CREATE TABLE IF NOT EXISTS companion_notes (
    id INTEGER PRIMARY KEY,
    trip_id TEXT NOT NULL,
    day INTEGER NOT NULL,
    kind TEXT NOT NULL,
    tag TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE(trip_id, day, kind, tag)
);

CREATE TABLE IF NOT EXISTS timeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    trip_day INTEGER NOT NULL DEFAULT 1,
    event_time TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    event_mono REAL DEFAULT 0,
    event_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT DEFAULT '',
    location_name TEXT DEFAULT '',
    lat REAL DEFAULT 0,
    lng REAL DEFAULT 0,
    altitude_m INTEGER DEFAULT 0,
    speed_kmh REAL DEFAULT 0,
    capsule_id INTEGER,
    photo_path TEXT DEFAULT '',
    thumb_data_url TEXT DEFAULT '',
    turn_uids TEXT DEFAULT '',
    starred INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_timeline_trip_day ON timeline_events(trip_id, trip_day, id);

CREATE TABLE IF NOT EXISTS event_triggers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    trigger_kind TEXT NOT NULL,
    label TEXT NOT NULL,
    target_place TEXT DEFAULT '',
    target_lat REAL DEFAULT 0,
    target_lng REAL DEFAULT 0,
    radius_km REAL DEFAULT 10.0,
    fire_at_epoch REAL DEFAULT 0,
    clock_hhmm TEXT DEFAULT '',
    altitude_threshold_m REAL DEFAULT 0,
    altitude_direction TEXT DEFAULT 'above',
    remind_message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    fired_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_triggers_trip_status ON event_triggers(trip_id, status);

CREATE TABLE IF NOT EXISTS memory_capsules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    trip_day INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    source_mode TEXT NOT NULL,
    section_name TEXT,
    nearest_milestone TEXT,
    lat REAL,
    lng REAL,
    altitude_m INTEGER,
    speed_kmh REAL,
    user_raw_text TEXT,
    ai_reflection TEXT,
    mood_or_health_tag TEXT DEFAULT 'chill',
    tags TEXT DEFAULT '',
    voice_clip_path TEXT DEFAULT '',
    importance INTEGER DEFAULT 3
);

CREATE INDEX IF NOT EXISTS idx_capsules_day ON memory_capsules(trip_id, trip_day);
CREATE INDEX IF NOT EXISTS idx_capsules_mode ON memory_capsules(source_mode, importance);

CREATE TABLE IF NOT EXISTS capsule_media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    capsule_id INTEGER NOT NULL REFERENCES memory_capsules(id) ON DELETE CASCADE,
    camera_slot TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    image_path TEXT NOT NULL,
    thumb_data_url TEXT DEFAULT '',
    vlm_summary TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_capsule_media_cid ON capsule_media(capsule_id);

CREATE TABLE IF NOT EXISTS daily_chronicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    trip_day INTEGER NOT NULL,
    trip_date TEXT NOT NULL,
    route_span TEXT DEFAULT '',
    max_altitude_m INTEGER DEFAULT 0,
    capsule_count INTEGER DEFAULT 0,
    summary_text TEXT NOT NULL,
    refined_by_cloud INTEGER DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE(trip_id, trip_day)
);

CREATE TABLE IF NOT EXISTS companion_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    category TEXT NOT NULL,
    mem_key TEXT NOT NULL UNIQUE,
    content TEXT NOT NULL,
    origin_day INTEGER DEFAULT 1,
    last_recalled_at TEXT,
    confidence REAL DEFAULT 0.85
);

CREATE TABLE IF NOT EXISTS dialogue_turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    turn_uid TEXT NOT NULL UNIQUE,
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    trip_day INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    role TEXT NOT NULL,
    planned_text TEXT NOT NULL,
    spoken_text TEXT NOT NULL,
    was_interrupted INTEGER DEFAULT 0,
    consolidated INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_turns_unconsolidated ON dialogue_turns(trip_id, consolidated);

CREATE TABLE IF NOT EXISTS prefetch_cache (
    cache_key TEXT PRIMARY KEY,
    target_name TEXT NOT NULL,
    payload_text TEXT NOT NULL,
    fetched_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trip_corridor_pois (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    service_type TEXT NOT NULL,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    altitude_m INTEGER DEFAULT 0,
    fuel_grades TEXT DEFAULT '',
    winter_note TEXT DEFAULT '',
    emergency_phone TEXT DEFAULT '',
    source TEXT NOT NULL DEFAULT 'offline_seed',
    fetched_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_corridor_pois_trip ON trip_corridor_pois(trip_id, service_type);
"""


def connect_memory_db(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 8000;")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


_TRIP_META_MIGRATIONS: list[tuple[str, str]] = [
    ("last_rollover_date", "TEXT NOT NULL DEFAULT ''"),
    ("auto_day_rollover", "INTEGER NOT NULL DEFAULT 1"),
    ("trip_title", "TEXT DEFAULT '西安自驾川藏南线 G318 至拉萨'"),
    ("origin_name", "TEXT DEFAULT '西安'"),
    ("destination_name", "TEXT DEFAULT '拉萨'"),
    ("route_mode", "TEXT DEFAULT 'preset_g318'"),
    ("route_summary", "TEXT DEFAULT '从西安出发经秦岭、汉中、成都，沿川藏南线G318经康定、理塘、林芝抵达拉萨'"),
    ("custom_persona_prompt", "TEXT DEFAULT ''"),
    ("custom_guide_doc", "TEXT DEFAULT ''"),
    ("proactivity_level", "TEXT DEFAULT 'standard_buddy'"),
    ("archive_dir", "TEXT DEFAULT ''"),
    ("timelapse_interval_sec", "INTEGER DEFAULT 20"),
    ("gps_dense_interval_sec", "REAL DEFAULT 2.5"),
    ("enable_vision_scout", "INTEGER DEFAULT 1"),
    ("estimated_range_km", "REAL DEFAULT 0"),
    ("range_anchor_driven_km", "REAL DEFAULT 0"),
    ("range_anchor_elevation_gain_m", "REAL DEFAULT 0"),
    ("fuel_tank_full_range_km", "REAL DEFAULT 600"),
    ("timelapse_min_free_gb", "REAL DEFAULT 2.0"),
    ("timelapse_skip_dark", "INTEGER DEFAULT 1"),
    ("timelapse_camera_mode", "TEXT DEFAULT 'front'"),
]

_TELEMETRY_MIGRATIONS: list[tuple[str, str]] = [
    ("trip_id", "TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318'"),
    ("is_simulated", "INTEGER NOT NULL DEFAULT 0"),
]


def ensure_agent_v2_schema(db_path: Path, trip_id: str = "202701_xian_lhasa_g318") -> int:
    """幂等升级 SQLite 表结构并返回当前 trip_day。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_memory_db(db_path) as conn:
        # 先检查旧表 telemetry_logs 缺列迁移（防止 CREATE INDEX 引用新列时报错）
        tel_tables = {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "telemetry_logs" in tel_tables:
            tel_cols = {r["name"] for r in conn.execute("PRAGMA table_info(telemetry_logs)").fetchall()}
            for col_name, col_ddl in _TELEMETRY_MIGRATIONS:
                if col_name not in tel_cols:
                    conn.execute(f"ALTER TABLE telemetry_logs ADD COLUMN {col_name} {col_ddl}")
            conn.commit()

        conn.executescript(AGENT_V2_DDL)
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(trip_meta)").fetchall()}
        for col_name, col_ddl in _TRIP_META_MIGRATIONS:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE trip_meta ADD COLUMN {col_name} {col_ddl}")
        conn.commit()

        row = conn.execute("SELECT current_day, last_rollover_date, started_date FROM trip_meta WHERE trip_id = ?", (trip_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO trip_meta (trip_id, current_day, last_rollover_date) VALUES (?, 1, date('now', 'localtime'))",
                (trip_id,),
            )
            conn.commit()
            return 1
        if not row["last_rollover_date"]:
            conn.execute(
                "UPDATE trip_meta SET last_rollover_date = date('now', 'localtime') WHERE trip_id = ?",
                (trip_id,),
            )
            conn.commit()
        return int(row["current_day"])


def get_or_set_trip_day(db_path: Path, trip_id: str, new_day: int | None = None) -> int:
    with connect_memory_db(db_path) as conn:
        if new_day is not None:
            day_val = max(1, min(30, int(new_day)))
            conn.execute(
                """
                INSERT INTO trip_meta (trip_id, current_day, updated_at)
                VALUES (?, ?, datetime('now', 'localtime'))
                ON CONFLICT(trip_id) DO UPDATE SET
                    current_day = excluded.current_day,
                    updated_at = datetime('now', 'localtime')
                """,
                (trip_id, day_val),
            )
            conn.commit()
            return day_val
        row = conn.execute("SELECT current_day FROM trip_meta WHERE trip_id = ?", (trip_id,)).fetchone()
        return int(row["current_day"]) if row else 1
