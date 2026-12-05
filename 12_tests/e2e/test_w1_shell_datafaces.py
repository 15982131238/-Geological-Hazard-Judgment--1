# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w1_shell_datafaces.py - W1 主界面/红点的后端取数面契约（TestClient）

W1 前端（v2_ui.js）有两处直连后端的取数面，既有 e2e 未按 W1 口径断言：
- GET /api/v2/projects 出参 point_count / short_name：卡片「N个点位 · M名成员」与
  ③屏点位编号预览的取数面（project_routes.py:79-81；test_projects.py:232 的键集
  断言未含这两键）
- GET /api/v2/invitations?status=pending&limit=1 → total：邀请红点数据源
  （invite_routes.py:84-90；test_invitations.py:266 只裸调用未验 status= 过滤与
  limit 截断下 total 仍为全量口径——total 在 LIMIT/OFFSET 之前 COUNT，
  project_auth.py _list_invitations）
- 同 owner 重名 409 的 detail 契约：detail="project name already exists"
  （project_auth.py:421），前端 v2_ui.js:149 据 409 映射「已存在同名项目，请换一个名称」

全程 TestClient + 隔离 users 库（12_tests/conftest.py users_db autouse），
零出网、不触真实模型；测试账号 finally 自清理。
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w1shell", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w1shell"] = _app_mod; _app_spec.loader.exec_module(_app_mod)


def _mk_user(prefix: str) -> SimpleNamespace:
    """隔离库内建已审批用户并签发令牌（_auth_v2 回库校验，须真实已审批账号）。"""
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W1-shell-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    token = am.make_token(uid, am.normalize_role("user"), name)
    return SimpleNamespace(id=uid, username=name, token=token)


def test_w1_projects_list_card_dataface(auth_headers):
    """①卡片取数面：GET /api/v2/projects 列表项含 point_count/member_count/short_name。

    新建项目应 point_count=0、member_count=1（owner 自建成员行）——前端卡片
    「0个点位 · 1名成员」两数字的直取面（project_routes.py:79-81）。"""
    client = TestClient(_app_mod.app)
    name = "W1卡片取数面" + uuid.uuid4().hex[:6]
    r = client.post("/api/v2/projects", json={"name": name}, headers=auth_headers)
    assert r.status_code == 200, r.text
    pid = r.json()["project"]["id"]
    body = client.get("/api/v2/projects", headers=auth_headers).json()
    item = next(p for p in body["projects"] if p["id"] == pid)
    assert isinstance(item["point_count"], int) and item["point_count"] == 0, item
    assert isinstance(item["member_count"], int) and item["member_count"] == 1, item
    # short_name=点位编号前缀（③屏预览取数面）；新项目无点位，键在且为字符串即可
    assert "short_name" in item and isinstance(item["short_name"], str), item


def test_w1_badge_dataface_pending_total(auth_headers):
    """红点取数面：GET /api/v2/invitations?status=pending&limit=1 → total=全量 pending 数。

    B 无邀请 → total=0（红点不显）；A 建项目定向邀请 B → total=1 且 limit=1 只截
    invitations 行不截 total；status= 过滤生效（accepted 视角 total=0）；B 拒绝后
    total 回 0（红点回落）。"""
    client = TestClient(_app_mod.app)
    a = _mk_user("w1bfa_")   # 邀请方（finally 自清理）
    b = _mk_user("w1bfb_")   # 被邀请方
    ha = {"Authorization": "Bearer " + a.token}
    hb = {"Authorization": "Bearer " + b.token}
    try:
        r0 = client.get("/api/v2/invitations",
                        params={"status": "pending", "limit": 1}, headers=hb)
        assert r0.status_code == 200, r0.text
        assert r0.json() == {"total": 0, "invitations": []}, r0.json()

        # A 建项目 + 定向邀请 B（payload {user_id}，invite_routes.py:57）
        r = client.post("/api/v2/projects",
                        json={"name": "红点取数面" + uuid.uuid4().hex[:6]}, headers=ha)
        assert r.status_code == 200, r.text
        pid = r.json()["project"]["id"]
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": b.id}, headers=ha)
        assert r.status_code == 200, r.text
        inv_id = r.json()["invitation"]["id"]

        # 红点查询形态（v2_ui.js refreshBadge 同款）：total=1、行被 limit=1 截断
        r1 = client.get("/api/v2/invitations",
                        params={"status": "pending", "limit": 1}, headers=hb)
        body = r1.json()
        assert body["total"] == 1, body
        assert len(body["invitations"]) <= 1, body
        assert body["invitations"][0]["status"] == "pending", body

        # status= 过滤生效：非 pending 状态不计入红点
        r2 = client.get("/api/v2/invitations",
                        params={"status": "accepted", "limit": 1}, headers=hb)
        assert r2.json()["total"] == 0, r2.json()

        # B 拒绝后 pending 归零（红点回落，前端下次拉取即更新）
        r3 = client.post(f"/api/v2/invitations/{inv_id}/reject", headers=hb)
        assert r3.status_code == 200, r3.text
        r4 = client.get("/api/v2/invitations",
                        params={"status": "pending", "limit": 1}, headers=hb)
        assert r4.json()["total"] == 0, r4.json()
    finally:
        am = _app_mod.authm
        am.delete_user(a.id)
        am.delete_user(b.id)


def test_w1_duplicate_project_409_detail(auth_headers):
    """重名 409 契约：detail="project name already exists"（project_auth.py:421）——
    前端据 409 状态映射「已存在同名项目，请换一个名称」，detail 文案是排障面。"""
    client = TestClient(_app_mod.app)
    name = "W1重名契约" + uuid.uuid4().hex[:6]
    r1 = client.post("/api/v2/projects", json={"name": name}, headers=auth_headers)
    assert r1.status_code == 200, r1.text
    r2 = client.post("/api/v2/projects", json={"name": name}, headers=auth_headers)
    assert r2.status_code == 409, r2.text
    assert r2.json()["detail"] == "project name already exists", r2.text
