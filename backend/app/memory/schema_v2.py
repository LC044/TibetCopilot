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
    vehicle_nickname TEXT DEFAULT '捷途旅行者',
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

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
"""


def connect_memory_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def ensure_agent_v2_schema(db_path: Path, trip_id: str = "202701_xian_lhasa_g318") -> int:
    """幂等升级 SQLite 表结构并返回当前 trip_day。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_memory_db(db_path) as conn:
        conn.executescript(AGENT_V2_DDL)
        row = conn.execute("SELECT current_day FROM trip_meta WHERE trip_id = ?", (trip_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO trip_meta (trip_id, current_day) VALUES (?, 1)",
                (trip_id,),
            )
            conn.commit()
            return 1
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
