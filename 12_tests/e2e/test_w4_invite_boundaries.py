# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w4_invite_boundaries.py - W4 邀请边界与异常补充（验收 A1/A2/A3）

在 test_invitations.py 正面用例之外补齐可判定的边界/异常：
- A1 越权/遍历边界：全局 admin 也不能替他人 accept/reject → 404（决策 #6 硬约束
  无旁路）；不存在 iid → 404；by-code 缺 code → 400；?status= 非法词 → 400；
  我收到的列表只含本人邀请（他人邀请不可见）；member 读发出列表 → 403、非成员
  → 404、archived 项目 owner 读 → 200
- A1 撤销权限矩阵（【补缺 #R44】）：inviter 撤自己发出的 → 200（非 owner 路径）；
  无关项目成员撤他人邀请 → 404
- 【补缺 #R45】invite_policy='all_members' 开关：owner_only 下 member 邀请 →
  403；置 all_members 后 member 邀请 → 200（仍不能读发出列表/改项目）
- A2 冷却范围：自己退出（left）不触发冷却（再邀 200）；冷却不跨项目（A 项目
  拒绝不影响 B 项目）
- A3 入会 upsert：左退（left 行保留）后再邀再 accept → 同一成员行置回 active
  （left_at 清空、invited_by 更新，不产生第二行）；accept 事务终态一致
- A1/非法状态：归档批量置 pending→expired（方案 4.2 状态机【补缺 #R24】，评审
  W4#3/#18），其后 accept → 409；软删项目批量置 pending→revoked（同联动，恢复
  不复活旧邀请），其后 accept → 409、DELETE → 404（软删资源不可见优先）
- 发起校验：缺 user_id/未知字段/role≠member → 400；目标不存在 → 404、非
  approved → 400；已是 active 成员/自邀 → 409
- 并发写：同一邀请双线程 accept 不撕裂（恰一条 active 成员行、终态 accepted）；
  accept×revoke 对冲终态一致（accepted⇔成员 active、revoked⇔无 active 行）

所有 /api/v2 请求携带 Authorization: Bearer 头（_mk_user 自签 / conftest
auth_headers）。全程规则化端点，不触真实模型。
"""
from __future__ import annotations
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w4ib", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w4ib"] = _app_mod; _app_spec.loader.exec_module(_app_mod)


def _mk_user(prefix: str, role: str = "user", approve: bool = True):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W4-ib-pass#2026")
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


def _mk_project(client, headers, tag: str = "w4b") -> int:
    r = client.post("/api/v2/projects",
                    json={"name": f"{tag}项目" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _users_db() -> Path:
    return Path(_app_mod.authm.USERS_DB)


def _sql(users_db, sql: str, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _invite(client, headers, pid, uid, **extra) -> dict:
    r = client.post(f"/api/v2/projects/{pid}/invitations",
                    json={"user_id": uid, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["invitation"]


def _member_rows(users_db, pid, uid) -> list:
    return _sql(users_db,
                "SELECT user_id, role, status, left_at, invited_by FROM project_members"
                " WHERE project_id=? AND user_id=?", (pid, uid))


# ====== A1：越权/遍历/列表边界 ======

def test_a1_admin_cannot_act_for_invitee_and_id_edges(auth_headers):
    """决策 #6 硬约束无旁路：全局 admin 替他人 accept/reject → 404；
    不存在 iid → 404；by-code 缺 code → 400。"""
    admin = _mk_user("w4ba_", role="admin")
    invitee = _mk_user("w4bi_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        inv = _invite(client, auth_headers, pid, invitee.id)
        r = client.post(f"/api/v2/invitations/{inv['id']}/accept", headers=admin.headers)
        assert r.status_code == 404, r.text
        r = client.post(f"/api/v2/invitations/{inv['id']}/reject", headers=admin.headers)
        assert r.status_code == 404, r.text
        rows = _sql(_users_db(), "SELECT status FROM invitations WHERE id=?", (inv["id"],))
        assert rows[0]["status"] == "pending", rows
        # 不存在 iid → 404（accept/reject/DELETE 一致）
        for m, p in (("post", f"/api/v2/invitations/99999999/accept"),
                     ("post", f"/api/v2/invitations/99999999/reject"),
                     ("delete", "/api/v2/invitations/99999999")):
            assert getattr(client, m)(p, headers=invitee.headers).status_code == 404
        # by-code 缺 code → 400
        r = client.get("/api/v2/invitations/by-code", headers=invitee.headers)
        assert r.status_code == 400, r.text
    finally:
        _app_mod.authm.delete_user(admin.id)
        _app_mod.authm.delete_user(invitee.id)


def test_a1_status_filter_and_list_visibility(auth_headers):
    """?status= 非法词 → 400（发出/收到两列表）；合法多值过滤生效；我收到的列表
    只含本人邀请；member 读发出列表 → 403、非成员 → 404、archived 项目 owner
    读 → 200（allow_archived）。"""
    invitee = _mk_user("w4bl_")
    member = _mk_user("w4bm_")
    outsider = _mk_user("w4bo_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        inv = _invite(client, auth_headers, pid, invitee.id)
        _sql(udb, "INSERT INTO project_members(project_id, user_id, role, status,"
                  " joined_at) VALUES(?,?, 'member', 'active', datetime('now'))",
             (pid, member.id))
        for url in ("/api/v2/invitations", f"/api/v2/projects/{pid}/invitations"):
            r = client.get(url, params={"status": "BOGUS"}, headers=auth_headers)
            assert r.status_code == 400, (url, r.text)
        # 合法多值过滤
        body = client.get("/api/v2/invitations", params={"status": "pending,accepted"},
                          headers=invitee.headers).json()
        assert body["total"] == 1 and body["invitations"][0]["id"] == inv["id"], body
        # 我收到的只含本人：另一用户的列表为空
        body = client.get("/api/v2/invitations", headers=outsider.headers).json()
        assert body["total"] == 0, body
        # 发出列表可见性：member 403、非成员 404
        r = client.get(f"/api/v2/projects/{pid}/invitations", headers=member.headers)
        assert r.status_code == 403, r.text
        r = client.get(f"/api/v2/projects/{pid}/invitations", headers=outsider.headers)
        assert r.status_code == 404, r.text
        # archived 项目 owner 仍可读发出列表（allow_archived=True）
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=auth_headers).status_code == 200
        r = client.get(f"/api/v2/projects/{pid}/invitations", headers=auth_headers)
        assert r.status_code == 200 and r.json()["total"] == 1, r.text
    finally:
        _app_mod.authm.delete_user(invitee.id)
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(outsider.id)


def test_a1_revoke_permissions_matrix(auth_headers):
    """撤销矩阵（【补缺 #R44】）：inviter 撤自己发出的 → 200（admin 非 owner
    路径）；项目内无关成员撤他人邀请 → 404；owner 撤任意 pending → 200。"""
    admin = _mk_user("w4br_", role="admin")
    invitee = _mk_user("w4bri_")
    member = _mk_user("w4brm_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        _sql(udb, "INSERT INTO project_members(project_id, user_id, role, status,"
                  " joined_at) VALUES(?,?, 'member', 'active', datetime('now'))",
             (pid, member.id))
        # admin 发起（inviter=admin，非项目 owner）
        inv = _invite(client, admin.headers, pid, invitee.id)
        r = client.delete(f"/api/v2/invitations/{inv['id']}", headers=member.headers)
        assert r.status_code == 404, r.text   # 无关成员不可见
        r = client.delete(f"/api/v2/invitations/{inv['id']}", headers=admin.headers)
        assert r.status_code == 200 and r.json() == {"ok": True}, r.text
        assert _sql(udb, "SELECT status FROM invitations WHERE id=?",
                    (inv["id"],))[0]["status"] == "revoked"
        # owner 撤任意 pending → 200
        inv2 = _invite(client, auth_headers, pid, invitee.id)
        r = client.delete(f"/api/v2/invitations/{inv2['id']}", headers=auth_headers)
        assert r.status_code == 200, r.text
    finally:
        _app_mod.authm.delete_user(admin.id)
        _app_mod.authm.delete_user(invitee.id)
        _app_mod.authm.delete_user(member.id)


# ====== 【补缺 #R45】invite_policy='all_members' 开关 ======

def test_a45_member_invite_policy_switch(auth_headers, users_db):
    """owner_only（缺省）下 member 邀请 → 403；置 invite_policy='all_members' 后
    member 邀请 → 200 且可撤自己发出的（inviter 路径）；member 仍不能读发出
    列表（管理面 403）。"""
    member = _mk_user("w4bp_")
    invitee = _mk_user("w4bpe_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        _sql(users_db, "INSERT INTO project_members(project_id, user_id, role, status,"
                       " joined_at) VALUES(?,?, 'member', 'active', datetime('now'))",
             (pid, member.id))
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=member.headers)
        assert r.status_code == 403, r.text
        r = client.patch(f"/api/v2/projects/{pid}", json={"invite_policy": "all_members"},
                         headers=auth_headers)
        assert r.status_code == 200 and \
            r.json()["project"]["invite_policy"] == "all_members", r.text
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=member.headers)
        assert r.status_code == 200, r.text
        inv = r.json()["invitation"]
        assert inv["inviter"]["user_id"] == member.id, inv
        r = client.get(f"/api/v2/projects/{pid}/invitations", headers=member.headers)
        assert r.status_code == 403, r.text   # 发出列表仍是管理面
        r = client.delete(f"/api/v2/invitations/{inv['id']}", headers=member.headers)
        assert r.status_code == 200, r.text   # inviter 撤自己发出的
    finally:
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(invitee.id)


# ====== A2：冷却范围 ======

def test_a2_cooldown_scopes_left_and_cross_project(auth_headers):
    """自己退出（project_members.status='left'）不触发冷却 → 再邀 200；
    冷却不跨项目：A 项目拒绝后向 B 项目同一人发起 → 200。"""
    user = _mk_user("w4bc_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers, tag="w4bcA")
        # 入会后自己退出（left）→ 再邀不冷却
        inv = _invite(client, auth_headers, pid, user.id)
        assert client.post(f"/api/v2/invitations/{inv['id']}/accept",
                           headers=user.headers).status_code == 200
        assert client.post(f"/api/v2/projects/{pid}/leave",
                           headers=user.headers).status_code == 200
        rows = _member_rows(udb, pid, user.id)
        assert rows and rows[0]["status"] == "left", rows
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": user.id}, headers=auth_headers)
        assert r.status_code == 200, r.text   # left 不触发冷却（工单 W4③ 口径）
        client.delete(f"/api/v2/invitations/{r.json()['invitation']['id']}",
                      headers=auth_headers)
        # 冷却不跨项目：B 项目拒绝后 C 项目再邀 → 200
        pid_b = _mk_project(client, auth_headers, tag="w4bcB")
        inv_b = _invite(client, auth_headers, pid_b, user.id)
        assert client.post(f"/api/v2/invitations/{inv_b['id']}/reject",
                           headers=user.headers).status_code == 200
        pid_c = _mk_project(client, auth_headers, tag="w4bcC")
        r = client.post(f"/api/v2/projects/{pid_c}/invitations",
                        json={"user_id": user.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
    finally:
        _app_mod.authm.delete_user(user.id)


# ====== A3：入会 upsert 与终态一致 ======

def test_a3_accept_upserts_history_row(auth_headers, users_db):
    """左退后再邀再 accept：同一成员行置回 active（不产生第二行），left_at 清空、
    role=member、invited_by 更新；邀请置 accepted 且与成员行终态一致。"""
    user = _mk_user("w4bu_")
    admin = _mk_user("w4bua_", role="admin")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        inv1 = _invite(client, auth_headers, pid, user.id)
        assert client.post(f"/api/v2/invitations/{inv1['id']}/accept",
                           headers=user.headers).status_code == 200
        assert client.post(f"/api/v2/projects/{pid}/leave",
                           headers=user.headers).status_code == 200
        # 第二轮由 admin 发起并 accept → upsert 历史行
        inv2 = _invite(client, admin.headers, pid, user.id)
        assert client.post(f"/api/v2/invitations/{inv2['id']}/accept",
                           headers=user.headers).status_code == 200
        rows = _member_rows(users_db, pid, user.id)
        assert len(rows) == 1, rows   # UNIQUE(project_id,user_id)：upsert 不新增行
        row = rows[0]
        assert row["status"] == "active" and row["role"] == "member", row
        assert row["left_at"] is None, row
        assert int(row["invited_by"]) == admin.id, row
        st = _sql(users_db, "SELECT status FROM invitations WHERE id=?", (inv2["id"],))
        assert st[0]["status"] == "accepted", st
    finally:
        _app_mod.authm.delete_user(user.id)
        _app_mod.authm.delete_user(admin.id)


def test_a3_accept_on_archived_and_deleted_project(auth_headers, users_db):
    """非法状态联动（方案 4.2 状态机【补缺 #R24】）：归档批量置 pending→expired
    （评审 W4#3/#18），其后 accept → 409；恢复 active 不复活旧邀请（inv1 仍
    expired）；新建邀请后软删项目批量置 pending→revoked，其后 accept → 409、
    DELETE → 404（软删资源不可见优先于 409）。"""
    user = _mk_user("w4bd_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        inv1 = _invite(client, auth_headers, pid, user.id)
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=auth_headers).status_code == 200
        rows = _sql(users_db, "SELECT status FROM invitations WHERE id=?", (inv1["id"],))
        assert rows[0]["status"] == "expired", rows   # 归档批量过期（同事务落库）
        r = client.post(f"/api/v2/invitations/{inv1['id']}/accept", headers=user.headers)
        assert r.status_code == 409, r.text
        # 恢复 active：旧邀请不复活（R24），新建 inv2 验软删批量撤销
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "active"},
                            headers=auth_headers).status_code == 200
        rows = _sql(users_db, "SELECT status FROM invitations WHERE id=?", (inv1["id"],))
        assert rows[0]["status"] == "expired", rows   # 恢复不复活旧邀请
        inv2 = _invite(client, auth_headers, pid, user.id)
        assert client.delete(f"/api/v2/projects/{pid}",
                             headers=auth_headers).status_code == 200
        rows = _sql(users_db, "SELECT status FROM invitations WHERE id=?", (inv2["id"],))
        assert rows[0]["status"] == "revoked", rows   # 软删联动批量撤销
        rows = _sql(users_db, "SELECT status FROM invitations WHERE id=?", (inv1["id"],))
        assert rows[0]["status"] == "expired", rows   # 非 pending 不动
        r = client.post(f"/api/v2/invitations/{inv2['id']}/accept", headers=user.headers)
        assert r.status_code == 409, r.text
        r = client.delete(f"/api/v2/invitations/{inv2['id']}", headers=user.headers)
        assert r.status_code == 404, r.text   # 软删项目下资源一律不可见
    finally:
        _app_mod.authm.delete_user(user.id)


# ====== 发起校验（参数/非法状态） ======

def test_a1_create_invitation_validation(auth_headers):
    """缺 user_id/未知字段/role≠member → 400；user_id 非整数 → 400；目标不存在 →
    404；非 approved → 400；已是 active 成员/自邀 → 409。"""
    pending = _mk_user("w4bpu_", approve=False)
    outsider = _mk_user("w4bpo_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        for body, code in (({}, 400),
                           ({"user_id": outsider.id, "extra": 1}, 400),
                           ({"user_id": outsider.id, "role": "owner"}, 400),
                           ({"user_id": outsider.id, "role": "admin"}, 400),
                           ({"user_id": "abc"}, 400),
                           ({"user_id": 99999999}, 404),
                           ({"user_id": pending.id}, 400)):
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json=body, headers=auth_headers)
            assert r.status_code == code, (body, r.status_code, r.text)
        # 自邀（owner 已是成员）→ 409
        me = _app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"]
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": int(me)}, headers=auth_headers)
        assert r.status_code == 409, r.text
        # 已是 active 成员 → 409
        _sql(udb, "INSERT INTO project_members(project_id, user_id, role, status,"
                  " joined_at) VALUES(?,?, 'member', 'active', datetime('now'))",
             (pid, outsider.id))
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": outsider.id}, headers=auth_headers)
        assert r.status_code == 409, r.text
    finally:
        _app_mod.authm.delete_user(pending.id)
        _app_mod.authm.delete_user(outsider.id)


def test_a1_archived_forbid_and_dup_pending_with_existing(auth_headers):
    """发起面补例（评审 W4#12/#6/#19）：archived 项目 POST → 403；同一
    (project, invitee) 在 pending 存续期间二次 POST → 409 且响应体带
    code='invite_duplicate' 与既有邀请行（方案 4.4 去重「返回既有邀请」）。"""
    user = _mk_user("w4bpd_")
    other = _mk_user("w4bpd2_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        inv = _invite(client, auth_headers, pid, user.id)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": user.id}, headers=auth_headers)
        assert r.status_code == 409, r.text
        body = r.json()
        assert body.get("code") == "invite_duplicate", body
        assert (body.get("invitation") or {}).get("id") == inv["id"], body
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": other.id}, headers=auth_headers)
        assert r.status_code == 403, r.text   # archived 拒发起（评审 W4#12）
    finally:
        _app_mod.authm.delete_user(user.id)
        _app_mod.authm.delete_user(other.id)


# ====== 并发写 ======

def test_a1_concurrent_double_accept_no_tearing(auth_headers, users_db):
    """同一邀请双线程 accept：响应恰一次 200、一次 409（评审 W4#14 收紧——双
    200 即挂）；终态不撕裂——恰一条 active 成员行、邀请 status='accepted'。"""
    user = _mk_user("w4bca_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        inv = _invite(client, auth_headers, pid, user.id)
        barrier = threading.Barrier(2)
        results: list = []

        def _accept(tag: str):
            c = TestClient(_app_mod.app)
            barrier.wait(timeout=30)
            try:
                r = c.post(f"/api/v2/invitations/{inv['id']}/accept", headers=user.headers)
                results.append((tag, r.status_code))
            except Exception as e:  # noqa: BLE001 - 收集后统一断言
                results.append((tag, "exc:" + repr(e)))

        t1 = threading.Thread(target=_accept, args=("a",))
        t2 = threading.Thread(target=_accept, args=("b",))
        t1.start(); t2.start()
        t1.join(timeout=60); t2.join(timeout=60)
        assert not t1.is_alive() and not t2.is_alive(), "accept 线程未在超时内结束"
        assert results and all(code in (200, 409) for _, code in results), results
        assert sorted(code for _, code in results) == [200, 409], results   # 恰一次 200 一次 409（评审 W4#14）
        rows = _member_rows(users_db, pid, user.id)
        act = [r for r in rows if r["status"] == "active"]
        assert len(act) == 1 and act[0]["role"] == "member", rows
        st = _sql(users_db, "SELECT status FROM invitations WHERE id=?", (inv["id"],))
        assert st[0]["status"] == "accepted", st
    finally:
        _app_mod.authm.delete_user(user.id)


def test_a1_concurrent_accept_vs_revoke_consistent(auth_headers, users_db):
    """accept×revoke 对冲：响应恰一次 200、一次 409（评审 W4#14 收紧——双 200
    即挂）；终态一致——accepted⇔成员 active、revoked⇔无 active 成员行。"""
    user = _mk_user("w4bcv_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        inv = _invite(client, auth_headers, pid, user.id)
        barrier = threading.Barrier(2)
        results: list = []

        def _act(fn, tag: str):
            c = TestClient(_app_mod.app)
            barrier.wait(timeout=30)
            try:
                r = fn(c)
                results.append((tag, r.status_code))
            except Exception as e:  # noqa: BLE001 - 收集后统一断言
                results.append((tag, "exc:" + repr(e)))

        t1 = threading.Thread(target=_act, args=(
            lambda c: c.post(f"/api/v2/invitations/{inv['id']}/accept",
                             headers=user.headers), "accept"))
        t2 = threading.Thread(target=_act, args=(
            lambda c: c.delete(f"/api/v2/invitations/{inv['id']}",
                               headers=auth_headers), "revoke"))
        t1.start(); t2.start()
        t1.join(timeout=60); t2.join(timeout=60)
        assert not t1.is_alive() and not t2.is_alive(), "对冲线程未在超时内结束"
        assert results and all(code in (200, 409) for _, code in results), results
        assert sorted(code for _, code in results) == [200, 409], results   # 恰一次 200 一次 409（评审 W4#14）
        st = _sql(users_db, "SELECT status FROM invitations WHERE id=?", (inv["id"],))
        rows = _member_rows(users_db, pid, user.id)
        act = [r for r in rows if r["status"] == "active"]
        if st[0]["status"] == "accepted":
            assert len(act) == 1, (st, rows)
        else:
            assert st[0]["status"] == "revoked", st
            assert not act, (st, rows)
    finally:
        _app_mod.authm.delete_user(user.id)
