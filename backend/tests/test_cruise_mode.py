"""
自由巡航模式（无固定目的地，随心开车溜达）回归测试：
- 创建巡航旅程不生成规划里程碑/路线几何；
- 路书上下文返回 cruise_mode，不误报偏航、不套用 G318 里程碑与距终点里程；
- 世界状态黑板与大模型提示词切换为自由巡航语义；
- 巡航中途口头指定目的地时，动态规划可平滑切回 destinations 自驾模式。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.blackboard import WorldStateBlackboard
from app.memory import connect_memory_db  # noqa: F401  (先加载 memory 包，避免 roadbook 循环导入)
from app.roadbook import RoadbookRepository, TripManager


@pytest.mark.asyncio
async def test_cruise_mode_end_to_end(tmp_path: Path) -> None:
    db_file = tmp_path / "cruise.db"
    trips_dir = tmp_path / "trips"
    tm = TripManager(db_file, trips_dir)

    # 1. 创建自由巡航旅程（可不填目的地）
    prof = await tm.create_new_trip(
        trip_title="周末随便溜达",
        origin_name="西安",
        destination_name="",
        vehicle_name="海豹06GT",
        route_mode="cruise",
    )
    assert prof["route_mode"] == "cruise"
    assert prof["is_cruise_mode"] is True
    assert prof["destination_name"] == "自由巡航"
    assert prof["custom_milestones"] == []

    trips = tm.list_trips()
    cruise_entry = next(t for t in trips if t["trip_id"] == prof["trip_id"])
    assert cruise_entry["route_mode"] == "cruise"
    assert cruise_entry["destination_name"] == "自由巡航"

    # 2. 巡航模式下路书上下文：不套用规划走廊、不报偏航、不显示距终点
    rb = RoadbookRepository(db_file, active_trip_id=prof["trip_id"])
    rb.sync_trip_mode(prof["trip_id"], prof["route_mode"], prof["destination_name"])
    ctx = rb.get_route_context(34.26, 108.95, 420.0)
    assert ctx["cruise_mode"] is True
    assert ctx["current_section"] == "自由巡航"
    assert ctx["destination_name"] == "自由巡航"
    assert ctx["ahead"] == []
    assert ctx["nearest"] is None
    assert ctx["off_route"] is False
    assert ctx["off_route_hint"] == ""
    assert ctx["dist_to_lhasa_km"] == 0.0

    # 3. 世界状态黑板 & 大模型提示词切换为自由巡航语义
    bb = WorldStateBlackboard(trip_id=prof["trip_id"])
    bb.update_from_sensors(
        telemetry={"lat": 34.26, "lng": 108.95, "altitude_m": 420.0, "speed_kmh": 42.0, "heading_deg": 90.0},
        route_ctx=ctx,
        climb_30m=0.0,
        network_tier="L1",
        rtt_ms=50,
        quiet_remaining_min=0,
        last_user_active_mono=0.0,
    )
    assert bb.is_cruise_mode is True
    assert bb.destination_name == "自由巡航"
    prompt_block = bb.to_prompt_block()
    assert "自由巡航" in prompt_block
    assert "距自由巡航" not in prompt_block

    # 4. 巡航中途口头指定目的地后，自动切回目的地自驾模式
    updated = await tm.apply_dynamic_itinerary(
        trip_id=prof["trip_id"],
        waypoints=[
            {"name": "西安", "lat": 34.26, "lng": 108.95},
            {"name": "成都", "lat": 30.57, "lng": 104.06},
        ],
        mode="replace_route",
        destination_name="成都",
    )
    assert updated["route_mode"] == "custom"
    assert updated["is_cruise_mode"] is False
    assert updated["destination_name"] == "成都"
    assert updated["custom_milestone_count"] == 2

    rb.sync_trip_mode(updated["trip_id"], updated["route_mode"], updated["destination_name"])
    ctx_route = rb.get_route_context(34.26, 108.95, 420.0)
    assert ctx_route["cruise_mode"] is False

    # 5. 也可手动把已有旅程切换为自由巡航模式
    switched = tm.update_trip_profile(prof["trip_id"], {"route_mode": "cruise", "destination_name": "忽略"})
    assert switched["route_mode"] == "cruise"
    assert switched["destination_name"] == "自由巡航"
    assert switched["is_cruise_mode"] is True