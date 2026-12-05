# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w4_members_invites_boundaries.py - W4 成员与邀请边界/异常补充

在 test_invite_search_v2.py（9 条正面用例）与既有 test_invitations.py /
test_w4_invite_boundaries.py 之外，补齐验收标准中尚未覆盖的边界/异常面；
已覆盖项不重复（单字模糊三列、同名部门区分、手机号面、三态基线、项目授权 404
基线、include_pending 基线、接受/移除失权、冷却与 429、部门端点基线）。

本文件覆盖：
- 【安防】LIKE 通配符按字面（实现 auth_module.py:1062-1068 的 ESCAPE 转义）：
  q='%' 不得全表扫——返回者必经 SQL 复核其 display_name/real_name/username 字面
  含 '%'，无 '%' 者（username 亦无 '_'）不出；q='%%' → 空；q='_' 命中字面含 '_'
  者、username 无 '_' 的用户不出；字面组合（'%b…_x'）精确命中
- member_status 登记口径：pending 邀请过期（写 expires_at 到过去）→ invitable；
  被移出（status='removed'）→ invitable；joined 基线对照（与 test_invite_search_v2
  的 invited_pending/joined 用例互补）
- project_id 参数边界与错误序：pid='abc' → 400、pid='0'/不存在 → 404、
  pid=''/缺省 → 200 且 member_status 恒 ''（无上下文不泄露）；q 空先于 pid 判定 → 400
- department 过滤边界：department=NULL 的存量行搜索出参回落 org（COALESCE）；
  过滤词去空白（'  部门  ' 精确命中）；纯空白=不筛；不存在的部门 → 不出
- ⑨ 成员列表 include_pending 取值边界：缺省/=0 → 无 pending 键（既有调用方零感知）、
  =1/=2（真值）→ 追加 pending 且条目字段恰为六项；=abc → 422（query 类型层）；
  接受邀请后 pending 条目消失、成员行出现；普通成员（非 owner）可读
- 移除成员边界：移除非成员 → 404；移出 owner → 409（须先转让）；admin 移出自己
  （非 owner）→ 409（不可移除自己）；**admin 超集**移出 active 成员 → 200 且该成员
  从成员列表消失、其 GET 项目 → 404（与 W1 点位域 admin 403 口径故意不同）
- 越权/未认证：/users/search 与 /users/departments 无 Authorization 头 / 坏令牌 → 401

零出网：TestClient + 隔离 users 库（conftest users_db autouse），无模型调用、无外网；
所有 /api/v2 调用带 Authorization: Bearer 头；每个用例的搜索次数 ≤ 频控档
（GEA_RATE_SEARCH_PER_MIN=10/分/用户），且按用户分流。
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
_app_spec = _u.spec_from_file_location("appmod_w4rb", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w4rb"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

_BRIEF_FIELDS = {"user_id", "username", "display_name", "org", "department",
                 "member_status"}
_PENDING_FIELDS = {"user_id", "display_name", "department", "username",
                   "invitation_id", "invited_at"}


# ====== 夹具与助手（与 test_invite_search_v2.py 同口径） ======

def _mk_user(prefix: str, display_name: str = "", org: str = "",
             role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W4-rb-pass#2026", display_name=display_name or name,
                          org=org, department=org)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, display_name=display_name or name,
                           org=org, headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers, name=None) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": name or ("w4rb项目" + uuid.uuid4().hex[:8])},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _search(client, headers, q, **params):
    r = client.get("/api/v2/users/search", params={"q": q, **params}, headers=headers)
    assert r.status_code == 200, (q, r.status_code, r.text)
    out = r.json()["users"]
    for u in out:
        assert set(u) == _BRIEF_FIELDS and "phone" not in u, u
    return out


def _sql(users_db, sql, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _invite(client, headers, pid, uid) -> int:
    r = client.post(f"/api/v2/projects/{pid}/invitations", json={"user_id": uid},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["invitation"]["id"]


def _accept(client, headers, iid) -> None:
    assert client.post(f"/api/v2/invitations/{iid}/accept",
                       headers=headers).status_code == 200


def _status_of(client, headers, pid, tag, uid) -> str:
    users = _search(client, headers, tag, project_id=str(pid))
    return next(u["member_status"] for u in users if u["user_id"] == uid)


# ====== 【安防】LIKE 通配符按字面 ======

def test_w4_search_like_wildcards_are_literal(auth_headers, users_db):
    """q='%' 不得全表扫（返回者经 SQL 复核三列必含字面 '%'），q='%%' → 空；
    q='_' 只命中字面含 '_' 的名字；字面组合精确命中；无 '%'/'_' 的普通用户不出。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    lit = _mk_user("w4wb", display_name=f"a%b{tag}_x")   # username 无 '_'
    plain = _mk_user("w4wp", display_name=f"plain{tag}")  # username 无 '_'
    under = _mk_user("w4wu_", display_name=f"under{tag}")  # username 含 '_'
    try:
        # q='%'：结果集内每个人的三列至少一列字面含 '%'（SQL 复核），无 '%' 者不出
        users = _search(client, lit.headers, "%")
        ids = {u["user_id"] for u in users}
        assert lit.id in ids, ids
        assert plain.id not in ids and under.id not in ids, ids
        for u in users:
            row = _sql(users_db, "SELECT display_name, real_name, username FROM users"
                                 " WHERE id=?", (u["user_id"],))[0]
            assert any("%" in (row[k] or "") for k in row), (u["user_id"], row)
        # q='%%'：无人名含两个 '%' → 空（若转义失效会退化为全表扫）
        assert _search(client, plain.headers, "%%") == []
        # q='_'：命中字面 '_'（username 有 '_' 的 owner/under + display_name 有 '_' 的 lit）；
        # username 与姓名都无 '_' 的 plain 不出
        users = _search(client, under.headers, "_")
        ids = {u["user_id"] for u in users}
        assert under.id in ids and lit.id in ids, ids
        assert plain.id not in ids, ids
        # 字面组合 '_x'（含通配符字符的普通子串）精确命中
        users = _search(client, plain.headers, f"%b{tag}_x")
        assert lit.id in {u["user_id"] for u in users}, users
    finally:
        for u in (lit, plain, under):
            _app_mod.authm.delete_user(u.id)


# ====== member_status：过期 / 被移出 → invitable（登记口径） ======

def test_w4_member_status_expired_and_removed_invitable(auth_headers, users_db):
    """pending → invited_pending；过期（写 expires_at 到过去）→ invitable（不凭
    过期邀请锁人）；接受 → joined；被移出（status='removed'）→ invitable。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    inv_user = _mk_user("w4ebi_", display_name=f"inv{tag}")
    mem_user = _mk_user("w4ebm_", display_name=f"mem{tag}")
    try:
        pid = _mk_project(client, auth_headers)
        iid = _invite(client, auth_headers, pid, inv_user.id)
        assert _status_of(client, auth_headers, pid, tag, inv_user.id) == \
            "invited_pending"
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("UPDATE invitations SET expires_at=? WHERE id=?",
                         ("2000-01-01T00:00:00+0800", iid))
            conn.commit()
        finally:
            conn.close()
        assert _status_of(client, auth_headers, pid, tag, inv_user.id) == "invitable"
        assert _status_of(client, auth_headers, pid, tag, mem_user.id) == "invitable"
        _accept(client, mem_user.headers,
                _invite(client, auth_headers, pid, mem_user.id))
        assert _status_of(client, auth_headers, pid, tag, mem_user.id) == "joined"
        assert client.delete(f"/api/v2/projects/{pid}/members/{mem_user.id}",
                             headers=auth_headers).status_code == 200
        assert _status_of(client, auth_headers, pid, tag, mem_user.id) == "invitable"
        assert client.get(f"/api/v2/projects/{pid}",
                          headers=mem_user.headers).status_code == 404
    finally:
        for u in (inv_user, mem_user):
            _app_mod.authm.delete_user(u.id)


# ====== project_id 参数边界与错误序 ======

def test_w4_search_project_id_shape_and_absent_context(auth_headers):
    """pid='abc' → 400；pid='0'/不存在 → 404；pid=''/缺省 → 200 且 member_status
    恒 ''；q 空先于 pid 判定 → 400（校验序 q → limit → project_id）。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    target = _mk_user("w4pj_", display_name=f"pj{tag}")
    try:
        pid = _mk_project(client, auth_headers)
        base = "/api/v2/users/search"
        assert client.get(base, params={"q": tag, "project_id": "abc"},
                          headers=auth_headers).status_code == 400
        assert client.get(base, params={"q": tag, "project_id": "0"},
                          headers=auth_headers).status_code == 404
        assert client.get(base, params={"q": tag, "project_id": 99999999},
                          headers=auth_headers).status_code == 404
        # pid=''（显式空串）= 无上下文 → member_status 恒 ''
        users = _search(client, auth_headers, tag, project_id="")
        assert all(u["member_status"] == "" for u in users), users
        assert any(u["user_id"] == target.id for u in users), users
        # 错误序：q 空先于 pid 非法判定（400 而非 404/400 的 pid 分支）
        r = client.get(base, params={"q": " ", "project_id": "abc"},
                       headers=auth_headers)
        assert r.status_code == 400, r.text
        # 合法 pid（owner 成员）→ 200 且带三态
        assert _status_of(client, auth_headers, pid, tag, target.id) == "invitable"
    finally:
        _app_mod.authm.delete_user(target.id)


# ====== department 过滤：NULL 存量回落 org / 去空白 / 空=不筛 ======

def test_w4_department_null_fallback_trim_and_blank(auth_headers, users_db):
    """department=NULL 的存量行：出参 department 回落 org（COALESCE），过滤词
    可命中；'  部门  ' 去空白后精确命中；纯空白=不筛；不存在的部门不出。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    org = f"地灾所{tag}"
    u = _mk_user("w4dp_", display_name=f"dept{tag}", org=org)
    try:
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("UPDATE users SET department=NULL WHERE id=?", (u.id,))
            conn.commit()
        finally:
            conn.close()
        users = _search(client, auth_headers, tag)
        row = next(x for x in users if x["user_id"] == u.id)
        assert row["department"] == org and row["org"] == org, row
        # 过滤词带空白 → strip 后精确命中
        users = _search(client, auth_headers, tag, department=f"  {org}  ")
        assert u.id in {x["user_id"] for x in users}, users
        # 纯空白 = 不筛（仍返回该用户）
        users = _search(client, auth_headers, tag, department="   ")
        assert u.id in {x["user_id"] for x in users}, users
        # 不存在的部门 → 不出
        users = _search(client, auth_headers, tag, department="不存在" + tag)
        assert u.id not in {x["user_id"] for x in users}, users
        # 部门下拉同样按 COALESCE 收录（NULL department + org 的存量行不丢）
        # W4 评审 #2 收紧：/users/departments 必须带 project_id（非成员/软删 404）
        pid = _mk_project(client, auth_headers)
        body = client.get("/api/v2/users/departments", params={"project_id": pid},
                          headers=auth_headers).json()
        assert org in body["departments"], org
        assert client.get("/api/v2/users/departments",
                          headers=auth_headers).status_code == 400   # 缺 pid → 400
    finally:
        _app_mod.authm.delete_user(u.id)


# ====== ⑨ 成员列表 include_pending 取值与生命周期 ======

def test_w4_members_include_pending_flag_lifecycle(auth_headers, users_db):
    """缺省/=0 → 出参无 pending 键（既有调用方零感知）；=1/=2（真值）→ 追加
    pending（条目字段恰六项）；=abc → 422；接受后 pending 消失且进成员行；
    普通成员（非 owner）可读（read 口径）。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    member = _mk_user("w4ml_", display_name=f"成员{tag}", org=f"甲队{tag}")
    pending_u = _mk_user("w4pl_", display_name=f"待接受{tag}", org=f"乙队{tag}")
    try:
        pid = _mk_project(client, auth_headers)
        _accept(client, member.headers, _invite(client, auth_headers, pid, member.id))
        iid = _invite(client, auth_headers, pid, pending_u.id)
        url = f"/api/v2/projects/{pid}/members"
        # 普通成员可读；缺省/=0 无 pending 键
        for q in ("", "?include_pending=0"):
            body = client.get(url + q, headers=member.headers).json()
            assert set(body) == {"total", "members"}, body
        # =1 / =2（真值）：pending 条目字段恰六项
        body = client.get(url + "?include_pending=1", headers=member.headers).json()
        pend = {p["user_id"]: p for p in body["pending"]}
        assert set(pend) == {pending_u.id}, body
        assert set(pend[pending_u.id]) == _PENDING_FIELDS, pend[pending_u.id]
        assert pend[pending_u.id]["invitation_id"] == iid, pend
        assert pend[pending_u.id]["department"] == f"乙队{tag}", pend
        assert pend[pending_u.id]["display_name"] and pend[pending_u.id]["username"], pend
        body = client.get(url + "?include_pending=2", headers=auth_headers).json()
        assert set(p["user_id"] for p in body["pending"]) == {pending_u.id}, body
        # 非整数值 → 422（query 类型层，非 400）
        assert client.get(url + "?include_pending=abc",
                          headers=auth_headers).status_code == 422
        # 接受后：pending 条目消失、成员行出现
        _accept(client, pending_u.headers, iid)
        body = client.get(url + "?include_pending=1", headers=auth_headers).json()
        assert body["pending"] == [], body
        assert pending_u.id in {m["user_id"] for m in body["members"]}, body
    finally:
        for u in (member, pending_u):
            _app_mod.authm.delete_user(u.id)


# ====== 移除成员边界（owner/self/非成员/admin 超集） ======

def test_w4_removal_boundaries_and_admin_superset(auth_headers, users_db):
    """移除非成员 → 404；移出 owner → 409（须先转让）；admin 移出自己 → 409；
    admin（非成员）移出 active 成员 → 200（admin 超集，决策 #50）且该成员从
    成员列表消失、其 GET 项目 → 404。"""
    client = TestClient(_app_mod.app)
    member = _mk_user("w4rm_")
    stranger = _mk_user("w4rs_")
    admin = _mk_user("w4ram_", role="admin")
    try:
        pid = _mk_project(client, auth_headers)
        _accept(client, member.headers, _invite(client, auth_headers, pid, member.id))
        url = f"/api/v2/projects/{pid}/members"
        # 移除非成员（从未入会）→ 404
        assert client.delete(f"{url}/{stranger.id}",
                             headers=auth_headers).status_code == 404
        # owner 不可被移出（owner 自己调用 → 409；admin 调用 → 409）
        owner_id = int(_sql(users_db, "SELECT owner_id FROM projects WHERE id=?",
                            (pid,))[0]["owner_id"])
        assert client.delete(f"{url}/{owner_id}",
                             headers=auth_headers).status_code == 409
        assert client.delete(f"{url}/{owner_id}", headers=admin.headers).status_code == 409
        # 不可移出自己（admin 非 owner）
        assert client.delete(f"{url}/{admin.id}", headers=admin.headers).status_code == 409
        # admin 超集：可移出 active 成员
        assert client.delete(f"{url}/{member.id}", headers=admin.headers).status_code == 200
        body = client.get(url, headers=auth_headers).json()
        assert member.id not in {m["user_id"] for m in body["members"]}, body
        assert client.get(f"/api/v2/projects/{pid}",
                          headers=member.headers).status_code == 404
    finally:
        for u in (member, stranger, admin):
            _app_mod.authm.delete_user(u.id)


# ====== 越权/未认证：新路由 401 ======

def test_w4_routes_require_token(auth_headers):
    """无 Authorization 头 / 坏令牌：/users/search 与 /users/departments → 401。"""
    client = TestClient(_app_mod.app)
    assert client.get("/api/v2/users/search", params={"q": "x"},
                      headers={}).status_code == 401
    assert client.get("/api/v2/users/departments", headers={}).status_code == 401
    bad = {"Authorization": "Bearer not-a-valid-token"}
    assert client.get("/api/v2/users/search", params={"q": "x"},
                      headers=bad).status_code == 401
    assert client.get("/api/v2/users/departments", headers=bad).status_code == 401
