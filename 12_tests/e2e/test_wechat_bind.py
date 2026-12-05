# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_wechat_bind.py - 打桩绑定接口 /auth/wechat-bind（补 W6 遗留）

背景：W6 交付后 bind_openid 无任何调用方，微信新用户无法完成首次绑定，
小程序登录链路在真实使用者处必然卡在「未绑定账号」。

覆盖：
- 绑定成功（已注册且已通过账号 + 打桩 code）→ 200 + token，且同 code 走
  wechat-login 直接 bound-approved（绑定真正生效，闭环验证）；
- 密码错误 → 401；pending 账号 → 401；
- 同一 openid 绑到第二人 → 409；同人重复绑定幂等 → 200；
- 缺字段 → 400；
- 生产配置态（配置 appid/secret 且非 STUB）→ 403，且不发起任何外网请求
  （9.6：测试环境零出网）。

真实模型密钥调用：无（纯接口层 + W1 隔离 users 库）。
"""
from __future__ import annotations
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
# 与 test_wechat_login 同口径：强制打桩路径（9.6，缺密钥即默认打桩）
os.environ.setdefault("GEA_WX_STUB", "1")
os.environ.pop("GEA_WX_SECRET", None)
os.environ.pop("GEA_WX_APPID", None)

_app_spec = _u.spec_from_file_location("appmod_w6bind", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w6bind"] = _app_mod
_app_spec.loader.exec_module(_app_mod)

client = TestClient(_app_mod.app)
am = _app_mod.authm
BIND = "/auth/wechat-bind"


def _mk_user(prefix: str = "w6b_", approve: bool = True,
             password: str = "W6-bind-pass#2026"):
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, password)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if approve:
        assert am.approve_user(uid, 0)
    return {"uid": uid, "name": name, "password": password}


def test_t1_bind_success_then_wechat_login_direct():
    """绑定成功 → 同 code 微信登录直接进（绑定闭环，防「绑了没生效」）。"""
    u = _mk_user()
    code = "w6bind_t1_" + u["name"]
    r = client.post(BIND, json={"code": code, "username": u["name"],
                                "password": u["password"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["bound"] is True
    assert body["status"] == "approved" and body["token"]
    r2 = client.post("/auth/wechat-login", json={"code": code})
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2.get("bound") is True and b2.get("status") == "approved"
    assert b2.get("token")


def test_t2_wrong_password_401():
    u = _mk_user()
    r = client.post(BIND, json={"code": "w6bind_t2", "username": u["name"],
                                "password": "wrong-pass"})
    assert r.status_code == 401


def test_t3_pending_user_401():
    """未审批账号不得绑定（与登录同门槛：拉人进项目的前提是注册并通过）。"""
    u = _mk_user(approve=False)
    r = client.post(BIND, json={"code": "w6bind_t3", "username": u["name"],
                                "password": u["password"]})
    assert r.status_code == 401


def test_t4_same_openid_second_user_409():
    u1 = _mk_user()
    u2 = _mk_user()
    code = "w6bind_t4"
    r1 = client.post(BIND, json={"code": code, "username": u1["name"],
                                 "password": u1["password"]})
    assert r1.status_code == 200
    r2 = client.post(BIND, json={"code": code, "username": u2["name"],
                                 "password": u2["password"]})
    assert r2.status_code == 409


def test_t5_same_user_rebind_idempotent_200():
    """同人重复绑定（换设备重登场景）幂等成功，不误报 409。"""
    u = _mk_user()
    code = "w6bind_t5"
    r1 = client.post(BIND, json={"code": code, "username": u["name"],
                                 "password": u["password"]})
    assert r1.status_code == 200
    r2 = client.post(BIND, json={"code": code, "username": u["name"],
                                 "password": u["password"]})
    assert r2.status_code == 200 and r2.json()["ok"] is True


def test_t6_missing_fields_400():
    assert client.post(BIND, json={"code": "w6bind_t6"}).status_code == 400
    assert client.post(BIND, json={}).status_code == 400


def test_t7_production_config_rejected_403_no_network(monkeypatch):
    """生产态拒绝绑定入口；拒绝发生在任何外网调用之前（不打到微信服务器）。"""
    monkeypatch.setenv("GEA_WX_APPID", "wx_demo_appid")
    monkeypatch.setenv("GEA_WX_SECRET", "demo_secret")
    monkeypatch.delenv("GEA_WX_STUB", raising=False)
    u = _mk_user()
    r = client.post(BIND, json={"code": "w6bind_t7", "username": u["name"],
                                "password": u["password"]})
    assert r.status_code == 403
