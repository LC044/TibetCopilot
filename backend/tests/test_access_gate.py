"""公网访问密码闸门 (ACCESS_PASSWORD) 自动化测试。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import auth as auth_mod
from app.config import settings
from app.main import app


@pytest.fixture(autouse=True)
def _clean_failures():
    auth_mod._failures.clear()
    yield
    auth_mod._failures.clear()


def test_gate_disabled_allows_everything(monkeypatch):
    monkeypatch.setattr(settings, "access_password", "")
    client = TestClient(app)

    status = client.get("/api/auth/status").json()
    assert status["enabled"] is False and status["authenticated"] is True
    assert client.get("/api/health").status_code == 200
    with client.websocket_connect("/ws/hud") as ws:
        assert ws.receive_json()["type"] == "telemetry_tick"


def test_gate_enabled_blocks_until_password_login(monkeypatch):
    monkeypatch.setattr(settings, "access_password", "unit-test-pass")
    client = TestClient(app)

    status = client.get("/api/auth/status").json()
    assert status["enabled"] is True and status["authenticated"] is False

    # 未登录：接口 401，首页仍可加载以便前端弹出登录闸门
    blocked = client.get("/api/health")
    assert blocked.status_code == 401
    assert blocked.json()["auth_required"] is True
    # 首页/静态资源不受闸门拦截（CI 未构建 frontend/dist 时路由不存在返回 404，因此只断言不是 401）
    assert client.get("/").status_code != 401

    # 密码错误
    wrong = client.post("/api/auth/login", json={"password": "nope"})
    assert wrong.status_code == 401

    # 密码正确：写入 HttpOnly 会话 Cookie 后放行
    ok = client.post("/api/auth/login", json={"password": "unit-test-pass"})
    assert ok.status_code == 200 and ok.json()["ok"] is True
    assert "tc_access" in ok.cookies
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/auth/status").json()["authenticated"] is True

    # 未带 Cookie 的 WebSocket 连接以 4401 拒绝；带 Cookie 正常握手
    anon = TestClient(app)
    with anon.websocket_connect("/ws/hud") as ws:
        frame = ws.receive()
        assert frame["type"] == "websocket.close"
        assert frame.get("code") == 4401
    authed = TestClient(app)
    authed.cookies = client.cookies
    with authed.websocket_connect("/ws/hud") as ws:
        assert ws.receive_json()["type"] == "telemetry_tick"


def test_gate_password_change_invalidates_old_sessions(monkeypatch):
    monkeypatch.setattr(settings, "access_password", "first-pass")
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"password": "first-pass"}).status_code == 200
    assert client.get("/api/health").status_code == 200

    monkeypatch.setattr(settings, "access_password", "second-pass")
    assert client.get("/api/health").status_code == 401


def test_gate_rate_limits_bruteforce(monkeypatch):
    monkeypatch.setattr(settings, "access_password", "unit-test-pass")
    client = TestClient(app)
    for _ in range(auth_mod.MAX_LOGIN_FAILURES):
        assert client.post("/api/auth/login", json={"password": "bad"}).status_code == 401
    limited = client.post("/api/auth/login", json={"password": "unit-test-pass"})
    assert limited.status_code == 429


def test_logout_clears_session(monkeypatch):
    monkeypatch.setattr(settings, "access_password", "unit-test-pass")
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"password": "unit-test-pass"}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/health").status_code == 401