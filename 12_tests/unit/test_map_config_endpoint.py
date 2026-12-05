# -*- coding: utf-8 -*-
"""12_tests/unit/test_map_config_endpoint.py - /api/v2/config/map 配置下发行为

定位增强（2026-10）：高德 Web Key 属前端公开凭据但仍要求登录后下发；
未配置 AMAP_JS_KEY 时 enabled=false（前端回退链静默跳过）。
"""
from __future__ import annotations
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient


def _client_with_env(monkeypatch, key=None, code=None):
    os.environ.setdefault("GEA_WX_STUB", "1")
    monkeypatch.delenv("AMAP_JS_KEY", raising=False)
    monkeypatch.delenv("AMAP_SECURITY_CODE", raising=False)
    if key is not None:
        monkeypatch.setenv("AMAP_JS_KEY", key)
    if code is not None:
        monkeypatch.setenv("AMAP_SECURITY_CODE", code)
    from importlib import util as _u
    spec = _u.spec_from_file_location("appmod_mapcfg", str(ROOT / "13_backend" / "app.py"))
    mod = _u.module_from_spec(spec)
    sys.modules["appmod_mapcfg"] = mod
    spec.loader.exec_module(mod)
    am = mod.authm
    name = "mapcfg" + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "Map-cfg-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    client = TestClient(mod.app)
    return client, am, name


def _auth_headers(client, am, name):
    ok, msg, data = am.login(name, "Map-cfg-pass#2026")
    assert ok, msg
    return {"Authorization": "Bearer " + data["token"]}


def test_a1_disabled_when_no_key(monkeypatch):
    client, am, name = _client_with_env(monkeypatch, key=None, code=None)
    r = client.get("/api/v2/config/map", headers=_auth_headers(client, am, name))
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False and body["key"] == ""


def test_b2_enabled_with_env(monkeypatch):
    client, am, name = _client_with_env(monkeypatch, key="testkey123", code="testcode")
    r = client.get("/api/v2/config/map", headers=_auth_headers(client, am, name))
    body = r.json()
    assert body["enabled"] is True and body["key"] == "testkey123"
    assert body["security_code"] == "testcode" and body["provider"] == "amap"


def test_c3_requires_auth(monkeypatch):
    client, am, name = _client_with_env(monkeypatch, key=None, code=None)
    r = client.get("/api/v2/config/map", headers={"Authorization": "Bearer invalid-token"})
    assert r.status_code == 401
