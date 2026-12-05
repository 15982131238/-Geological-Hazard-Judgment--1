# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_projects.py - W3 项目/成员/转让/记录索引（验收 A1/A5/A6）

覆盖工单 W3 ①④：
- A1 DDL 幂等：init_db 两次无报错、三表在位；project_auth.py 为唯一 role 判定
  入口（grep "role ==|role in" 仅命中 project_auth.py 作下限 + AST Compare 级
  检测抓下标式写法 row["role"] ==，豁免面=project_auth.py 全文与 auth_module 的
  normalize_role/is_admin_role 函数体，评审2#R8/R10）
- A5 成员/转让：owner 不可移出自己/不可退出 → 409；转让目标须 active 成员且
  非本人（非 active → 400、本人 → 409）；转让成功后旧 owner 降 member、新
  owner 可 manage；失败路径不留半态（projects.owner_id 与成员行不半改）；
  PATCH members {role:'owner'} 等价转让（【补缺 #R18】其余 role 取值 → 400）
- A6 GET /projects/{pid}/tasks：条数==project_tasks 行数（读索引不扫盘，
  决策 #12——「盘上有文件但无索引行」不出现、「有索引行但无盘文件」出现）；
  ?status= 过滤结果与逐条 JSON status 一致；非法 status 词 → 400；
  摘要列本期留空（W5 回填，禁止猜值）；注销用户 owner_name=「已注销用户」（【补缺 #R23】）；
  行含 finalized=已复核定稿（最新一轮 review_records.verdict='pass'，评审2#R13）；
  项目卡 members_preview（【补缺 #R50】/评审2#R17）、成员出参 status 与
  member_count 排除非 approved（【补缺 #R27】/评审2#R20）、GET /my-tasks
  （【补缺 #R9】/评审2#R14）、混传 transfer 预检（评审2#R2）、转让 CAS 回滚
  确定性（评审2#R11）
- 项目 CRUD：name 2-50/description ≤500/同 owner 重名 409/archived 只读/软删 404

成员行经 sqlite3 直插 project_members（本期无邀请接口，W4 邀请票补 API 后改走 API）。
所有 /api/v2 请求携带 Authorization: Bearer 头；全程规则化端点，不触真实模型。
"""
from __future__ import annotations
import ast
import json
import re
import sqlite3
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi import HTTPException
from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w3proj", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w3proj"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"


def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W3-proj-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _add_member(users_db, pid, uid, role: str = "member") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?, 'active', datetime('now'))", (pid, uid, role))
        conn.commit()
    finally:
        conn.close()


def _mk_project(client, headers, tag: str = "w3p") -> int:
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
    payload = {"image_hashes": ["w3ph" + uuid.uuid4().hex[:12] + "0" * 47]}
    payload.update(extra)
    if payload.get("project_id") and not payload.get("point_id"):
        payload["point_id"] = _point_id(client, headers, payload["project_id"])   # W2①
    r = client.post("/api/v2/analysis-tasks", json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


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


def _owner_id(users_db, pid) -> int:
    conn = sqlite3.connect(str(users_db))
    try:
        row = conn.execute("SELECT owner_id FROM projects WHERE id=?", (pid,)).fetchone()
        return int(row[0])
    finally:
        conn.close()


def _index_count(users_db, pid) -> int:
    conn = sqlite3.connect(str(users_db))
    try:
        return int(conn.execute(
            "SELECT COUNT(*) FROM project_tasks WHERE project_id=?", (pid,)).fetchone()[0])
    finally:
        conn.close()


# ====== A1：DDL 幂等 + role 判定唯一入口 ======

def test_a1_init_db_idempotent_and_tables_exist(users_db):
    """init_db 连跑两次无报错（幂等）；projects/project_members/project_tasks 在位。"""
    am = _app_mod.authm
    am.init_db()
    am.init_db()   # 第二次：IF NOT EXISTS 幂等，不得报错
    conn = sqlite3.connect(str(users_db))
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"projects", "project_members", "project_tasks"} <= names, sorted(names)
    finally:
        conn.close()


def _role_compare_hits():
    """AST Compare 级 role 比较检测（评审2#R8/R10）：Compare 任一侧命中
    Name id=='role' / Attribute attr=='role' / Subscript slice 常量=='role'
    即报——抓得住 grep 漏掉的 row["role"] == 下标式写法。
    豁免面=project_auth.py 全文 + auth_module 的 normalize_role/is_admin_role
    函数体（归一化/判定的唯一自留地）。"""
    allow = {"project_auth.py": None,
             "auth_module.py": {"normalize_role", "is_admin_role"}}
    hits = []
    for p in sorted((ROOT / "13_backend").glob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        fn_of = {}
        for fn in [n for n in ast.walk(tree)
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            for sub in ast.walk(fn):
                fn_of.setdefault(id(sub), fn.name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            touch = False
            for o in [node.left] + list(node.comparators):
                for n in ast.walk(o):
                    if isinstance(n, ast.Name) and n.id == "role":
                        touch = True
                    elif isinstance(n, ast.Attribute) and n.attr == "role":
                        touch = True
                    elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) \
                            and n.slice.value == "role":
                        touch = True
            if not touch:
                continue
            p_allow = allow.get(p.name, set())
            if p_allow is None:
                continue
            fn = fn_of.get(id(node), "<module>")
            if fn in p_allow:
                continue
            hits.append(f"{p.name}:{node.lineno} in {fn}")
    return hits


def test_a1_role_compare_only_in_project_auth():
    """A1：13_backend 全树 grep "role ==|role in" 仅命中 project_auth.py（下限），
    且 AST Compare 级检测（Name/Attribute/Subscript 命中 role）除豁免面外零命中
    （评审2#R8/R10：堵住 row["role"] == 等 grep 漏网写法）。"""
    hits = []
    for p in sorted((ROOT / "13_backend").glob("*.py")):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"role ==|role in", line):
                hits.append(f"{p.name}:{i}")
    assert hits, "13_backend 应有 project_auth.py 承载角色判定"
    assert all(h.startswith("project_auth.py:") for h in hits), hits
    assert _role_compare_hits() == [], _role_compare_hits()


# ====== 项目 CRUD 与校验 ======

def test_project_crud_validation_and_rename_conflict(auth_headers):
    client = TestClient(_app_mod.app)
    try:
        # name 2-50 字、description ≤500（方案 4.2 字段要点）→ 400
        for body in ({"name": "短"}, {"name": "长" * 51},
                     {"name": "正常项目名", "description": "长" * 501}):
            r = client.post("/api/v2/projects", json=body, headers=auth_headers)
            assert r.status_code == 400, (body.get("name", "")[:6], r.text)
        r = client.post("/api/v2/projects", json={"name": "长" * 50, "description": "描" * 500},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        name = "w3c项目" + uuid.uuid4().hex[:8]
        r = client.post("/api/v2/projects", json={"name": name, "description": "巡查组"},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        project = r.json()["project"]
        pid = project["id"]
        assert project["status"] == "active" and project["invite_policy"] == "owner_only"
        # 同 owner 重名 → 409
        r = client.post("/api/v2/projects", json={"name": name}, headers=auth_headers)
        assert r.status_code == 409, r.text
        # 列表/详情
        body = client.get("/api/v2/projects", headers=auth_headers).json()
        assert any(p["id"] == pid for p in body["projects"]), body
        item = next(p for p in body["projects"] if p["id"] == pid)
        assert item["my_role"] == "owner"
        assert {"id", "name", "status", "my_role", "owner_name", "member_count",
                "task_count", "last_task_at"} <= set(item), item
        # 项目卡头像叠取数（【补缺 #R50】/评审2#R17）：≤3 位成员展示名
        assert "members_preview" in item and isinstance(item["members_preview"], list), item
        assert 0 < len(item["members_preview"]) <= 3, item["members_preview"]
        assert all(isinstance(s, str) and s for s in item["members_preview"]), item
        detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()
        assert set(detail) == {"project", "my_role", "members", "stats"}, detail
        assert detail["my_role"] == "owner"
        # 成员出参含账号状态（【补缺 #R27】/评审2#R20）：approved 不标灰
        owner_row = next(m for m in detail["members"] if m["role"] == "owner")
        assert owner_row["status"] == "approved", owner_row
        # stats 定死四键（【补缺 #R51】）；open_invites=未决 pending 计数（W4 起
        # 真实取数，本用例无邀请应为 0）
        assert set(detail["stats"]) == {"task_count", "member_count", "last_task_at",
                                        "open_invites"}, detail["stats"]
        assert detail["stats"]["open_invites"] == 0
        # 改名 OK；invite_policy 非法 → 400
        r = client.patch(f"/api/v2/projects/{pid}", json={"name": name + "改"},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["project"]["name"] == name + "改", r.text
        r = client.patch(f"/api/v2/projects/{pid}", json={"invite_policy": "anyone"},
                         headers=auth_headers)
        assert r.status_code == 400, r.text
        # 归档 → 只读（owner 写也 403）→ 恢复 active → 再写 OK
        r = client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["project"]["status"] == "archived", r.text
        r = client.patch(f"/api/v2/projects/{pid}", json={"name": name + "再改"},
                         headers=auth_headers)
        assert r.status_code == 403, r.text
        r = client.patch(f"/api/v2/projects/{pid}", json={"status": "active"},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["project"]["status"] == "active", r.text
        # 软删 → {ok, deleted:1}；其后一律 404
        r = client.delete(f"/api/v2/projects/{pid}", headers=auth_headers)
        assert r.status_code == 200 and r.json() == {"ok": True, "deleted": 1}, r.text
        assert client.get(f"/api/v2/projects/{pid}",
                          headers=auth_headers).status_code == 404
    finally:
        pass


def test_project_visibility_404_for_non_member(auth_headers):
    """项目对非成员不可见 → 404（防探测，决策 #16）；member 改项目 → 403。"""
    member = _mk_user("w3vis_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        # 非成员（未入组）
        assert client.get(f"/api/v2/projects/{pid}", headers=member.headers).status_code == 404
        assert client.get(f"/api/v2/projects/{pid}/tasks",
                          headers=member.headers).status_code == 404
        assert client.get(f"/api/v2/projects/{pid}/members",
                          headers=member.headers).status_code == 404
        # 非成员 POST leave → 404（评审2#R12：leave 同样先过可见性判定）
        assert client.post(f"/api/v2/projects/{pid}/leave",
                           headers=member.headers).status_code == 404
        # 入组后可见，但改项目（管理面）→ 403
        _add_member(_users_db(), pid, member.id)
        assert client.get(f"/api/v2/projects/{pid}", headers=member.headers).status_code == 200
        r = client.patch(f"/api/v2/projects/{pid}", json={"name": "w3夺权" + uuid.uuid4().hex[:6]},
                         headers=member.headers)
        assert r.status_code == 403, r.text
    finally:
        _app_mod.authm.delete_user(member.id)


def _users_db():
    """隔离 users 库路径（conftest users_db autouse 已把 auth_module.USERS_DB 指过去）。"""
    return Path(_app_mod.authm.USERS_DB)


# ====== A5：成员/退出/转让 ======

def test_a5_member_remove_and_leave_409_rules(auth_headers):
    """owner 不可移出自己/不可退出 → 409；member 无管理面权限（移出调用 403，
    自助退出走 leave）；移出/退出后对该项目不可见（404）。"""
    member = _mk_user("w3mem_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(udb, pid, member.id)
        # owner 移出自己 → 409（工单 A5：owner 不可移出）
        r = client.delete(f"/api/v2/projects/{pid}/members/{_uid_of(auth_headers, udb, pid)}",
                          headers=auth_headers)
        assert r.status_code == 409, r.text
        # owner 退出 → 409
        r = client.post(f"/api/v2/projects/{pid}/leave", headers=auth_headers)
        assert r.status_code == 409, r.text
        # member 调移出（含移出自己）→ 403（评审2#R7 注释对齐：管理面
        # require_project_admin 先拦；「移出自己 → 409」仅 owner/admin 自移可达，
        # member 自助退出走 leave）
        r = client.delete(f"/api/v2/projects/{pid}/members/{member.id}", headers=member.headers)
        assert r.status_code == 403, r.text
        # member 退出 → 200，退出后不可见
        r = client.post(f"/api/v2/projects/{pid}/leave", headers=member.headers)
        assert r.status_code == 200 and r.json() == {"ok": True}, r.text
        assert client.get(f"/api/v2/projects/{pid}", headers=member.headers).status_code == 404
        # 再退出（非 active 成员）→ 404
        r = client.post(f"/api/v2/projects/{pid}/leave", headers=member.headers)
        assert r.status_code == 404, r.text
        # owner 移出 member（已是 left 状态）→ 404
        r = client.delete(f"/api/v2/projects/{pid}/members/{member.id}", headers=auth_headers)
        assert r.status_code == 404, r.text
    finally:
        _app_mod.authm.delete_user(member.id)


def test_a5_owner_cannot_be_removed_by_admin(auth_headers):
    """admin 移出 owner → 409（owner 不可被移出，须先转让，决策 #51）。"""
    admin = _mk_user("w3adm_", role="admin")
    member = _mk_user("w3rm_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(udb, pid, member.id)
        r = client.delete(f"/api/v2/projects/{pid}/members/{_uid_of(auth_headers, udb, pid)}",
                          headers=admin.headers)
        assert r.status_code == 409, r.text
        # admin 移出普通成员 → 200
        r = client.delete(f"/api/v2/projects/{pid}/members/{member.id}", headers=admin.headers)
        assert r.status_code == 200 and r.json() == {"ok": True, "removed_uid": member.id}, r.text
    finally:
        _app_mod.authm.delete_user(admin.id)
        _app_mod.authm.delete_user(member.id)


def _uid_of(headers, users_db, pid) -> int:
    """取项目 owner 的 users.id（projects.owner_id 双写冗余可直读）。"""
    return _owner_id(users_db, pid)


def test_a5_transfer_semantics_and_no_half_state(auth_headers):
    """转让（决策 #51）：非成员目标 → 400、本人 → 409、left 成员 → 400，且失败
    不留半态（owner_id 与成员行不变）；成功后旧 owner 降 member、新 owner 可
    manage（PATCH name 200），旧 owner 写 → 403；PATCH members {role:'owner'}
    等价转让（【补缺 #R18】role=member/admin → 400）。"""
    target = _mk_user("w3tr_")
    outsider = _mk_user("w3tro_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        owner_uid = _owner_id(udb, pid)
        _add_member(udb, pid, target.id)
        # 转让给非成员 → 400，且不留半态
        r = client.patch(f"/api/v2/projects/{pid}", json={"transfer_to": outsider.id},
                         headers=auth_headers)
        assert r.status_code == 400, r.text
        assert _owner_id(udb, pid) == owner_uid
        assert [m for m in _member_rows(udb, pid) if m["role"] == "owner"] == \
            [{"user_id": owner_uid, "role": "owner", "status": "active"}]
        # 转让给自己（现任 owner）→ 409
        r = client.patch(f"/api/v2/projects/{pid}", json={"transfer_to": owner_uid},
                         headers=auth_headers)
        assert r.status_code == 409, r.text
        assert _owner_id(udb, pid) == owner_uid
        # 转让成功：旧 owner 降 member、新 owner 可 manage
        r = client.patch(f"/api/v2/projects/{pid}", json={"transfer_to": target.id},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["project"]["owner_id"] == target.id, r.text
        assert _owner_id(udb, pid) == target.id
        roles = {m["user_id"]: m["role"] for m in _member_rows(udb, pid) if m["status"] == "active"}
        assert roles.get(owner_uid) == "member" and roles.get(target.id) == "owner", roles
        # 新 owner 可 manage；旧 owner 写 → 403
        r = client.patch(f"/api/v2/projects/{pid}", json={"name": "w3转让后" + uuid.uuid4().hex[:6]},
                         headers=target.headers)
        assert r.status_code == 200, r.text
        r = client.patch(f"/api/v2/projects/{pid}", json={"name": "w3旧主" + uuid.uuid4().hex[:6]},
                         headers=auth_headers)
        assert r.status_code == 403, r.text
        # PATCH members {role:'owner'} 等价转让（转回原 owner）
        r = client.patch(f"/api/v2/projects/{pid}/members/{owner_uid}", json={"role": "owner"},
                         headers=target.headers)
        assert r.status_code == 200 and r.json()["project"]["owner_id"] == owner_uid, r.text
        # 其余 role 取值 → 400（【补缺 #R18】MVP 只支持转让）
        for bad in ({"role": "member"}, {"role": "admin"}, {"role": "reviewer"}, {}):
            r = client.patch(f"/api/v2/projects/{pid}/members/{target.id}", json=bad,
                             headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
        # 转让给已退出成员 → 400，且不留半态
        assert client.post(f"/api/v2/projects/{pid}/leave",
                           headers=target.headers).status_code == 200
        rows_before = _member_rows(udb, pid)
        r = client.patch(f"/api/v2/projects/{pid}", json={"transfer_to": target.id},
                         headers=auth_headers)
        assert r.status_code == 400, r.text
        assert _owner_id(udb, pid) == owner_uid
        assert _member_rows(udb, pid) == rows_before
    finally:
        _app_mod.authm.delete_user(target.id)
        _app_mod.authm.delete_user(outsider.id)


def test_patch_mixed_transfer_precheck_no_half_state(auth_headers):
    """混传 {name,…,transfer_to} 写前预检（评审2#R2）：转让目标不合法（非成员
    → 400、现任 owner → 409）时 name 不得落库；目标合法时字段与转让同请求生效。"""
    target = _mk_user("w3mix_")
    outsider = _mk_user("w3mixo_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        owner_uid = _owner_id(udb, pid)
        _add_member(udb, pid, target.id)
        old_name = client.get(f"/api/v2/projects/{pid}",
                              headers=auth_headers).json()["project"]["name"]
        # transfer 目标非成员 → 400，name 不得已改
        r = client.patch(f"/api/v2/projects/{pid}",
                         json={"name": "w3混传" + uuid.uuid4().hex[:6],
                               "transfer_to": outsider.id},
                         headers=auth_headers)
        assert r.status_code == 400, r.text
        detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()["project"]
        assert detail["name"] == old_name, detail
        assert _owner_id(udb, pid) == owner_uid
        # transfer 目标=现任 owner → 409，name 同样不改
        r = client.patch(f"/api/v2/projects/{pid}",
                         json={"name": "w3混传" + uuid.uuid4().hex[:6],
                               "transfer_to": owner_uid},
                         headers=auth_headers)
        assert r.status_code == 409, r.text
        detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()["project"]
        assert detail["name"] == old_name, detail
        assert _owner_id(udb, pid) == owner_uid
        # 混传成功：name 与 owner 都生效
        new_name = "w3混传成" + uuid.uuid4().hex[:6]
        r = client.patch(f"/api/v2/projects/{pid}",
                         json={"name": new_name, "transfer_to": target.id},
                         headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["project"]["name"] == new_name
        assert _owner_id(udb, pid) == target.id
    finally:
        _app_mod.authm.delete_user(target.id)
        _app_mod.authm.delete_user(outsider.id)


def test_a5_transfer_cas_rollback_no_half_state(auth_headers, monkeypatch):
    """CAS 回滚分支确定性覆盖（评审2#R11）：在换主 UPDATE 落账前模拟并发转让已
    换主——本次转让 409 且终态==并发方完整态（projects.owner_id==并发方、恰一条
    active owner 成员行==并发方），本方写入全部回滚、无半态。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None, "app 装载后 project_auth 应在 sys.modules"
    winner, third = _mk_user("w3casW_"), _mk_user("w3casT_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    real_conn = pa._conn
    fired = {"n": False}
    try:
        pid = _mk_project(client, auth_headers)
        a_id = _owner_id(udb, pid)
        _add_member(udb, pid, winner.id)
        _add_member(udb, pid, third.id)

        class _Seam:
            """代理连接：CAS 换主 UPDATE 前插入一次并发转让完整落账（TOCTOU 模拟）。"""

            def __init__(self, real):
                self._real = real

            def execute(self, sql, *args):
                if not fired["n"] and sql.strip().startswith("UPDATE projects SET owner_id="):
                    fired["n"] = True
                    c2 = real_conn()
                    try:
                        with c2:
                            now = "2026-01-01T00:00:00+0000"
                            c2.execute(
                                "UPDATE projects SET owner_id=?, updated_at=? WHERE id=?",
                                (winner.id, now, pid))
                            c2.execute(
                                "UPDATE project_members SET role='member'"
                                " WHERE project_id=? AND user_id=?", (pid, a_id))
                            c2.execute(
                                "UPDATE project_members SET role='owner'"
                                " WHERE project_id=? AND user_id=? AND status='active'",
                                (pid, winner.id))
                    finally:
                        c2.close()
                return self._real.execute(sql, *args)

            def __enter__(self):
                return self._real.__enter__()

            def __exit__(self, *exc):
                return self._real.__exit__(*exc)

            def close(self):
                self._real.close()

        monkeypatch.setattr(pa, "_conn", lambda: _Seam(real_conn()))
        try:
            pa.transfer_owner(pid, third.id, a_id)
            raise AssertionError("CAS 撞线应 409")
        except HTTPException as e:
            assert e.status_code == 409, (e.status_code, e.detail)
        assert fired["n"] is True
        # 终态==并发方完整态：恰一条 active owner==winner；本方降主/升主写入全回滚
        assert _owner_id(udb, pid) == winner.id
        rows = _member_rows(udb, pid)
        owners = [m for m in rows if m["role"] == "owner" and m["status"] == "active"]
        assert [m["user_id"] for m in owners] == [winner.id], rows
        roles = {m["user_id"]: m["role"] for m in rows if m["status"] == "active"}
        assert roles.get(a_id) == "member", roles
        assert roles.get(third.id) == "member", roles
    finally:
        monkeypatch.setattr(pa, "_conn", real_conn, raising=False)
        _app_mod.authm.delete_user(winner.id)
        _app_mod.authm.delete_user(third.id)


def test_patch_mixed_atomic_rollback_on_concurrent_takeover(auth_headers, monkeypatch):
    """混传单事务原子性·并发换主（评审3#R2）：{name, transfer_to} 预检通过后、
    name 落账前目标被并发升主（a 降 member）——转让步被函数内复核拦截（403），
    name 已写入随单事务整体回滚（不留半请求态），终态==并发方完整换主态。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None, "app 装载后 project_auth 应在 sys.modules"
    third = _mk_user("w3mixC_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    real_conn = pa._conn
    fired = {"n": False}
    try:
        pid = _mk_project(client, auth_headers)
        a_id = _owner_id(udb, pid)
        _add_member(udb, pid, third.id)
        old_name = client.get(f"/api/v2/projects/{pid}",
                              headers=auth_headers).json()["project"]["name"]

        class _Seam:
            """代理连接：首条 UPDATE projects（name 落账）前插入一次并发换主
            完整落账（TOCTOU 模拟；strike 独立连接须在本事务第一条 DML 前 fire，
            避免外层写锁下 SQLITE_BUSY）。"""

            def __init__(self, real):
                self._real = real

            def execute(self, sql, *args):
                if not fired["n"] and sql.strip().startswith("UPDATE projects"):
                    fired["n"] = True
                    c2 = real_conn()
                    try:
                        with c2:
                            now = "2026-01-01T00:00:00+0000"
                            c2.execute(
                                "UPDATE projects SET owner_id=?, updated_at=? WHERE id=?",
                                (third.id, now, pid))
                            c2.execute(
                                "UPDATE project_members SET role='member'"
                                " WHERE project_id=? AND user_id=?", (pid, a_id))
                            c2.execute(
                                "UPDATE project_members SET role='owner'"
                                " WHERE project_id=? AND user_id=? AND status='active'",
                                (pid, third.id))
                    finally:
                        c2.close()
                return self._real.execute(sql, *args)

            def __enter__(self):
                return self._real.__enter__()

            def __exit__(self, *exc):
                return self._real.__exit__(*exc)

            def close(self):
                self._real.close()

        monkeypatch.setattr(pa, "_conn", lambda: _Seam(real_conn()))
        r = client.patch(f"/api/v2/projects/{pid}",
                         json={"name": "w3原子" + uuid.uuid4().hex[:6],
                               "transfer_to": third.id},
                         headers=auth_headers)
        assert r.status_code == 403, r.text   # a 已被并发降权，转让复核拦截
        assert fired["n"] is True
        detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()["project"]
        assert detail["name"] == old_name, detail   # name 随单事务整体回滚
        # 终态==并发方完整换主态：owner=third、恰一条 active owner==third
        assert _owner_id(udb, pid) == third.id
        rows = _member_rows(udb, pid)
        owners = [m for m in rows if m["role"] == "owner" and m["status"] == "active"]
        assert [m["user_id"] for m in owners] == [third.id], rows
        roles = {m["user_id"]: m["role"] for m in rows if m["status"] == "active"}
        assert roles.get(a_id) == "member", roles
    finally:
        monkeypatch.setattr(pa, "_conn", real_conn, raising=False)
        _app_mod.authm.delete_user(third.id)


def test_patch_mixed_atomic_rollback_on_target_left(auth_headers, monkeypatch):
    """混传单事务原子性·目标并发退出（评审3#R2）：预检通过后目标在 name 落账前
    并发退出（status='left'）——转让步 400（非 active 成员），name 已写入随单
    事务整体回滚，owner 与成员状态保持并发后的真实态。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None, "app 装载后 project_auth 应在 sys.modules"
    third = _mk_user("w3mixL_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    real_conn = pa._conn
    fired = {"n": False}
    try:
        pid = _mk_project(client, auth_headers)
        a_id = _owner_id(udb, pid)
        _add_member(udb, pid, third.id)
        old_name = client.get(f"/api/v2/projects/{pid}",
                              headers=auth_headers).json()["project"]["name"]

        class _Seam:
            """代理连接：首条 UPDATE projects（name 落账）前把转让目标置 left。"""

            def __init__(self, real):
                self._real = real

            def execute(self, sql, *args):
                if not fired["n"] and sql.strip().startswith("UPDATE projects"):
                    fired["n"] = True
                    c2 = real_conn()
                    try:
                        with c2:
                            c2.execute(
                                "UPDATE project_members SET status='left'"
                                " WHERE project_id=? AND user_id=?", (pid, third.id))
                    finally:
                        c2.close()
                return self._real.execute(sql, *args)

            def __enter__(self):
                return self._real.__enter__()

            def __exit__(self, *exc):
                return self._real.__exit__(*exc)

            def close(self):
                self._real.close()

        monkeypatch.setattr(pa, "_conn", lambda: _Seam(real_conn()))
        r = client.patch(f"/api/v2/projects/{pid}",
                         json={"name": "w3原子L" + uuid.uuid4().hex[:6],
                               "transfer_to": third.id},
                         headers=auth_headers)
        assert r.status_code == 400, r.text   # 目标已非 active 成员
        assert fired["n"] is True
        detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()["project"]
        assert detail["name"] == old_name, detail   # name 随单事务整体回滚
        assert _owner_id(udb, pid) == a_id          # owner 不动
        rows = _member_rows(udb, pid)
        owners = [m for m in rows if m["role"] == "owner" and m["status"] == "active"]
        assert [m["user_id"] for m in owners] == [a_id], rows
        st = {m["user_id"]: m["status"] for m in rows}
        assert st.get(third.id) == "left", rows
    finally:
        monkeypatch.setattr(pa, "_conn", real_conn, raising=False)
        _app_mod.authm.delete_user(third.id)


# ====== A6：GET /projects/{pid}/tasks（读索引不扫盘，决策 #12） ======

def test_a6_project_tasks_index_filters_and_no_disk_scan(auth_headers, users_db):
    """A6：列表条数==project_tasks 行数；?status= 过滤结果与逐条 JSON status 一致；
    非法词 → 400；索引是唯一取数面（决策 #12）——「有索引行无盘文件」出现在列表、
    「有盘文件无索引行」不出现（不扫盘的双证）；摘要列留空（W5 回填，禁止猜值）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    t_queued = _create_task(client, auth_headers, project_id=pid)
    t_done = _create_task(client, auth_headers, project_id=pid)
    t_cancel = _create_task(client, auth_headers, project_id=pid)
    try:
        # t_done → COMPLETED（submit + review pass；创建者=项目 owner=manage）
        assert client.post(f"/api/v2/analysis-tasks/{t_done}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{t_done}/review", json={"verdict": "pass"},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED", r.text
        # t_cancel → CANCELLED（创建者取消）
        r = client.patch(f"/api/v2/analysis-tasks/{t_cancel}/status",
                         json={"status": "CANCELLED"}, headers=auth_headers)
        assert r.status_code == 200, r.text

        # 条数==索引行数（A6）
        body = client.get(f"/api/v2/projects/{pid}/tasks", headers=auth_headers).json()
        assert body["total"] == _index_count(users_db, pid) == 3, body
        assert {t["task_id"] for t in body["tasks"]} == {t_queued, t_done, t_cancel}
        # 出参字段（方案 7.2【补缺 #R33】）；摘要列留空（W5 回填前禁止猜值）
        item = next(t for t in body["tasks"] if t["task_id"] == t_done)
        for col in ("task_id", "status", "urgency", "hazard", "confidence", "risk_level",
                    "summary_text", "cost_tier", "thumb_ref", "image_count",
                    "created_at", "owner_name"):
            assert col in item, (col, item)
        for col in ("urgency", "hazard", "confidence", "risk_level", "summary_text",
                    "cost_tier", "thumb_ref"):
            assert item[col] == "", (col, item[col])
        assert item["image_count"] == 1
        # finalized=已复核定稿（最新一轮 review_records.verdict='pass'，评审2#R13）
        assert item["finalized"] is True, item
        assert next(t for t in body["tasks"] if t["task_id"] == t_queued)["finalized"] is False
        assert next(t for t in body["tasks"] if t["task_id"] == t_cancel)["finalized"] is False

        # ?status= 过滤与逐条 JSON status 一致（A6）
        body = client.get(f"/api/v2/projects/{pid}/tasks?status=COMPLETED",
                          headers=auth_headers).json()
        assert [t["task_id"] for t in body["tasks"]] == [t_done], body
        for t in body["tasks"]:
            jstatus = client.get(f"/api/v2/analysis-tasks/{t['task_id']}",
                                 headers=auth_headers).json()["status"]
            assert t["status"] == jstatus == "COMPLETED", (t, jstatus)
        body = client.get(f"/api/v2/projects/{pid}/tasks?status=QUEUED,CANCELLED",
                          headers=auth_headers).json()
        assert {t["task_id"] for t in body["tasks"]} == {t_queued, t_cancel}
        for t in body["tasks"]:
            jstatus = client.get(f"/api/v2/analysis-tasks/{t['task_id']}",
                                 headers=auth_headers).json()["status"]
            assert t["status"] == jstatus, (t, jstatus)
        # 非法 status 词 → 400
        r = client.get(f"/api/v2/projects/{pid}/tasks?status=BOGUS", headers=auth_headers)
        assert r.status_code == 400, r.text
        # 分页：limit/offset + total
        body = client.get(f"/api/v2/projects/{pid}/tasks?limit=2&offset=0&order=created_at_asc",
                          headers=auth_headers).json()
        assert body["total"] == 3 and len(body["tasks"]) == 2, body

        # 决策 #12 不扫盘双证
        phantom_id = "ts_phantom_" + uuid.uuid4().hex[:8]
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute(
                "INSERT INTO project_tasks(task_id, project_id, owner_uid, status,"
                " created_at, image_count) VALUES(?,?,?, 'QUEUED', datetime('now'), 0)",
                (phantom_id, pid, _owner_id(users_db, pid)))
            conn.commit()
        finally:
            conn.close()
        disk_id = "ts_diskonly_" + uuid.uuid4().hex[:8]
        TASK_DIR.mkdir(parents=True, exist_ok=True)
        (TASK_DIR / f"{disk_id}.json").write_text(json.dumps({
            "task_id": disk_id, "status": "COMPLETED", "project_id": pid,
            "owner_uid": _owner_id(users_db, pid), "image_hashes": [],
            "created_at": "2026-01-01T00:00:00+0000"}, ensure_ascii=False), encoding="utf-8")
        body = client.get(f"/api/v2/projects/{pid}/tasks", headers=auth_headers).json()
        ids = {t["task_id"] for t in body["tasks"]}
        assert phantom_id in ids, "有索引行（无盘文件）必须出现——列表读索引"
        assert disk_id not in ids, "有盘文件（无索引行）不得出现——列表不扫盘"
    finally:
        for tid in (t_queued, t_done, t_cancel):
            p = TASK_DIR / f"{tid}.json"
            if p.exists():
                p.unlink()


def test_a6_deleted_owner_shows_placeholder(auth_headers, users_db):
    """【补缺 #R23】创建者账号被删后列表 owner_name=「已注销用户」，任务仍可见。"""
    ghost = _mk_user("w3gho_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(udb, pid, ghost.id)
        tid = _create_task(client, ghost.headers, project_id=pid)
        try:
            _app_mod.authm.delete_user(ghost.id)
            body = client.get(f"/api/v2/projects/{pid}/tasks", headers=auth_headers).json()
            assert body["total"] == 1
            assert body["tasks"][0]["task_id"] == tid
            assert body["tasks"][0]["owner_name"] == "已注销用户", body["tasks"][0]
        finally:
            p = TASK_DIR / f"{tid}.json"
            if p.exists():
                p.unlink()
    finally:
        try:
            _app_mod.authm.delete_user(ghost.id)
        except Exception:  # noqa: BLE001 - 已删则忽略
            pass


def test_member_status_out_and_member_count_excludes_non_approved(auth_headers):
    """【补缺 #R27】（评审2#R20）：members 出参含账号 status（前端据此标灰
    「已停用」）；member_count 排除非 approved（rejected/disabled 不计活跃）；
    已注销用户行仍计（显示占位，非「已停用」）。"""
    u = _mk_user("w3st_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        _add_member(udb, pid, u.id)
        detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()
        m = next(x for x in detail["members"] if x["user_id"] == u.id)
        assert m["status"] == "approved", m
        assert detail["stats"]["member_count"] == 2, detail["stats"]
        n, _msg = _app_mod.authm.batch_set_status([u.id], "disabled", 0)
        assert n == 1
        detail = client.get(f"/api/v2/projects/{pid}", headers=auth_headers).json()
        m = next(x for x in detail["members"] if x["user_id"] == u.id)
        assert m["status"] == "disabled", m
        assert detail["stats"]["member_count"] == 1, detail["stats"]
    finally:
        _app_mod.authm.delete_user(u.id)


def test_my_tasks_lists_personal_records_only(auth_headers):
    """GET /api/v2/my-tasks（【补缺 #R9】/评审2#R14）：只列调用者名下
    project_id IS NULL 的记录（项目任务不入个人列表，他人记录不入）；出参同
    项目任务列表（含 finalized）；?status= 过滤、非法 status/order → 400。"""
    other = _mk_user("w3myt_")
    client = TestClient(_app_mod.app)
    tids = []
    try:
        pid = _mk_project(client, auth_headers)
        personal = _create_task(client, auth_headers)                  # 个人
        in_proj = _create_task(client, auth_headers, project_id=pid)   # 项目任务
        theirs = _create_task(client, other.headers)                   # 他人个人
        tids = [personal, in_proj, theirs]
        body = client.get("/api/v2/my-tasks", headers=auth_headers).json()
        ids = {t["task_id"] for t in body["tasks"]}
        assert personal in ids and in_proj not in ids and theirs not in ids, ids
        item = next(t for t in body["tasks"] if t["task_id"] == personal)
        for col in ("task_id", "status", "urgency", "hazard", "confidence", "risk_level",
                    "summary_text", "cost_tier", "thumb_ref", "image_count",
                    "created_at", "owner_name", "finalized"):
            assert col in item, (col, item)
        assert item["finalized"] is False, item
        # 他人调用只列自己名下
        body2 = client.get("/api/v2/my-tasks", headers=other.headers).json()
        ids2 = {t["task_id"] for t in body2["tasks"]}
        assert theirs in ids2 and personal not in ids2 and in_proj not in ids2, ids2
        # ?status= 过滤与校验
        body3 = client.get("/api/v2/my-tasks?status=QUEUED", headers=auth_headers).json()
        assert {t["task_id"] for t in body3["tasks"]} == {personal}, body3
        assert client.get("/api/v2/my-tasks?status=BOGUS",
                          headers=auth_headers).status_code == 400
        assert client.get("/api/v2/my-tasks?order=bogus",
                          headers=auth_headers).status_code == 400
    finally:
        for tid in tids:
            p = TASK_DIR / f"{tid}.json"
            if p.exists():
                p.unlink()
        _app_mod.authm.delete_user(other.id)
