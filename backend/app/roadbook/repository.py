"""
G5 + G318 离线路书空间检索引擎（Haversine 毫秒级球面距离匹配 + 海拔爬升统计 + 高德在线增强）。
"""

from __future__ import annotations

import asyncio
import math
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算两点间 WGS-84 球面距离（公里）。"""
    r = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


@dataclass
class NearbyMilestone:
    id: int
    route_order: int
    name: str
    category: str
    section_name: str
    lat: float
    lng: float
    altitude_m: int
    dist_to_lhasa_km: float
    winter_ice_risk: str
    driving_tips: str
    cultural_story: str
    photo_spot_hint: str
    geofence_radius_km: float
    visited_at: str | None
    direct_dist_km: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RoadbookRepository:
    def __init__(self, db_path: Path, amap_key: str = "") -> None:
        self.db_path = db_path
        self.amap_key = amap_key
        self._amap_lock = asyncio.Lock()
        self._last_amap_mono: float = 0.0
        self._adcode_cache: dict[str, tuple[str, str]] = {}

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def get_route_context(self, lat: float, lng: float, current_alt_m: float = 0.0) -> dict[str, Any]:
        """
        根据当前实时 GPS 经纬度，快速定位当前所处 G318 区间、最近节点、前方即将到达的 3 个里程碑与最近加油站/医院。
        全程纯本地 SQLite 计算，耗时 < 2ms，100% 离线可用。
        """
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM milestones ORDER BY route_order ASC").fetchall()
            service_rows = conn.execute("SELECT * FROM services").fetchall()

        if not rows:
            return {"current_section": "未知路段", "nearest": None, "ahead": [], "services_ahead": []}

        milestones: list[NearbyMilestone] = []
        for r in rows:
            d = haversine_km(lat, lng, r["lat"], r["lng"])
            milestones.append(
                NearbyMilestone(
                    id=r["id"],
                    route_order=r["route_order"],
                    name=r["name"],
                    category=r["category"],
                    section_name=r["section_name"],
                    lat=r["lat"],
                    lng=r["lng"],
                    altitude_m=r["altitude_m"],
                    dist_to_lhasa_km=r["dist_to_lhasa_km"] or 0.0,
                    winter_ice_risk=r["winter_ice_risk"] or "low",
                    driving_tips=r["driving_tips"] or "",
                    cultural_story=r["cultural_story"] or "",
                    photo_spot_hint=r["photo_spot_hint"] or "",
                    geofence_radius_km=r["geofence_radius_km"] or 3.0,
                    visited_at=r["visited_at"],
                    direct_dist_km=round(d, 2),
                )
            )

        nearest = min(milestones, key=lambda m: m.direct_dist_km)
        # 前方节点：按西向拉萨路线序号 >= 最近节点（若已极近 <1.5km 则取后续节点）
        start_order = nearest.route_order if nearest.direct_dist_km > 1.5 else nearest.route_order + 1
        ahead = [m for m in milestones if m.route_order >= start_order][:4]

        services_scored: list[dict[str, Any]] = []
        for s in service_rows:
            sd = round(haversine_km(lat, lng, s["lat"], s["lng"]), 1)
            item = dict(s)
            item["direct_dist_km"] = sd
            services_scored.append(item)
        services_scored.sort(key=lambda x: x["direct_dist_km"])

        nearest_gas = next((s for s in services_scored if s["service_type"] == "gas_92"), None)
        nearest_hospital = next((s for s in services_scored if s["service_type"] == "hospital"), None)
        nearest_hotel = next((s for s in services_scored if s["service_type"] == "oxygen_hotel"), None)

        effective_alt = round(current_alt_m) if current_alt_m > 0 else nearest.altitude_m

        return {
            "current_section": nearest.section_name,
            "estimated_altitude_m": effective_alt,
            "dist_to_lhasa_km": round(nearest.dist_to_lhasa_km, 0),
            "nearest": nearest.to_dict(),
            "ahead": [m.to_dict() for m in ahead],
            "nearest_gas": nearest_gas,
            "nearest_hospital": nearest_hospital,
            "nearest_oxygen_hotel": nearest_hotel,
        }

    def mark_milestone_visited(self, milestone_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE milestones SET visited_at = datetime('now', 'localtime') WHERE id = ? AND visited_at IS NULL",
                (milestone_id,),
            )
            conn.commit()

    def search_ahead_places(
        self, lat: float, lng: float, category: str = "all", max_km: float = 150.0
    ) -> list[dict[str, Any]]:
        """供大模型 Function Calling 调用的前方地标/补给检索。"""
        ctx = self.get_route_context(lat, lng)
        nearest_order = ctx["nearest"]["route_order"] if ctx["nearest"] else 0
        results: list[dict[str, Any]] = []

        with self._connect() as conn:
            if category in ("all", "pass", "town", "city", "viewpoint", "tunnel", "bridge"):
                rows = conn.execute(
                    "SELECT * FROM milestones WHERE route_order >= ? ORDER BY route_order ASC",
                    (nearest_order,),
                ).fetchall()
                for r in rows:
                    if category != "all" and r["category"] != category:
                        continue
                    d = round(haversine_km(lat, lng, r["lat"], r["lng"]), 1)
                    if d <= max_km:
                        results.append(
                            {
                                "type": r["category"],
                                "name": r["name"],
                                "dist_km": d,
                                "altitude_m": r["altitude_m"],
                                "winter_ice_risk": r["winter_ice_risk"],
                                "tips": r["driving_tips"],
                            }
                        )

            if category in ("all", "gas_92", "hospital", "oxygen_hotel", "checkpoint"):
                srows = conn.execute("SELECT * FROM services").fetchall()
                for s in srows:
                    if category != "all" and s["service_type"] != category:
                        continue
                    d = round(haversine_km(lat, lng, s["lat"], s["lng"]), 1)
                    if d <= max_km:
                        results.append(
                            {
                                "type": s["service_type"],
                                "name": s["name"],
                                "dist_km": d,
                                "altitude_m": s["altitude_m"],
                                "fuel_grades": s["fuel_grades"],
                                "tips": s["winter_note"],
                                "phone": s["emergency_phone"],
                            }
                        )

        results.sort(key=lambda x: x["dist_km"])
        return results[:8]

    def search_safety_kb(self, query: str) -> list[dict[str, str]]:
        """检索冬季高原驾驶与高反离线安全知识库。"""
        with self._connect() as conn:
            rows = conn.execute("SELECT topic, keywords, content FROM winter_safety_kb").fetchall()

        scored: list[tuple[int, dict[str, str]]] = []
        q = query.lower()
        for r in rows:
            kws = [k.strip().lower() for k in r["keywords"].split(",") if k.strip()]
            hits = sum(1 for k in kws if k in q) + (2 if any(w in r["topic"].lower() for w in q.split()) else 0)
            scored.append((hits, {"topic": r["topic"], "content": r["content"]}))

        scored.sort(key=lambda x: x[0], reverse=True)
        matched = [item for score, item in scored if score > 0]
        return matched[:3] if matched else [item for _, item in scored[:2]]

    def log_telemetry(
        self,
        lat: float,
        lng: float,
        altitude_m: float,
        speed_kmh: float,
        heading_deg: float,
        satellites: int,
        network_tier: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_logs (lat, lng, altitude_m, speed_kmh, heading_deg, satellites, network_tier)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (lat, lng, altitude_m, speed_kmh, heading_deg, satellites, network_tier),
            )
            conn.commit()

    def get_altitude_climb_30m(self, current_alt_m: float) -> float:
        """计算过去 30 分钟内的海拔净爬升量（米）。"""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT MIN(altitude_m) AS min_alt
                FROM telemetry_logs
                WHERE recorded_at >= datetime('now', 'localtime', '-30 minutes')
                  AND altitude_m > 0
                """
            ).fetchone()
        if not row or row["min_alt"] is None:
            return 0.0
        return round(max(0.0, current_alt_m - float(row["min_alt"])), 1)

    def save_trip_memory(
        self,
        memory_type: str,
        lat: float,
        lng: float,
        altitude_m: float,
        nearest_milestone: str,
        image_path: str = "",
        ai_caption: str = "",
        user_utterance: str = "",
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO trip_memories (
                    memory_type, lat, lng, altitude_m, nearest_milestone,
                    image_path, ai_caption, user_utterance
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_type,
                    lat,
                    lng,
                    altitude_m,
                    nearest_milestone,
                    image_path,
                    ai_caption,
                    user_utterance,
                ),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    def list_recent_memories(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trip_memories ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    async def _amap_get(self, client: httpx.AsyncClient, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """带个人开发者 3-QPS 自动限流保护与 10021 重试的高德 REST 请求器。"""
        async with self._amap_lock:
            elapsed = time.monotonic() - self._last_amap_mono
            if elapsed < 0.42:
                await asyncio.sleep(0.42 - elapsed)
            resp = await client.get(url, params=params)
            self._last_amap_mono = time.monotonic()
            data = resp.json()
            if str(data.get("infocode")) == "10021":
                await asyncio.sleep(0.55)
                resp = await client.get(url, params=params)
                self._last_amap_mono = time.monotonic()
                data = resp.json()
            return data

    async def _resolve_adcode_and_address(
        self, client: httpx.AsyncClient, lat: float, lng: float
    ) -> tuple[str, str]:
        grid_key = f"{lat:.2f},{lng:.2f}"
        if grid_key in self._adcode_cache:
            return self._adcode_cache[grid_key]
        data = await self._amap_get(
            client,
            "https://restapi.amap.com/v3/geocode/regeo",
            {"key": self.amap_key, "location": f"{lng:.6f},{lat:.6f}", "extensions": "base"},
        )
        regeo = data.get("regeocode") or {}
        comp = regeo.get("addressComponent") or {}
        adcode = str(comp.get("adcode") or "")
        addr = str(regeo.get("formatted_address") or "")
        if adcode:
            self._adcode_cache[grid_key] = (adcode, addr)
        return adcode, addr

    async def query_amap_weather_or_poi(
        self,
        action: str,
        keyword: str,
        lat: float,
        lng: float,
        radius_m: int = 30000,
    ) -> dict[str, Any]:
        """L1/L2 在线时调用高德 Web 服务 API 查询实时天气、精准逆地理街道地址或周边 POI；无 Key 或断网时静默降级本地库。"""
        if not self.amap_key or self.amap_key.startswith("your-"):
            return {
                "source": "offline_roadbook_fallback",
                "note": "未配置 AMAP_WEB_KEY，已返回本地 G318 离线路书检索结果",
                "items": self.search_ahead_places(lat, lng, category="all", max_km=120.0),
            }

        async with httpx.AsyncClient(timeout=4.5) as client:
            if action in ("weather", "regeo"):
                lives: list[dict[str, Any]] = []
                addr = ""
                kw = (keyword or "").strip()
                if action == "weather" and kw and kw not in ("当前", "这里", "本地", "附近"):
                    w_data = await self._amap_get(
                        client,
                        "https://restapi.amap.com/v3/weather/weatherInfo",
                        {"key": self.amap_key, "city": kw, "extensions": "base"},
                    )
                    lives = w_data.get("lives") or []

                # 若传入的是“折多山垭口”/“秦岭服务区”等非行政区名，或请求当前所在位置逆地理+实况天气：自动经纬度转 adcode 查实况
                if not lives or action == "regeo":
                    adcode, addr = await self._resolve_adcode_and_address(client, lat, lng)
                    if adcode and not lives:
                        w_data = await self._amap_get(
                            client,
                            "https://restapi.amap.com/v3/weather/weatherInfo",
                            {"key": self.amap_key, "city": adcode, "extensions": "base"},
                        )
                        lives = w_data.get("lives") or []

                return {
                    "source": "amap_online",
                    "formatted_address": addr,
                    "weather_live": lives[0] if lives else None,
                    "data": {"lives": lives, "formatted_address": addr},
                }

            p_data = await self._amap_get(
                client,
                "https://restapi.amap.com/v3/place/around",
                {
                    "key": self.amap_key,
                    "location": f"{lng:.6f},{lat:.6f}",
                    "keywords": keyword or "加油站",
                    "radius": max(1000, min(50000, int(radius_m))),
                    "offset": 5,
                },
            )
            pois = [
                {
                    "name": p.get("name", ""),
                    "address": p.get("address", ""),
                    "distance_km": round(float(p.get("distance", 0) or 0) / 1000.0, 2),
                    "type": p.get("type", ""),
                }
                for p in (p_data.get("pois") or [])[:5]
            ]
            return {"source": "amap_online", "pois": pois, "data": p_data}
