"""
TibetCopilot G318 旅游陪伴业务标准 MCP Server (基于官方 Model Context Protocol SDK v2 `MCPServer`)：
- 将川藏南线 (G318) 离线路书检索、高德沿途实况天气与周边加油站/医院 POI、跨天共同记忆写入、
  发车自检与 11 款数字人/声线/MOSS 险段切换彻底解耦为标准 MCP 工具；
- 既可作为独立 stdio / Streamable-HTTP MCP Server 直接挂载至 Open-LLM-VTuber (`conf.yaml`) 等任意开源 Agent 底座，
  亦可由车载主进程零序列化开销直接调用 (`<1ms`)。
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from .config import settings
from .memory import MemoryRecallEngine, ensure_agent_v2_schema
from .roadbook import RoadbookRepository


def create_g318_mcp_server(orchestrator: Any | None = None) -> MCPServer:
    mcp = MCPServer(
        "tibet-g318-travel-companion",
        instructions="冬季西安自驾川藏南线(G318)至拉萨车载旅游陪伴专属 MCP 工具集（离线SQLite路书 + 高德实时气象/POI + 跨天旅途记忆 + 座舱数字人操控）。",
    )

    def _repo() -> RoadbookRepository:
        if orchestrator is not None:
            return orchestrator.roadbook
        return RoadbookRepository(settings.db_path, amap_key=settings.amap_web_key)

    def _coords() -> tuple[float, float, int]:
        if orchestrator is not None:
            return (
                float(orchestrator.blackboard.lat),
                float(orchestrator.blackboard.lng),
                int(orchestrator.blackboard.trip_day),
            )
        return (34.2594, 108.9470, 1)

    @mcp.tool()
    async def search_ahead_places(
        category: str = "all",
        keyword: str = "",
        max_km: float = 60.0,
    ) -> dict[str, Any]:
        """查询当前车位周边或G318前方的加油站(gas_92)、医院(hospital)、供氧酒店(oxygen_hotel)、垭口(pass)、城镇(town)或任意高德周边POI。"""
        lat, lng, _day = _coords()
        repo = _repo()
        offline_items = repo.search_ahead_places(lat, lng, category=category, max_km=max_km)
        kw_map = {"gas_92": "加油站", "hospital": "医院", "oxygen_hotel": "酒店"}
        kw = (keyword or kw_map.get(category, "")).strip()
        amap_pois: list[dict[str, Any]] = []
        if kw and settings.amap_web_key:
            try:
                res = await repo.query_amap_weather_or_poi(
                    "poi", kw, lat, lng, radius_m=int(min(50.0, max_km) * 1000)
                )
                amap_pois = res.get("pois") or []
            except Exception:
                amap_pois = []
        return {"amap_nearby_pois": amap_pois, "g318_roadbook_ahead": offline_items[:5]}

    @mcp.tool()
    async def query_live_weather_and_location(target_city: str = "") -> dict[str, Any]:
        """查询当前车辆所在精确街道地址与当地实时天气，或查询沿途指定城市(如康定市、理塘县、林芝市、拉萨市)实时天气。"""
        lat, lng, _day = _coords()
        repo = _repo()
        city = (target_city or "").strip()
        action = "weather" if (city and city not in ("当前", "这里", "本地", "附近")) else "regeo"
        res = await repo.query_amap_weather_or_poi(action, city, lat, lng)
        return {
            "current_street_address": res.get("formatted_address") or "",
            "live_weather": res.get("weather_live"),
            "source": res.get("source"),
        }

    @mcp.tool()
    async def remember_companion_fact(category: str, mem_key: str, content: str) -> dict[str, Any]:
        """将车主的个人偏好(user_preference)、高原身体基线(health_baseline)或旅途共同梗/爱车外号(inside_joke)写入长期记忆库。"""
        _lat, _lng, day = _coords()
        if orchestrator is not None:
            recall = orchestrator.recall
        else:
            ensure_agent_v2_schema(settings.db_path, settings.trip_id)
            recall = MemoryRecallEngine(settings.db_path, settings.trip_id)
        recall.upsert_companion_memory(category=category, mem_key=mem_key, content=content, origin_day=day)
        return {"ok": True, "remembered": content}

    @mcp.tool()
    async def switch_avatar_model(avatar_id: str, voice_preset: str = "") -> dict[str, Any]:
        """切换副驾屏幕上的数字人角色模型(hiyori/hoshino_ai/senko/mao_pro/haru/natori/zhongli/gongzi/mark/wanko/moss_core)。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        args: dict[str, Any] = {"avatar_id": avatar_id}
        if voice_preset:
            args["voice_preset"] = voice_preset
        return await orchestrator.handle_cockpit_tool("switch_avatar_model", args)

    @mcp.tool()
    async def switch_voice_preset(voice_preset: str) -> dict[str, Any]:
        """切换副驾说话音色(xiaoyi/xiaoxiao/xiaoni/yunxi/yunjian/moss)。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool("switch_voice_preset", {"voice_preset": voice_preset})

    @mcp.tool()
    async def switch_companion_personality(personality: str, auto_moss_hazard: bool | None = None) -> dict[str, Any]:
        """切换聊天性格(lively_cute/gentle_healing/witty_roast/calm_veteran/moss_scifi)或险段自动MOSS接管开关。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        args: dict[str, Any] = {"personality": personality}
        if auto_moss_hazard is not None:
            args["auto_moss_hazard"] = auto_moss_hazard
        return await orchestrator.handle_cockpit_tool("switch_companion_personality", args)

    @mcp.tool()
    async def run_system_preflight_check() -> dict[str, Any]:
        """执行发车前 8 大软硬件模块就绪度自检并返回缺项摘要。"""
        if orchestrator is None:
            return {"ok": False, "error": "orchestrator_not_attached"}
        return await orchestrator.handle_cockpit_tool("run_system_preflight_check", {})

    return mcp


if __name__ == "__main__":
    create_g318_mcp_server().run()
