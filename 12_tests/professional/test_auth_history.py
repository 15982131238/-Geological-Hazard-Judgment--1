# -*- coding: utf-8 -*-
"""
12_tests/professional/test_auth_history.py - 用户系统回归测试
注册→待审→管理员审批→登录→分用户历史→权限→驳回 全链路
零新依赖：PBKDF2 密码 + HMAC 令牌（等效 JWT）

W1：全部经 conftest 的 users_db 隔离库执行；测试用户（含测试管理员
testadmin）用 fixture 创建/清理（只清理本模块登记名单内的用户），
不直连、不清理现网 users 库。
真实 admin 账号不动（密码由用户掌握），另建独立测试管理员 testadmin
供审批流程使用。
"""
from __future__ import annotations
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from importlib import util as _u
_s = _u.spec_from_file_location("app_au", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_au"] = app
_s.loader.exec_module(app)

import pytest
from fastapi.testclient import TestClient
_client = None


@pytest.fixture(scope="module")
def c():
    global _client
    if _client is None:
        _client = TestClient(app.app)
    return _client


TEST_ADMIN = "testadmin"
TEST_ADMIN_PW = "TestAdmin#123"
# init_db 内置管理员（env ADMIN_USERNAME，默认 admin），fixture 清理时保留
_BUILTIN_ADMINS = {os.environ.get("ADMIN_USERNAME", "admin").strip() or "admin"}
# 本模块创建的全部测试用户名（登记名单）：purge 只删名单内用户（评审 #5），
# 不碰共享隔离库内其他模块的账号（conftest v2_user 的 w1u_* 等），避免顺序耦合
_OWNED_USERS = {TEST_ADMIN, "reg1", "uA1", "uB1", "uC1"}


def _authm():
    return app.authm


def _uid_of(username: str) -> int:
    rows = [u for u in _authm().list_users() if u["username"] == username]
    assert rows, f"用户不存在: {username}"
    return rows[0]["id"]


def _purge_test_users():
    """清理本模块测试用户与历史：走 auth_module API（delete_user 连带清
    history/login_logs）。只删 _OWNED_USERS 登记名单内的用户（评审 #5），
    保留内置管理员与其他模块在共享隔离库内的账号。"""
    am = _authm()
    for u in am.list_users():
        if u["username"] in _OWNED_USERS:
            am.delete_user(u["id"])


@pytest.fixture()
def test_admin(users_db):
    """fixture 创建/清理测试用户：注册 testadmin → 审批 → 升 admin；
    测试结束清理全部测试用户。只动 users_db 隔离库。"""
    _purge_test_users()
    ok, msg = _authm().register(TEST_ADMIN, TEST_ADMIN_PW, display_name="测试管理员")
    assert ok, msg
    uid = _uid_of(TEST_ADMIN)
    assert _authm().approve_user(uid, 0)
    ok, msg = _authm().admin_update_user(uid, {"role": "admin"})
    assert ok, msg
    yield uid
    _purge_test_users()


def test_full_flow(c, test_admin):
    # 注册 → 待审
    r = c.post("/auth/register", json={"username": "reg1", "password": "pass12345", "org": "交通局"})
    assert r.json()["ok"] is True
    assert "等待管理员审核" in r.json()["message"]
    # 待审不能登录
    r = c.post("/auth/login", json={"username": "reg1", "password": "pass12345"})
    assert r.json()["ok"] is False and "待管理员审核" in r.json()["message"]
    # admin 登录
    admin = c.post("/auth/login", json={"username": TEST_ADMIN, "password": TEST_ADMIN_PW})
    assert admin.json()["ok"] is True
    H = {"Authorization": "Bearer " + admin.json()["data"]["token"]}
    # 审批
    users = c.get("/admin/users", headers=H).json()["users"]
    uid = [u_["id"] for u_ in users if u_["username"] == "reg1"][0]
    assert c.post(f"/admin/users/{uid}/approve", headers=H).status_code == 200
    # 登录成功
    lk = c.post("/auth/login", json={"username": "reg1", "password": "pass12345"})
    assert lk.json()["ok"] is True and lk.json()["data"]["user"]["role"] in ("member", "user")
    HU = {"Authorization": "Bearer " + lk.json()["data"]["token"]}
    # 分用户历史
    r = c.post("/history", headers=HU, json={"description": "边坡A", "image_count": 1,
                                             "hazards": ["崩塌"], "emergency_level": "E2", "result": {"summary": "s"}})
    assert r.json()["ok"] is True
    hist = c.get("/history", headers=HU).json()["history"]
    assert len(hist) == 1 and hist[0]["description"] == "边坡A"
    # 游客无 token → 401
    assert c.get("/history").status_code == 401
    # 非管理员访问后台 → 403
    assert c.get("/admin/users", headers=HU).status_code == 403
    # 使用统计
    st = c.get("/admin/stats", headers=H).json()
    assert st["total_users"] >= 2 and st["total_usage"] >= 1
    # 驳回后不能登录
    assert c.post(f"/admin/users/{uid}/reject", headers=H).status_code == 200
    r = c.post("/auth/login", json={"username": "reg1", "password": "pass12345"})
    assert r.json()["ok"] is False


def test_user_history_isolated(c, test_admin):
    """两个用户的历史互不可见。"""
    for name in ("uA1", "uB1"):
        c.post("/auth/register", json={"username": name, "password": "pass12345"})
    H = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": TEST_ADMIN, "password": TEST_ADMIN_PW}).json()["data"]["token"]}
    for name in ("uA1", "uB1"):
        uid = [u_["id"] for u_ in c.get("/admin/users", headers=H).json()["users"] if u_["username"] == name][0]
        c.post(f"/admin/users/{uid}/approve", headers=H)
    ta = c.post("/auth/login", json={"username": "uA1", "password": "pass12345"}).json()["data"]["token"]
    tb = c.post("/auth/login", json={"username": "uB1", "password": "pass12345"}).json()["data"]["token"]
    c.post("/history", headers={"Authorization": "Bearer " + ta},
           json={"description": "A的记录", "result": {}})
    c.post("/history", headers={"Authorization": "Bearer " + tb},
           json={"description": "B的记录", "result": {}})
    ha = c.get("/history", headers={"Authorization": "Bearer " + ta}).json()["history"]
    hb = c.get("/history", headers={"Authorization": "Bearer " + tb}).json()["history"]
    assert [h["description"] for h in ha] == ["A的记录"]
    assert [h["description"] for h in hb] == ["B的记录"]


def test_password_hashed_not_plain(c, test_admin, users_db):
    """密码不得明文存储（PBKDF2）。用户在本测试内经 fixture/API 自建自足。"""
    assert c.post("/auth/register", json={"username": "uA1", "password": "pass12345"}).json()["ok"] is True
    H = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": TEST_ADMIN, "password": TEST_ADMIN_PW}).json()["data"]["token"]}
    uid = [u_["id"] for u_ in c.get("/admin/users", headers=H).json()["users"] if u_["username"] == "uA1"][0]
    assert c.post(f"/admin/users/{uid}/approve", headers=H).status_code == 200
    con = sqlite3.connect(str(users_db))
    row = con.execute("SELECT password_hash FROM users WHERE username='uA1'").fetchone()
    con.close()
    assert row and "pass12345" not in row[0] and len(row[0]) == 64


def test_history_delete_and_clear(c, test_admin):
    """单条删除 + 清空全部：删除即从本地 SQLite 文件移除，不可恢复。"""
    for name in ("uC1",):
        c.post("/auth/register", json={"username": name, "password": "pass12345"})
    H = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": TEST_ADMIN, "password": TEST_ADMIN_PW}).json()["data"]["token"]}
    uid = [u_["id"] for u_ in c.get("/admin/users", headers=H).json()["users"] if u_["username"] == "uC1"][0]
    c.post(f"/admin/users/{uid}/approve", headers=H)
    HU = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": "uC1", "password": "pass12345"}).json()["data"]["token"]}
    for i in range(3):
        c.post("/history", headers=HU, json={"description": f"记录{i}", "result": {}})
    hist = c.get("/history", headers=HU).json()["history"]
    assert len(hist) == 3
    # 单条删除
    hid = hist[0]["id"]
    assert c.delete(f"/history/{hid}", headers=HU).json()["ok"] is True
    assert c.delete(f"/history/{hid}", headers=HU).status_code == 404  # 已删除，不可再删
    assert len(c.get("/history", headers=HU).json()["history"]) == 2
    # 清空全部
    r = c.delete("/history", headers=HU).json()
    assert r["ok"] is True and r["deleted"] == 2
    assert c.get("/history", headers=HU).json()["history"] == []
    # 未登录 → 401
    assert c.delete("/history").status_code == 401
