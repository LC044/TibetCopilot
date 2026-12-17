from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.brain.llm_router import LLMRouterManager
from app.config import Settings
from app.main import app


def test_multi_connection_pool_crud_and_5_scenario_binding(tmp_path: Path) -> None:
    cfg = Settings(_env_file=None)
    router = LLMRouterManager(cfg, store_path=tmp_path / "llm_routing.json")

    # 1. 添加 3 个不同的 AI 连接（DeepSeek 文本主力、阿里百炼多模态视觉、局域网 4090 Ollama）
    c_ds = router.upsert_connection(
        {
            "name": "DeepSeek 对话主力",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-deepseek-secret-11112222",
            "default_model": "deepseek-chat",
            "models": ["deepseek-chat", "deepseek-reasoner"],
            "supports_vision": False,
        }
    )
    c_vl = router.upsert_connection(
        {
            "name": "百炼千问视觉",
            "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "api_key": "sk-bailian-secret-33334444",
            "default_model": "qwen-vl-max",
            "models": ["qwen-vl-max", "qwen-turbo"],
            "supports_vision": True,
        }
    )
    c_lan = router.upsert_connection(
        {
            "name": "家里4090局域网Ollama",
            "base_url": "http://192.168.1.88:11434/v1",
            "default_model": "qwen3.5:9b",
            "models": ["qwen3.5:9b", "qwen3.5:4b"],
            "supports_vision": True,
        }
    )

    # 2. 为 5 个不同行车场景分别绑定不同的连接与指定模型（含同一连接不同模型复用）
    router.update_from_payload(
        {
            "slots": {
                "chat": {"mode": "cloud", "connection_id": c_ds["id"], "model": "deepseek-chat"},
                "vision": {"mode": "custom", "connection_id": c_vl["id"], "model": "qwen-vl-max"},
                "background": {"mode": "custom", "connection_id": c_vl["id"], "model": "qwen-turbo"},
                "scout": {"mode": "custom", "connection_id": c_lan["id"], "model": "qwen3.5:4b"},
                "offline": {"connection_id": c_lan["id"], "model": "qwen3.5:9b", "first_token_timeout_sec": 3.5},
            }
        }
    )

    ep_chat = router.resolve_cloud_endpoint("chat", "L1")
    ep_vis = router.resolve_cloud_endpoint("vision", "L1")
    ep_bg = router.resolve_cloud_endpoint("background", "L1")
    ep_sc = router.resolve_scout_endpoint("L1")
    ep_off = router.resolve_local_endpoint("chat")

    assert ep_chat is not None and ep_chat.model == "deepseek-chat" and ep_chat.api_key == "sk-deepseek-secret-11112222"
    assert ep_vis is not None and ep_vis.model == "qwen-vl-max" and ep_vis.api_key == "sk-bailian-secret-33334444"
    assert ep_bg is not None and ep_bg.model == "qwen-turbo" and ep_bg.api_key == "sk-bailian-secret-33334444"
    assert ep_sc.model == "qwen3.5:4b" and "192.168.1.88:11434" in ep_sc.base_url and ep_sc.is_local is True
    assert ep_off.model == "qwen3.5:9b" and "192.168.1.88:11434" in ep_off.base_url

    # 3. 修改连接密钥（先留空保留原密钥，再更新密钥 -> 所有绑定该连接的场景立即自动热更新）
    router.upsert_connection({"id": c_vl["id"], "name": "百炼千问Pro", "base_url": c_vl["base_url"], "api_key": ""})
    assert router.resolve_cloud_endpoint("vision", "L1").api_key == "sk-bailian-secret-33334444"

    router.upsert_connection(
        {"id": c_vl["id"], "name": "百炼千问Pro", "base_url": c_vl["base_url"], "api_key": "sk-bailian-rotated-99990000"}
    )
    assert router.resolve_cloud_endpoint("vision", "L1").api_key == "sk-bailian-rotated-99990000"
    assert router.resolve_cloud_endpoint("background", "L1").api_key == "sk-bailian-rotated-99990000"

    # 4. 删除某个连接 -> 绑定该连接的场景自动安全回退，绝不崩溃
    assert router.delete_connection(c_ds["id"]) is True
    assert router.resolve_cloud_endpoint("chat", "L1") is None


def test_engines_and_connections_http_hot_reload_api() -> None:
    with TestClient(app) as client:
        # 1. 查询并热更新 ASR / TTS / 高德 API 配置
        r0 = client.get("/api/engines/config")
        assert r0.status_code == 200
        body0 = r0.json()
        assert body0["ok"] is True
        assert "asr" in body0 and "tts" in body0 and "external_apis" in body0

        orig_tts_engine = body0["tts"]["preferred_engine"]
        orig_gtcrn = body0["asr"]["enable_gtcrn_denoiser"]

        try:
            r_up = client.post(
                "/api/engines/config",
                json={
                    "asr": {"enable_gtcrn_denoiser": False},
                    "tts": {"preferred_engine": "local_offline", "edge_timeout_sec": 1.8},
                },
            )
            assert r_up.status_code == 200
            up_body = r_up.json()
            assert up_body["ok"] is True
            assert up_body["asr"]["enable_gtcrn_denoiser"] is False
            assert up_body["tts"]["preferred_engine"] == "local_offline"
            assert up_body["tts"]["edge_timeout_sec"] == 1.8

            # 2. 验证连接池 REST CRUD 接口
            r_conn = client.post(
                "/api/llm/connections",
                json={
                    "name": "临时测试连接",
                    "base_url": "https://api.siliconflow.cn/v1",
                    "api_key": "sk-temp-test-key-12345678",
                    "default_model": "Qwen/Qwen2.5-7B-Instruct",
                },
            )
            assert r_conn.status_code == 200
            new_cid = r_conn.json()["connection"]["id"]
            assert any(c["id"] == new_cid for c in r_conn.json()["connections"])

            r_del = client.delete(f"/api/llm/connections/{new_cid}")
            assert r_del.status_code == 200 and r_del.json()["ok"] is True
        finally:
            client.post(
                "/api/engines/config",
                json={
                    "asr": {"enable_gtcrn_denoiser": orig_gtcrn},
                    "tts": {"preferred_engine": orig_tts_engine, "edge_timeout_sec": 1.35},
                },
            )
