# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_task_access.py - W3 任务归属三元判定 + create 归属（验收 A3/A4）

覆盖工单 W3 ②③（决策 #13/#14/#15/#16/#17）：
- A3 三元判定四类逐一断言：
  1) 个人任务（project_id NULL 且 owner_uid>0）：他人访问 → 404（含全局 admin，
     决策 #15「仅 owner_uid==uid」）；owner → 200
  2) 未归属任务（project_id NULL 且 owner_uid==0）：非 admin → 404、admin 读 →
     200、admin 写 → 403（决策 #14「仅全局 admin 可 read」）
  3) 项目任务：非成员 → 404；archived 成员写 → 403（读 200）；deleted 项目 → 404
  4) 缺失任务 → 404
- A4 create 归属（决策 #13/#17）：submitter_id 客户端传参被忽略（owner_uid/
  submitter_id 一律令牌派生）；带 project_id 且非成员 → 404；成员 → 200 且
  归属行落 project_tasks 索引；project_id 非法 → 400

未归属任务经 V2_AUTH=off（决策 #9 本地调试开关）构造——strict 下 create 归属
一律令牌派生，owner_uid=0 只能来自存量迁移。所有 /api/v2 请求携带
Authorization: Bearer 头；全程规则化端点，不触真实模型。
"""
from __future__ import annotations
import sqlite3
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w3acc", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w3acc"] = _app_mod; _app_spec.loader.exec_module(_app_mod)


def _project_auth():
    return sys.modules.get("project_auth")


def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W3-acc-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _users_db() -> Path:
    return Path(_app_mod.authm.USERS_DB)


def _add_member(users_db, pid, uid) -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?, 'member', 'active', datetime('now'))", (pid, uid))
        conn.commit()
    finally:
        conn.close()


def _mk_project(client, headers) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": "w3t项目" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _point_id(client: TestClient, headers, pid: int) -> int:
    """W2① 起「项目内建单必挂点位」：前置夹具建一个点位并返回其 id
    （本文件断言不涉点位数，仅满足建单契约）。"""
    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": 30.0, "lng": 103.0}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]["id"]


def _create_task(client, headers, **extra) -> str:
    payload = {"image_hashes": ["w3th" + uuid.uuid4().hex[:12] + "0" * 47]}
    payload.update(extra)
    if payload.get("project_id") and not payload.get("point_id"):
        payload["point_id"] = _point_id(client, headers, payload["project_id"])   # W2①
    r = client.post("/api/v2/analysis-tasks", json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


# ====== A3-1：个人任务仅 owner（含 admin 也 404，决策 #15） ======

def test_a3_personal_task_only_owner(auth_headers):
    owner = _mk_user("w3po_")
    other = _mk_user("w3pt_")
    admin = _mk_user("w3pa_", role="admin")
    client = TestClient(_app_mod.app)
    try:
        tid = _create_task(client, owner.headers)   # 个人任务（无 project_id）
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=owner.headers).status_code == 200
        # 他人（含全局 admin）→ 404（不可见，决策 #15/#16）
        for h in (other.headers, admin.headers, auth_headers):
            assert client.get(f"/api/v2/analysis-tasks/{tid}",
                              headers=h).status_code == 404
            r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=h)
            assert r.status_code == 404, r.text
    finally:
        _app_mod.authm.delete_user(owner.id)
        _app_mod.authm.delete_user(other.id)
        _app_mod.authm.delete_user(admin.id)


# ====== A3-2：未归属任务（owner_uid==0）仅全局 admin 只读（决策 #14） ======

def test_a3_orphan_task_admin_readonly(monkeypatch):
    member = _mk_user("w3om_")
    admin = _mk_user("w3oa_", role="admin")
    client = TestClient(_app_mod.app)
    pa = _project_auth()
    tid = ""
    try:
        # 构造未归属存量：V2_AUTH=off 匿名 create（owner_uid=0，决策 #9/#13）
        monkeypatch.setattr(pa, "AUTH_MODE", "off")
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w3oh" + "0" * 56]}, headers={})
        assert r.status_code == 200, r.text
        tid = r.json()["task_id"]
        assert r.json()["owner_uid"] == 0, r.json()
        monkeypatch.setattr(pa, "AUTH_MODE", "strict")
        # 非 admin → 404；admin 读 → 200；admin 写 → 403（未归属只读）
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=member.headers).status_code == 404
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=admin.headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=admin.headers)
        assert r.status_code == 403, r.text
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                         json={"status": "CANCELLED"}, headers=admin.headers)
        assert r.status_code == 403, r.text
    finally:
        monkeypatch.setattr(pa, "AUTH_MODE", "strict")
        if tid:
            p = ROOT / "17_运行数据" / "tasks" / f"{tid}.json"
            if p.exists():
                p.unlink()
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(admin.id)


# ====== A3-3：项目任务（非成员 404 / archived 写 403 / deleted 404） ======

def test_a3_project_task_non_member_archived_deleted(auth_headers):
    outsider = _mk_user("w3pn_")
    member = _mk_user("w3pm_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    tid = ""
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(udb, pid, member.id)
        tid = _create_task(client, auth_headers, project_id=pid)
        # 非成员 → 404（读/写均不可见，决策 #16）
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=outsider.headers).status_code == 404
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                        json={"x": 1}, headers=outsider.headers)
        assert r.status_code == 404, r.text
        # 成员（active）：读 200、写 403（非创建者/owner，handler 细分）
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=member.headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                        json={"x": 1}, headers=member.headers)
        assert r.status_code == 403, r.text
        # archived：成员读 200、写 403（工单 A3「archived 成员写→403」）
        r = client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                         headers=auth_headers)
        assert r.status_code == 200, r.text
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=member.headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                        json={"x": 2}, headers=member.headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=member.headers)
        assert r.status_code == 403, r.text
        # deleted 项目：成员/owner 均 → 404
        r = client.delete(f"/api/v2/projects/{pid}", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=member.headers).status_code == 404
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=auth_headers).status_code == 404
    finally:
        if tid:
            p = ROOT / "17_运行数据" / "tasks" / f"{tid}.json"
            if p.exists():
                p.unlink()
        _app_mod.authm.delete_user(outsider.id)
        _app_mod.authm.delete_user(member.id)


# ====== A3-4：缺失任务 404 ======

def test_a3_missing_task_404(auth_headers):
    client = TestClient(_app_mod.app)
    assert client.get("/api/v2/analysis-tasks/w3_no_such_task",
                      headers=auth_headers).status_code == 404


# ====== A4：create 归属（决策 #13/#17） ======

def test_a4_create_ownership_from_token(auth_headers, v2_user):
    """submitter_id 客户端传参被忽略：owner_uid==token.uid、submitter_id==令牌用户名。"""
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": ["w3ah" + "0" * 56],
                          "submitter_id": "伪造提交人-not-trusted",
                          "owner_uid": 999999},
                    headers=auth_headers)
    assert r.status_code == 200, r.text
    task = r.json()
    try:
        assert task["owner_uid"] == v2_user.id, task
        assert task["submitter_id"] == v2_user.username, task
    finally:
        p = ROOT / "17_运行数据" / "tasks" / f"{task['task_id']}.json"
        if p.exists():
            p.unlink()


def test_a4_create_with_project_membership(auth_headers, users_db):
    """带 project_id：非成员 → 404（决策 #17）；成员 → 200 且落 project_tasks 索引；
    非法 project_id → 400。"""
    member = _mk_user("w3cm_")
    outsider = _mk_user("w3co_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    tids = []
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(udb, pid, member.id)
        # 非成员 → 404
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w3c1" + "0" * 56], "project_id": pid},
                        headers=outsider.headers)
        assert r.status_code == 404, r.text
        # 非法 project_id → 400
        for bad in ("abc", 0, -3):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": ["w3c2" + "0" * 56], "project_id": bad},
                            headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
        # 成员 → 200：project_id 落任务与索引
        tid = _create_task(client, member.headers, project_id=pid)
        tids.append(tid)
        task = client.get(f"/api/v2/analysis-tasks/{tid}", headers=member.headers).json()
        assert task["project_id"] == pid and task["owner_uid"] == member.id, task
        body = client.get(f"/api/v2/projects/{pid}/tasks", headers=auth_headers).json()
        assert body["total"] == 1 and body["tasks"][0]["task_id"] == tid, body
        conn = sqlite3.connect(str(users_db))
        try:
            row = conn.execute(
                "SELECT project_id, owner_uid FROM project_tasks WHERE task_id=?",
                (tid,)).fetchone()
        finally:
            conn.close()
        assert row is not None and int(row[0]) == pid and int(row[1]) == member.id, row
    finally:
        for tid in tids:
            p = ROOT / "17_运行数据" / "tasks" / f"{tid}.json"
            if p.exists():
                p.unlink()
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(outsider.id)
