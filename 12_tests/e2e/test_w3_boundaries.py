# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w3_boundaries.py - W3 边界与异常补充（验收 A2/A3/A4/A5/A6）

在 test_task_access.py / test_projects.py 的正面用例之外补齐可判定的边界/异常：
- A2 全路由鉴权：运行时 31 条（app_v2 20 + project_routes 11 含 GET /my-tasks
  【补缺 #R9】，18+N）逐条无 Authorization 头 → 401；伪造令牌/未审批用户/
  已删用户令牌 → 401
- A3 归属三元补充：个人任务他人写路径（additional-data/PATCH status）→ 404；
  被移出成员对项目任务 → 404；archived 项目 admin 写 → 403（决策 #50「admin
  同样受限」）；项目语境 member 连自己创建的记录 review 也 → 403（决策 #26）；
  project_tasks 缺行兜底补行（方案 7.3 第 2 条）
- A4 create 补充：project_id 指向软删项目 → 404；admin 非成员建单旁路 → 200
  （决策 #50）；project_id 空串按个人任务处理
- A5 成员/转让补充：member 无管理面（403）；patch_member 值先于身份（400 优先
  403）、patch_project 身份先于值（403 优先 400）；transfer_to 非法值 → 400 且
  不留半态；archived 项目成员操作 403 / 退出 200
- A6 列表参数校验：scope/order 非法 → 400；scope=owner/member 分面正确
- 并发写：双线程转让不撕裂（恒恰一个 owner 成员行且== projects.owner_id）；
  并发建单后 project_tasks 行数==建单数==列表 total（A6 条数契约）

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 或 _mk_user 自签令牌）；未认证矩阵用例显式传 headers={}。全程规则化
端点，不触真实模型。
"""
from __future__ import annotations
import re
import json
import sqlite3
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w3bnd", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w3bnd"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"
_V2_PREFIX = "/api/v2"
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# 工单 W3 的 11 条项目路由（方案 7.2）；A2「18+N 条全部鉴权」的 N 判定面
_PROJECT_ROUTES = {
    ("POST", "/api/v2/projects"),
    ("GET", "/api/v2/projects"),
    ("GET", "/api/v2/projects/{pid}"),
    ("PATCH", "/api/v2/projects/{pid}"),
    ("DELETE", "/api/v2/projects/{pid}"),
    ("GET", "/api/v2/projects/{pid}/members"),
    ("PATCH", "/api/v2/projects/{pid}/members/{uid}"),
    ("DELETE", "/api/v2/projects/{pid}/members/{uid}"),
    ("POST", "/api/v2/projects/{pid}/leave"),
    ("GET", "/api/v2/projects/{pid}/tasks"),
    ("GET", "/api/v2/my-tasks"),   # 【补缺 #R9】个人空间记录列表
}
# 20 条 app_v2 路由 + 11 条项目路由 = 31（方案 7.2 契约只增不减）
_ROUTE_FLOOR = 30


def _mk_user(prefix: str, role: str = "user", approve: bool = True):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W3-bnd-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if approve:
        assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _users_db() -> Path:
    return Path(_app_mod.authm.USERS_DB)


def _add_member(users_db, pid, uid, role: str = "member") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?, 'active', datetime('now'))", (pid, uid, role))
        conn.commit()
    finally:
        conn.close()


def _mk_project(client, headers, tag: str = "w3b") -> int:
    r = client.post("/api/v2/projects",
                    json={"name": f"{tag}项目" + uuid.uuid4().hex[:8]}, headers=headers)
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
    payload = {"image_hashes": ["w3bh" + uuid.uuid4().hex[:12] + "0" * 47]}
    payload.update(extra)
    if payload.get("project_id") and not payload.get("point_id"):
        payload["point_id"] = _point_id(client, headers, payload["project_id"])   # W2①
    r = client.post("/api/v2/analysis-tasks", json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _task_file(tid: str) -> Path:
    return TASK_DIR / f"{tid}.json"


def _cleanup(*tids) -> None:
    for tid in tids:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def _owner_id(users_db, pid) -> int:
    conn = sqlite3.connect(str(users_db))
    try:
        row = conn.execute("SELECT owner_id FROM projects WHERE id=?", (pid,)).fetchone()
        return int(row[0])
    finally:
        conn.close()


def _member_rows(users_db, pid) -> list:
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT user_id, role, status FROM project_members WHERE project_id=? ORDER BY id",
            (pid,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _index_rows(users_db, pid) -> list:
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT task_id, project_id, owner_uid, status, point_id FROM project_tasks"
            " WHERE project_id=? ORDER BY created_at, task_id", (pid,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ====== A2：全路由鉴权（无头 401 + 令牌失效 401） ======

def test_a2_all_v2_routes_reject_missing_auth():
    """运行时全部 /api/v2 路由（18+N，实测 30）逐条无 Authorization 头 → 401：
    guard 先于业务/参数校验（含 multipart uploads 与带 body 的写路由）。"""
    client = TestClient(_app_mod.app)
    routes = set()
    for r in _app_mod.app.routes:
        path = getattr(r, "path", "")
        for m in (getattr(r, "methods", None) or set()) & set(_METHODS):
            if path.startswith(_V2_PREFIX):
                routes.add((m, path))
    assert len(routes) >= _ROUTE_FLOOR, sorted(routes)
    assert _PROJECT_ROUTES <= routes, sorted(_PROJECT_ROUTES - routes)
    non_401 = []
    for m, p in sorted(routes):
        filled = re.sub(r"\{[^}]+\}", "1", p)
        kwargs = {"headers": {}}
        if m in ("POST", "PUT", "PATCH"):
            kwargs["json"] = {}
        resp = getattr(client, m.lower())(filled, **kwargs)
        if resp.status_code != 401:
            non_401.append((m, p, resp.status_code, resp.text[:80]))
    assert not non_401, non_401


def test_a2_invalid_or_unusable_tokens_rejected():
    """伪造令牌、未审批（pending）用户令牌、已删用户令牌 → 401（strict 默认）。"""
    am = _app_mod.authm
    client = TestClient(_app_mod.app)
    pending = _mk_user("w3bp_", approve=False)
    ghost = _mk_user("w3bg_")
    am.delete_user(ghost.id)   # 令牌仍可验签，但用户已不存在 → 401
    try:
        for label, h in (("forged", {"Authorization": "Bearer not.a.real.token"}),
                         ("pending", pending.headers),
                         ("deleted", ghost.headers)):
            r = client.get("/api/v2/projects", headers=h)
            assert r.status_code == 401, (label, r.status_code, r.text)
            r = client.post("/api/v2/projects",
                            json={"name": "w3b项目" + uuid.uuid4().hex[:6]}, headers=h)
            assert r.status_code == 401, (label, r.status_code, r.text)
    finally:
        try:
            am.delete_user(pending.id)
        except Exception:  # noqa: BLE001
            pass
        try:
            am.delete_user(ghost.id)
        except Exception:  # noqa: BLE001
            pass


# ====== A3：归属三元补充边界 ======

def test_a3_personal_task_write_paths_404_for_others(auth_headers):
    """个人任务：他人写路径（additional-data、PATCH status）→ 404；
    owner 自身 PATCH status(CANCELLED) → 200。"""
    other = _mk_user("w3bo_")
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                        json={"x": 1}, headers=other.headers)
        assert r.status_code == 404, r.text
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                         json={"status": "CANCELLED"}, headers=other.headers)
        assert r.status_code == 404, r.text
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                         json={"status": "CANCELLED"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(other.id)


def test_a3_removed_member_loses_project_task_access(auth_headers, users_db):
    """被移出成员（project_members.status='removed'）对项目任务视同非成员 → 404。"""
    member = _mk_user("w3br_")
    client = TestClient(_app_mod.app)
    tid = ""
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(users_db, pid, member.id)
        tid = _create_task(client, auth_headers, project_id=pid)
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=member.headers).status_code == 200
        r = client.delete(f"/api/v2/projects/{pid}/members/{member.id}", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=member.headers).status_code == 404
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=member.headers)
        assert r.status_code == 404, r.text
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=auth_headers).status_code == 200
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)


def test_a3_archived_project_admin_write_403(auth_headers):
    """archived 项目：全局 admin 读 200、写 403（决策 #50「archived 拒 write/manage，
    admin 同样受限」）；创建者本人写同样 403（guard 层先于 handler 细分）。"""
    admin = _mk_user("w3ba_", role="admin")
    client = TestClient(_app_mod.app)
    tid = ""
    try:
        pid = _mk_project(client, auth_headers)
        tid = _create_task(client, auth_headers, project_id=pid)
        r = client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                         headers=auth_headers)
        assert r.status_code == 200, r.text
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=admin.headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                        json={"x": 1}, headers=admin.headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                        json={"x": 2}, headers=auth_headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 403, r.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(admin.id)


def test_a3_project_member_review_own_record_403_owner_200(auth_headers, users_db):
    """项目语境 decision #26：member 连自己创建的记录 review → 403（manage=项目
    owner/全局 admin）；自己 submit 自己的记录 → 200（write=创建者）；项目 owner
    review → 200。"""
    member = _mk_user("w3bm_")
    client = TestClient(_app_mod.app)
    tid = ""
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(users_db, pid, member.id)
        tid = _create_task(client, member.headers, project_id=pid)
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=member.headers)
        assert r.status_code == 200 and r.json()["status"] == "PENDING_REVIEW", r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=member.headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED", r.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)


def test_a3_index_row_missing_backfills_identity(auth_headers, users_db):
    """方案 7.3 第 2 条：project_tasks 缺行时 task_identity 读 task JSON 兜底补行，
    访问不 404，补行 project_id/owner_uid/point_id 与任务一致（W2 评审 #14：
    point_id 漏补即红）。"""
    client = TestClient(_app_mod.app)
    tid = ""
    try:
        pid = _mk_project(client, auth_headers)
        tid = _create_task(client, auth_headers, project_id=pid)
        point_id = int(json.loads((TASK_DIR / f"{tid}.json").read_text(
            encoding="utf-8"))["point_id"])   # W2①：create 夹具建点所得
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("DELETE FROM project_tasks WHERE task_id=?", (tid,))
            conn.commit()
        finally:
            conn.close()
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=auth_headers).status_code == 200
        rows = [r for r in _index_rows(users_db, pid) if r["task_id"] == tid]
        assert len(rows) == 1, rows
        assert int(rows[0]["project_id"]) == pid and int(rows[0]["owner_uid"]) == \
            _app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"], rows
        assert int(rows[0]["point_id"]) == point_id, rows
    finally:
        _cleanup(tid)


# ====== A4：create 归属补充 ======

def test_a4_create_project_edge_cases(auth_headers, users_db):
    """create project_id 边界：软删项目 → 404；空串按个人任务（project_id None）；
    全局 admin 非成员建单旁路 → 200 且索引行 project_id 正确（决策 #50）。"""
    admin = _mk_user("w3bca_", role="admin")
    client = TestClient(_app_mod.app)
    tids = []
    try:
        pid = _mk_project(client, auth_headers)
        # W2①：项目内建单必挂点位（admin 非成员旁路亦需点位；admin 可写该项目）
        point_id = _point_id(client, auth_headers, pid)
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w3bc1" + "0" * 55], "project_id": pid,
                              "point_id": point_id},
                        headers=admin.headers)
        assert r.status_code == 200, r.text
        admin_task = r.json()
        tids.append(admin_task["task_id"])
        assert admin_task["project_id"] == pid and admin_task["owner_uid"] == admin.id, admin_task
        assert client.delete(f"/api/v2/projects/{pid}", headers=auth_headers).status_code == 200
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w3bc2" + "0" * 55], "project_id": pid},
                        headers=auth_headers)
        assert r.status_code == 404, r.text
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w3bc3" + "0" * 55], "project_id": ""},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        personal = r.json()
        tids.append(personal["task_id"])
        assert personal["project_id"] is None, personal
    finally:
        _cleanup(*tids)
        _app_mod.authm.delete_user(admin.id)


# ====== A5：成员/转让边界 ======

def test_a5_member_manage_plane_403_and_error_order(auth_headers, users_db):
    """member 无管理面：改成员（转让承载）→ 403、移出他人 → 403、软删项目 → 403
    （评审2#R12）；
    错误序契约：patch_member 值先于身份（非法 role 取值 → 400 优先于 403），
    patch_project 身份先于值（member 传 transfer_to=非法值 → 403 优先于 400）。"""
    member = _mk_user("w3bmm_")
    bystander = _mk_user("w3bmb_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(users_db, pid, member.id)
        _add_member(users_db, pid, bystander.id)
        r = client.patch(f"/api/v2/projects/{pid}/members/{bystander.id}",
                         json={"role": "owner"}, headers=member.headers)
        assert r.status_code == 403, r.text
        r = client.patch(f"/api/v2/projects/{pid}/members/{bystander.id}",
                         json={"role": "member"}, headers=member.headers)
        assert r.status_code == 400, r.text
        r = client.delete(f"/api/v2/projects/{pid}/members/{bystander.id}", headers=member.headers)
        assert r.status_code == 403, r.text
        r = client.patch(f"/api/v2/projects/{pid}", json={"transfer_to": "abc"},
                         headers=member.headers)
        assert r.status_code == 403, r.text
        # member 软删项目 → 403（DELETE /projects 属管理面，评审2#R12）
        r = client.delete(f"/api/v2/projects/{pid}", headers=member.headers)
        assert r.status_code == 403, r.text
    finally:
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(bystander.id)


def test_a5_transfer_validation_no_half_state(auth_headers, users_db):
    """transfer_to 非法取值（非整数/非 active 成员）→ 400 且不留半态（owner_id 与
    成员行不动）；PATCH members {role:'owner'} 转给非成员 → 400 同样无半态。"""
    outsider = _mk_user("w3bto_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        owner_uid = _owner_id(users_db, pid)
        rows_before = _member_rows(users_db, pid)
        for bad in ("abc", 0, -5, 99999999):
            r = client.patch(f"/api/v2/projects/{pid}", json={"transfer_to": bad},
                             headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
            assert _owner_id(users_db, pid) == owner_uid
            assert _member_rows(users_db, pid) == rows_before
        r = client.patch(f"/api/v2/projects/{pid}/members/{outsider.id}",
                         json={"role": "owner"}, headers=auth_headers)
        assert r.status_code == 400, r.text
        assert _owner_id(users_db, pid) == owner_uid
        assert _member_rows(users_db, pid) == rows_before
    finally:
        _app_mod.authm.delete_user(outsider.id)


def test_a5_archived_member_ops_403_leave_200(auth_headers, users_db):
    """archived 项目状态机：成员操作面（移出/转让承载）→ 403；成员退出 → 200
    （矩阵「退出项目 member✓」无 archived 例外）；归档建单 → 403。"""
    member = _mk_user("w3bam_")
    client = TestClient(_app_mod.app)
    tid = ""
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(users_db, pid, member.id)
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=auth_headers).status_code == 200
        r = client.delete(f"/api/v2/projects/{pid}/members/{member.id}", headers=auth_headers)
        assert r.status_code == 403, r.text
        r = client.patch(f"/api/v2/projects/{pid}/members/{member.id}",
                         json={"role": "owner"}, headers=auth_headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks",
                        json={"image_hashes": ["w3bam" + "0" * 55], "project_id": pid},
                        headers=auth_headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/projects/{pid}/leave", headers=member.headers)
        assert r.status_code == 200 and r.json() == {"ok": True}, r.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)


# ====== A6：列表参数校验 ======

def test_a6_list_query_scope_and_order_validation(auth_headers):
    """GET /projects：scope/order 非法 → 400；scope=owner 只出自己的、
    scope=member 只出参与的。GET /projects/{pid}/tasks：order 非法 → 400；
    ?status= 混入非法词 → 400。"""
    member = _mk_user("w3bsm_")
    client = TestClient(_app_mod.app)
    try:
        pid_owned = _mk_project(client, auth_headers, tag="w3bsA")
        pid_joined = _mk_project(client, member.headers, tag="w3bsB")
        tok_uid = _app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"]
        conn = sqlite3.connect(str(_users_db()))
        try:
            conn.execute(
                "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
                " VALUES(?,?, 'member', 'active', datetime('now'))", (pid_joined, tok_uid))
            conn.commit()
        finally:
            conn.close()
        r = client.get("/api/v2/projects?scope=bogus", headers=auth_headers)
        assert r.status_code == 400, r.text
        r = client.get("/api/v2/projects?order=bogus", headers=auth_headers)
        assert r.status_code == 400, r.text
        owned_ids = {p["id"] for p in
                     client.get("/api/v2/projects?scope=owner",
                                headers=auth_headers).json()["projects"]}
        assert pid_owned in owned_ids and pid_joined not in owned_ids, owned_ids
        joined_ids = {p["id"] for p in
                      client.get("/api/v2/projects?scope=member",
                                 headers=auth_headers).json()["projects"]}
        assert pid_joined in joined_ids and pid_owned not in joined_ids, joined_ids
        r = client.get(f"/api/v2/projects/{pid_owned}/tasks?order=bogus", headers=auth_headers)
        assert r.status_code == 400, r.text
        r = client.get(f"/api/v2/projects/{pid_owned}/tasks?status=QUEUED,BOGUS",
                       headers=auth_headers)
        assert r.status_code == 400, r.text
    finally:
        _app_mod.authm.delete_user(member.id)


# ====== 并发写 ======

def test_a5_concurrent_transfer_keeps_single_owner(auth_headers, users_db):
    """并发转让（双线程分别转向两个 active 成员）：响应只允许 200/403/409
    （403=对方先落账后原 owner 已降 member，权限即时生效；409=目标已成现任
    owner），至少一次 200；终态无半态——active 成员行中 role='owner' 恰一条
    且== projects.owner_id，原 owner 已降 member。"""
    ta_user = _mk_user("w3bta_")
    tb_user = _mk_user("w3btb_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        owner_uid = _owner_id(users_db, pid)
        _add_member(users_db, pid, ta_user.id)
        _add_member(users_db, pid, tb_user.id)
        barrier = threading.Barrier(2)
        results: list = []

        def _transfer(target_uid: int, tag: str):
            c = TestClient(_app_mod.app)
            barrier.wait(timeout=30)
            try:
                r = c.patch(f"/api/v2/projects/{pid}", json={"transfer_to": target_uid},
                            headers=auth_headers)
                results.append((tag, r.status_code))
            except Exception as e:  # noqa: BLE001 - 收集后统一断言
                results.append((tag, "exc:" + repr(e)))

        t1 = threading.Thread(target=_transfer, args=(ta_user.id, "a"))
        t2 = threading.Thread(target=_transfer, args=(tb_user.id, "b"))
        t1.start(); t2.start()
        t1.join(timeout=60); t2.join(timeout=60)
        assert not t1.is_alive() and not t2.is_alive(), "转让线程未在超时内结束"
        assert results and all(code in (200, 403, 409) for _, code in results), results
        assert any(code == 200 for _, code in results), results
        rows = _member_rows(users_db, pid)
        owners = [r for r in rows if r["status"] == "active" and r["role"] == "owner"]
        assert len(owners) == 1, rows
        assert _owner_id(users_db, pid) == owners[0]["user_id"], (rows, owners)
        role_by_uid = {r["user_id"]: r["role"] for r in rows if r["status"] == "active"}
        assert role_by_uid.get(owner_uid) == "member", rows
    finally:
        _app_mod.authm.delete_user(ta_user.id)
        _app_mod.authm.delete_user(tb_user.id)


def test_a6_concurrent_creates_keep_index_consistent(auth_headers, users_db):
    """并发建单（4 线程 × 3 单）落同一项目：全部 200；project_tasks 行数==建单数
    ==GET /projects/{pid}/tasks 的 total（A6「返回条数==索引行数」并发下仍成立）。"""
    client = TestClient(_app_mod.app)
    n_threads, per_thread = 4, 3
    created: list = []
    errors: list = []
    lock = threading.Lock()
    barrier = threading.Barrier(n_threads)
    try:
        pid = _mk_project(client, auth_headers)
        point_id = _point_id(client, auth_headers, pid)   # W2①：并发建单共用同一合法点位

        def _creator(idx: int):
            c = TestClient(_app_mod.app)
            barrier.wait(timeout=30)
            for i in range(per_thread):
                try:
                    r = c.post("/api/v2/analysis-tasks",
                               json={"image_hashes": [f"w3bi{idx}{i}" + "0" * 52],
                                     "project_id": pid, "point_id": point_id},
                               headers=auth_headers)
                    with lock:
                        if r.status_code == 200:
                            created.append(r.json()["task_id"])
                        else:
                            errors.append((idx, i, r.status_code, r.text[:80]))
                except Exception as e:  # noqa: BLE001 - 收集后统一断言
                    with lock:
                        errors.append((idx, i, "exc", repr(e)))

        threads = [threading.Thread(target=_creator, args=(k,)) for k in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        assert all(not t.is_alive() for t in threads), "建单线程未在超时内结束"
        assert not errors, errors
        assert len(created) == n_threads * per_thread and len(set(created)) == len(created)
        rows = _index_rows(users_db, pid)
        assert len(rows) == n_threads * per_thread, rows
        body = client.get(f"/api/v2/projects/{pid}/tasks", headers=auth_headers).json()
        assert body["total"] == n_threads * per_thread, body
        assert {t["task_id"] for t in body["tasks"]} == set(created), body
        tok_uid = _app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"]
        for r in rows:
            assert int(r["owner_uid"]) == int(tok_uid), r
    finally:
        _cleanup(*created)
