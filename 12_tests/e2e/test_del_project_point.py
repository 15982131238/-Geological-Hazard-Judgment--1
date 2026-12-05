# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_del_project_point.py - 云端实测反馈①②：删除项目（软删）+ 删除点位（无记录硬删）

- A1 创建者删项目 200（软删）：projects.status='deleted' + deleted_at 落库；
  其后 GET /projects 列表不含、成员访问 404（防探测口径，admin 亦 404）、
  pending 邀请批量置 revoked（W4 联动，软删后邀请失效）；重复 DELETE 幂等
  200 {ok,deleted:1}（落库状态不重复变更）；普通成员删 403
- A2 全局 admin 删他人项目 200（成员/项目域 admin 超集口径，决策 #50）
- A3 建点人删「无记录点位」200：GET 详情 404、库中行物理清除、项目点位数减一；
  「有记录点位」删除 409（detail=『该点位已有判别记录，请使用废弃功能』、
  code='point_has_records'），点位与记录均原样保留
- A4 非建点人删点位 403（member 与全局 admin 均 403——点位域无 admin 旁路，
  定稿 L27，与成员/项目域故意不同）；跨项目/不存在 404
- A5 软删项目的点位/记录数据仍可在库中审计（projects 行保留、project_points 与
  project_tasks 行不物理清除，仅 API 面不可见）

零出网：TestClient + 隔离 users 库（conftest users_db autouse）；有记录点位经
直插 project_tasks 构造（与 test_w1_points_boundaries.py 同口径）；所有 /api/v2
调用带 Authorization: Bearer 头。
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
_app_spec = _u.spec_from_file_location("appmod_deldel", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_deldel"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

_409_MSG = "该点位已有判别记录，请使用废弃功能"


# ====== 夹具与直插助手（与 test_w1_points_boundaries.py 同口径） ======

def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "Del-bd-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _sql(users_db, sql, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _mk_project(client, headers, tag: str = "del项目") -> int:
    r = client.post("/api/v2/projects",
                    json={"name": tag + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _mk_point(client, headers, pid, note=None) -> dict:
    body = {"lat": 30.123456, "lng": 103.765432}
    if note is not None:
        body["note_name"] = note
    r = client.post(f"/api/v2/projects/{pid}/points", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]


def _add_member(users_db, pid, uid, role: str = "member") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?, 'active', datetime('now'))", (pid, uid, role))
        conn.commit()
    finally:
        conn.close()


def _insert_invite(users_db, pid, inviter_uid, invitee_uid, code) -> None:
    """直插 pending 邀请行（W4 表已由 _conn 惰性建好；验证软删置 revoked 联动）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO invitations(project_id, inviter_id, invitee_id, invite_code,"
            " status, created_at, expires_at)"
            " VALUES(?,?,?,?, 'pending', datetime('now'), datetime('now', '+7 days'))",
            (pid, int(inviter_uid), int(invitee_uid), code))
        conn.commit()
    finally:
        conn.close()


def _insert_task(users_db, pid, point_id, owner_uid, task_id) -> None:
    """直插 project_tasks 索引行：给点位挂一条判别记录（task_count>0）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_tasks(task_id, project_id, owner_uid, status, created_at,"
            " point_id, urgency, hazard, image_count)"
            " VALUES(?,?,?,?,?,?,?,?, 0)",
            (task_id, pid, int(owner_uid), "COMPLETED", "2026-06-01T00:00:00+0800",
             point_id, "E2", "滑坡"))
        conn.commit()
    finally:
        conn.close()


# ====== A1：创建者软删项目（幂等 + 不可见 + 成员 403 + 邀请失效） ======

def test_a1_creator_soft_delete_idempotent_and_invisible(auth_headers, users_db):
    client = TestClient(_app_mod.app)
    member = _mk_user("dela1m_")
    other = _mk_user("dela1o_")
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(users_db, pid, member.id)
        _insert_invite(users_db, pid, _project_owner(users_db, pid), member.id,
                       "DELCODE1")
        # 普通成员删项目 → 403（管理面，评审2#R12 口径不变）
        r = client.delete(f"/api/v2/projects/{pid}", headers=member.headers)
        assert r.status_code == 403, r.text
        # 创建者删项目 → 200 {ok, deleted:1}；软删落库（status/deleted_at）
        r = client.delete(f"/api/v2/projects/{pid}", headers=auth_headers)
        assert r.status_code == 200 and r.json() == {"ok": True, "deleted": 1}, r.text
        rows = _sql(users_db, "SELECT status, deleted_at FROM projects WHERE id=?", (pid,))
        assert len(rows) == 1 and rows[0]["status"] == "deleted", rows
        assert rows[0]["deleted_at"], rows
        # 邀请失效（pending → revoked）
        inv = _sql(users_db, "SELECT status FROM invitations WHERE invite_code='DELCODE1'")
        assert inv and inv[0]["status"] == "revoked", inv
        # 列表不含（owner 自己的列表也不含）
        body = client.get("/api/v2/projects", headers=auth_headers).json()
        assert all(p["id"] != pid for p in body["projects"]), body
        body = client.get("/api/v2/projects", headers=member.headers).json()
        assert all(p["id"] != pid for p in body["projects"]), body
        # 成员/owner/全局 admin 访问详情一律 404（软删不可见，admin 无旁路）
        for hdrs in (auth_headers, member.headers, other.headers):
            assert client.get(f"/api/v2/projects/{pid}",
                              headers=hdrs).status_code == 404, hdrs
        # 重复删除幂等：创建者 200 同体；deleted_at 不被二次改写
        r = client.delete(f"/api/v2/projects/{pid}", headers=auth_headers)
        assert r.status_code == 200 and r.json() == {"ok": True, "deleted": 1}, r.text
        rows2 = _sql(users_db, "SELECT status, deleted_at FROM projects WHERE id=?", (pid,))
        assert rows2 == rows, (rows, rows2)
        # 非创建者重复删除 → 404（不可见口径，不泄漏存在性）
        assert client.delete(f"/api/v2/projects/{pid}",
                             headers=member.headers).status_code == 404
    finally:
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(other.id)


def _project_owner(users_db, pid) -> int:
    return int(_sql(users_db, "SELECT owner_id FROM projects WHERE id=?", (pid,))[0]["owner_id"])


# ====== A2：全局 admin 删他人项目 ======

def test_a2_admin_delete_project(auth_headers, users_db):
    client = TestClient(_app_mod.app)
    admin = _mk_user("dela2a_", role="admin")
    try:
        pid = _mk_project(client, auth_headers)
        r = client.delete(f"/api/v2/projects/{pid}", headers=admin.headers)
        assert r.status_code == 200 and r.json() == {"ok": True, "deleted": 1}, r.text
        rows = _sql(users_db, "SELECT status FROM projects WHERE id=?", (pid,))
        assert rows and rows[0]["status"] == "deleted", rows
        # 创建者（被删项目的 owner）访问 → 404；admin 重复删 → 幂等 200
        assert client.get(f"/api/v2/projects/{pid}",
                          headers=auth_headers).status_code == 404
        assert client.delete(f"/api/v2/projects/{pid}",
                             headers=admin.headers).status_code == 200
    finally:
        _app_mod.authm.delete_user(admin.id)


# ====== A3：建点人删「无记录点位」200 / 「有记录点位」409 ======

def test_a3_creator_delete_point_without_records(auth_headers, users_db):
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers, tag="del点A")
        p_free = _mk_point(client, auth_headers, pid, note="可删")
        p_rec = _mk_point(client, auth_headers, pid, note="有记录")
        owner_uid = _project_owner(users_db, pid)
        _insert_task(users_db, pid, p_rec["id"], owner_uid, "tsdela3" + uuid.uuid4().hex[:8])
        # 有记录点位删除 → 409 + 定死文案 + 机器可读 code；点位/记录均原样保留
        r = client.delete(f"/api/v2/projects/{pid}/points/{p_rec['id']}",
                          headers=auth_headers)
        assert r.status_code == 409, r.text
        body = r.json()
        assert body.get("detail") == _409_MSG, body
        assert body.get("code") == "point_has_records", body
        detail = client.get(f"/api/v2/projects/{pid}/points/{p_rec['id']}",
                            headers=auth_headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["point"]["task_count"] == 1, detail.text
        assert int(_sql(users_db, "SELECT COUNT(*) AS n FROM project_points WHERE id=?",
                        (p_rec["id"],))[0]["n"]) == 1
        # 无记录点位删除 → 200；详情 404、库行物理清除、列表不再含
        r = client.delete(f"/api/v2/projects/{pid}/points/{p_free['id']}",
                          headers=auth_headers)
        assert r.status_code == 200 and r.json() == {"ok": True, "deleted": 1}, r.text
        assert client.get(f"/api/v2/projects/{pid}/points/{p_free['id']}",
                          headers=auth_headers).status_code == 404
        assert int(_sql(users_db, "SELECT COUNT(*) AS n FROM project_points WHERE id=?",
                        (p_free["id"],))[0]["n"]) == 0
        listing = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        assert [p["id"] for p in listing["points"]] == [p_rec["id"]], listing
        assert listing["total"] == 1, listing
        # 删除后再删同一点位 → 404（已不存在）；项目点位数据未受牵连
        assert client.delete(f"/api/v2/projects/{pid}/points/{p_free['id']}",
                             headers=auth_headers).status_code == 404
        assert client.get(f"/api/v2/projects/{pid}/points/{p_rec['id']}",
                          headers=auth_headers).status_code == 200
    finally:
        pass


# ====== A4：非建点人 403（member/admin）与跨项目/不存在 404 ======

def test_a4_delete_point_forbidden_and_404(auth_headers, users_db):
    client = TestClient(_app_mod.app)
    member = _mk_user("dela4m_")
    admin = _mk_user("dela4a_", role="admin")
    try:
        pid = _mk_project(client, auth_headers, tag="del点B")
        pid2 = _mk_project(client, auth_headers, tag="del点C")
        pt = _mk_point(client, auth_headers, pid)
        pt2 = _mk_point(client, auth_headers, pid2)
        _add_member(users_db, pid, member.id)
        # 非建点人：member 与全局 admin 均 403（点位域无 admin 旁路，定稿 L27）
        for hdrs in (member.headers, admin.headers):
            r = client.delete(f"/api/v2/projects/{pid}/points/{pt['id']}", headers=hdrs)
            assert r.status_code == 403, (hdrs, r.status_code, r.text)
        assert int(_sql(users_db, "SELECT COUNT(*) AS n FROM project_points WHERE id=?",
                        (pt["id"],))[0]["n"]) == 1
        # 跨项目（点属于 pid2，走 pid 的路由）与不存在 → 404
        assert client.delete(f"/api/v2/projects/{pid}/points/{pt2['id']}",
                             headers=auth_headers).status_code == 404
        assert client.delete(f"/api/v2/projects/{pid}/points/99999999",
                             headers=auth_headers).status_code == 404
        # 建点人本人仍可删（403/404 未误伤数据）
        r = client.delete(f"/api/v2/projects/{pid}/points/{pt['id']}",
                          headers=auth_headers)
        assert r.status_code == 200, r.text
    finally:
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(admin.id)


# ====== A5：软删项目的点位/记录数据保留可审计 ======

def test_a5_soft_deleted_project_data_retained(auth_headers, users_db):
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers, tag="del点D")
        pt = _mk_point(client, auth_headers, pid)
        owner_uid = _project_owner(users_db, pid)
        tid = "tsdela5" + uuid.uuid4().hex[:8]
        _insert_task(users_db, pid, pt["id"], owner_uid, tid)
        r = client.delete(f"/api/v2/projects/{pid}", headers=auth_headers)
        assert r.status_code == 200, r.text
        # API 面不可见（点位/项目/记录三路均 404）
        assert client.get(f"/api/v2/projects/{pid}", headers=auth_headers).status_code == 404
        assert client.get(f"/api/v2/projects/{pid}/points/{pt['id']}",
                          headers=auth_headers).status_code == 404
        # 库面审计：projects/project_points/project_tasks 行全保留（不物理清除）
        assert len(_sql(users_db, "SELECT id FROM projects WHERE id=?", (pid,))) == 1
        prow = _sql(users_db, "SELECT id, code, lat, lng FROM project_points WHERE id=?",
                    (pt["id"],))
        assert len(prow) == 1 and prow[0]["code"] == pt["code"], prow
        trow = _sql(users_db, "SELECT task_id, urgency FROM project_tasks WHERE task_id=?",
                    (tid,))
        assert len(trow) == 1 and trow[0]["urgency"] == "E2", trow
    finally:
        pass
