-- ==========================================================
-- TibetCopilot G318 川藏南线离线路书、行车遥测与 Agent 2.0 四层跨天记忆库
-- ==========================================================

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1. G318 沿途里程碑、垭口、城镇与观景台表 (西安 -> 成都 -> G318 -> 拉萨)
CREATE TABLE IF NOT EXISTS milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_order INTEGER NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,                    -- city | town | pass (垭口) | viewpoint | bridge | tunnel
    section_name TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    altitude_m INTEGER NOT NULL,
    dist_from_xian_km REAL,
    dist_to_lhasa_km REAL,
    winter_ice_risk TEXT DEFAULT 'low',        -- low | medium | high | extreme
    driving_tips TEXT,
    cultural_story TEXT,
    photo_spot_hint TEXT,
    geofence_radius_km REAL DEFAULT 3.0,
    visited_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_milestones_order ON milestones(route_order);
CREATE INDEX IF NOT EXISTS idx_milestones_coords ON milestones(lat, lng);

-- 2. 沿途关键补给与应急服务点表
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    service_type TEXT NOT NULL,                -- gas_92 | hospital | oxygen_hotel | repair | checkpoint
    town_name TEXT,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    altitude_m INTEGER,
    fuel_grades TEXT,
    winter_note TEXT,
    emergency_phone TEXT
);

CREATE INDEX IF NOT EXISTS idx_services_type ON services(service_type);
CREATE INDEX IF NOT EXISTS idx_services_coords ON services(lat, lng);

-- 3. 冬季高原驾驶与高反安全离线知识库
CREATE TABLE IF NOT EXISTS winter_safety_kb (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    keywords TEXT NOT NULL,
    content TEXT NOT NULL
);

-- 4. 实时行车轨迹与海拔遥测记录表
CREATE TABLE IF NOT EXISTS telemetry_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    altitude_m REAL,
    speed_kmh REAL,
    heading_deg REAL,
    satellites INTEGER,
    network_tier TEXT
);

-- 5. 兼容旧版简单记忆表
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

-- ==========================================================
-- Agent 2.0 四层跨天时空记忆体系增量表
-- ==========================================================

-- 6. 旅程跨天状态元数据表 (记录当前处于 Day 1..N)
CREATE TABLE IF NOT EXISTS trip_meta (
    trip_id TEXT PRIMARY KEY,
    current_day INTEGER NOT NULL DEFAULT 1,
    started_date TEXT NOT NULL DEFAULT (date('now', 'localtime')),
    vehicle_nickname TEXT DEFAULT '捷途旅行者',
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 7. L1 时空记忆与碎碎念胶囊主表
CREATE TABLE IF NOT EXISTS memory_capsules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    trip_day INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    source_mode TEXT NOT NULL,                 -- explicit_journal | implicit_chat | geofence_auto
    section_name TEXT,
    nearest_milestone TEXT,
    lat REAL,
    lng REAL,
    altitude_m INTEGER,
    speed_kmh REAL,
    user_raw_text TEXT,                        -- 原味保留车主碎碎念原话(支持35s内跨轮追加合并)
    ai_reflection TEXT,                        -- 副驾当时的共情回应或画面简评
    mood_or_health_tag TEXT DEFAULT 'chill',   -- excited | chill | tired | mild_ams | awe
    tags TEXT DEFAULT '',
    voice_clip_path TEXT DEFAULT '',
    importance INTEGER DEFAULT 3
);

CREATE INDEX IF NOT EXISTS idx_capsules_day ON memory_capsules(trip_id, trip_day);
CREATE INDEX IF NOT EXISTS idx_capsules_mode ON memory_capsules(source_mode, importance);

-- 8. L1 胶囊关联多视角媒体表 (front / left / right)
CREATE TABLE IF NOT EXISTS capsule_media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    capsule_id INTEGER NOT NULL REFERENCES memory_capsules(id) ON DELETE CASCADE,
    camera_slot TEXT NOT NULL,                 -- front | left | right
    captured_at TEXT NOT NULL,                 -- 精确到毫秒的开口锁帧时间(对齐大疆Action5Pro/Flip)
    image_path TEXT NOT NULL,
    thumb_data_url TEXT DEFAULT '',
    vlm_summary TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_capsule_media_cid ON capsule_media(capsule_id);

-- 9. L2 跨天旅程编年史表 (每日 ~200 字共同经历摘要，常驻上下文防跨天失忆)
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

-- 10. L3 车主长期画像与共同梗库表
CREATE TABLE IF NOT EXISTS companion_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    category TEXT NOT NULL,                    -- user_preference | health_baseline | inside_joke
    mem_key TEXT NOT NULL UNIQUE,
    content TEXT NOT NULL,
    origin_day INTEGER DEFAULT 1,
    last_recalled_at TEXT,
    confidence REAL DEFAULT 0.85
);

-- 11. L0 原始对话流与已播报进度对齐日志表
CREATE TABLE IF NOT EXISTS dialogue_turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    turn_uid TEXT NOT NULL UNIQUE,
    trip_id TEXT NOT NULL DEFAULT '202701_xian_lhasa_g318',
    trip_day INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    role TEXT NOT NULL,                        -- user | assistant | proactive_seed
    planned_text TEXT NOT NULL,
    spoken_text TEXT NOT NULL,
    was_interrupted INTEGER DEFAULT 0,
    consolidated INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_turns_unconsolidated ON dialogue_turns(trip_id, consolidated);

-- 12. 慢脑 L1 有网预囤情报缓存表
CREATE TABLE IF NOT EXISTS prefetch_cache (
    cache_key TEXT PRIMARY KEY,
    target_name TEXT NOT NULL,
    payload_text TEXT NOT NULL,
    fetched_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    expires_at TEXT NOT NULL
);
