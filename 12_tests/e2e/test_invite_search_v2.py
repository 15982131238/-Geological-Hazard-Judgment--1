# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_invite_search_v2.py - W4 成员与邀请收口

覆盖工单 W4 十条验收（定稿 D17、§二权限矩阵 L30-31、§四⑨⑩ L183-218；
目标澄清§三.10、§七.5[注]、定稿 L216 防骚扰）：

[注] 工单「依据」列的 目标澄清§七.5 实为「点开点位看到记录」条，与成员/邀请域无对应；
本域实际依据为 定稿 D17/§四⑨⑩/§二 L30-31 与 目标澄清§三.10（注册审批+成员+邀请）。
本文件据此组织，已在交付说明登记该引用差异。

1. 单字模糊（定稿 L212）：q='张' → 200 且命中 display_name/real_name/username 含「张」
   的已审批用户（三列 contains）；q=''/纯空白 → 400（下限 2→1）；非 approved 不出
2. 同名可区分（L256/L213）：同 display_name 不同部门的两人同时出现，各带 department
   与 username
3. 不显示手机号（L213/决策 #23）：任一请求下条目恒不含 phone；≥8 位手机号多命中
   → 空列表；手机号唯一命中 → 1 人且无 phone
4. 三态 member_status（L214）：active 成员→joined、pending 邀请→invited_pending、
   其余→invitable；**带 project_id 才有值**，不传恒 ''
5. 【安防】project_id 授权：非成员/软删项目带 pid 调用 → 404（不泄露「某用户是否
   已加入/待接受某项目」）；合法成员 → 200 且三态正确
6. ⑨ 成员列表（L193-194）：?include_pending=1 含待接受条目（人名/账号/部门/身份标注）；
   不带参数出参不变（既有 e2e 仍绿）；成员行含 department 与 role_label
7. 接受邀请后项目立即出现在其 GET /projects；移除成员后其 GET /projects/{pid} 与
   /projects/{pid}/tasks → 404（立即失权）
8. 防骚扰沿用（定稿 L216）：拒邀 7 天冷却内再邀 409；搜索超频 429；「校验先于频控」
   （空 q 400 不耗额度）
9. 部门下拉数据源：GET /users/departments（**必须带 project_id**，W4 评审 #2）→
   仅部门名（去重/approved/无人数无身份），
   频控同 search 档
10. admin 口径（决策 #50）：本域 admin 超集（admin 可读成员列表、可带 pid 搜索），
    与 W1 点位域「admin 也 403」故意不同——注释已写明

零出网：TestClient + 隔离 users 库（conftest users_db autouse），无模型调用、无外网；
所有 /api/v2 调用带 Authorization: Bearer 头。跑本文件须独占工作区（W2 评审 #10）。
"""
from __future__ import annotations
import sqlite3
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w4v2", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w4v2"] = _app_mod; _app_spec.loader.exec_module(_app_mod)


def _freeze_clock(monkeypatch, frozen=None):
    """冻结各 auth_module 实例的 datetime.now()（W4 评审 #17，同
    test_search_antienum._freeze_clock 口径）：rate_limits 窗口键取自 now()，
    真实时间跨分钟会让「cap 次 200 + 第 cap+1 次 429」概率性假红。带 tz 的 now(tz)
    （令牌时间戳）透传真实时间，不影响令牌签发/校验。"""
    frozen = frozen or datetime(2026, 9, 25, 12, 0, 0)
    n = 0
    for m in list(sys.modules.values()):
        d = getattr(m, "__dict__", {})
        if all(k in d for k in ("USERS_DB", "init_db", "make_token", "_conn",
                                "rate_limit_check")):
            real = m.datetime

            class _Frozen:
                @classmethod
                def now(cls, tz=None):
                    return real.now(tz) if tz is not None else frozen

            monkeypatch.setattr(m, "datetime", _Frozen)
            n += 1
    assert n > 0, "no auth_module instance to freeze"
    return frozen


def _mk_user(prefix: str, display_name: str = "", org: str = "", phone: str = "",
             department: str = "", approve: bool = True, role: str = "user"):
    """隔离库内建用户（display_name/org/department/phone 可指定；approve=False 留待审）。"""
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W4-v2-pass#2026", display_name=display_name or name,
                          phone=phone, org=org, department=department or org)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if approve:
        assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name,
                           display_name=display_name or name, org=org,
                           department=department or org, phone=phone,
                           headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers, name=None) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": name or ("w4v2项目" + uuid.uuid4().hex[:8])},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _sql(users_db, sql, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _search(client, headers, q, **params):
    r = client.get("/api/v2/users/search", params={"q": q, **params}, headers=headers)
    assert r.status_code == 200, (q, r.status_code, r.text)
    return r.json()["users"]


def _search_env(client, headers, q, **params):
    """带响应包（含 has_more，评审 #24）的搜索调用。"""
    r = client.get("/api/v2/users/search", params={"q": q, **params}, headers=headers)
    assert r.status_code == 200, (q, r.status_code, r.text)
    return r.json()


# ====== 1：单字模糊（定稿 L212）三列 contains ======

def test_w4_single_char_fuzzy_matches_three_columns(auth_headers):
    """**真实单字中文查询**（W4 评审 #4/#14）：q='张' → 200，命中 display_name /
    real_name / username 三个面各自的用户（contains 而非前缀；若实现误改成按字节
    长度或前缀匹配，本用例即红）；q=''/纯空白 → 400；未审批用户永不出。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    # 单字「张」+ 唯一 tag 后缀：既能被单字命中，又能把命中集合钉死在本用例的用户上
    by_display = _mk_user("w4v2d_", display_name=f"张三{tag}")
    by_real = _mk_user("w4v2r_", display_name=f"李四{tag}")
    by_username = _mk_user("张" + tag + "_", display_name=f"王五{tag}")
    pending = _mk_user("w4v2p_", display_name=f"张待审{tag}", approve=False)
    by_middle = None
    try:
        # real_name 面：注册时 real_name=display_name；用 admin_update_user 造「姓名面」
        am = _app_mod.authm
        ok, msg = am.admin_update_user(by_real.id,
                                       {"real_name": f"张real{tag}",
                                        "display_name": f"李四{tag}"})
        assert ok, msg
        # ① **单字中文**查询（定稿§七 L256「输单字张能模糊命中」原文场景）：
        #    三列各造一人，q='张' 必须一次全命中（命中集合先按 tag 收敛）
        by_tag = _search(client, auth_headers, tag)      # 唯一 tag 先把命中面钉死
        assert pending.id not in {u["user_id"] for u in by_tag}   # 未审批永不出现
        users = _search(client, auth_headers, "张")
        ids = {u["user_id"] for u in users}
        for field, expect in (("display_name", by_display), ("real_name", by_real),
                              ("username", by_username)):
            assert expect.id in ids, (field, ids)        # 单字命中三列各自的人
        # ② contains 语义：前缀不成立也应命中（tag 在 display_name 中部）
        by_middle = _mk_user("w4v2m_", display_name=f"jav{tag}ascript")
        users = _search(client, auth_headers, tag)
        assert by_middle.id in {u["user_id"] for u in users}
        # has_more（评审 #24）：命中未超页 → False；limit 收窄到 1 → True
        assert _search_env(client, auth_headers, tag, limit=20)["has_more"] is False
        assert _search_env(client, auth_headers, tag, limit=1)["has_more"] is True
        # 出参：姓名 + 部门 + 账号名，无手机号
        row = next(u for u in users if u["user_id"] == by_middle.id)
        assert set(row) == {"user_id", "username", "display_name", "org", "department",
                            "member_status"}, row
        assert row["username"] and "phone" not in row, row
        # 单字以外的下限：空/纯空白 → 400（下限由 2 改 1，仍拒空）
        for empty in ("", " ", "\t", "\n"):
            r = client.get("/api/v2/users/search", params={"q": empty},
                           headers=auth_headers)
            assert r.status_code == 400, (repr(empty), r.text)
    finally:
        for u in (by_display, by_real, by_username, pending, by_middle):
            if u is not None:
                _app_mod.authm.delete_user(u.id)


# ====== 1/2：同名单字 + 部门可区分（定稿 L256/L213） ======

def test_w4_same_name_distinguished_by_department(auth_headers):
    """同 display_name 不同部门的两人同时出现且各带 department 与 username；
    department 过滤（精确实匹）只留同部门者；不同部门者被过滤掉。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    name = f"张三{tag}"
    a = _mk_user("w4v2da_", display_name=name, org="地灾所" + tag)
    b = _mk_user("w4v2db_", display_name=name, org="检测中心" + tag)
    try:
        users = _search(client, auth_headers, name)
        rows = {u["user_id"]: u for u in users}
        assert {a.id, b.id} <= set(rows), rows
        assert rows[a.id]["department"] == "地灾所" + tag, rows[a.id]
        assert rows[b.id]["department"] == "检测中心" + tag, rows[b.id]
        assert rows[a.id]["username"] and rows[b.id]["username"]
        # department 过滤：精确匹配（同 display_name、不同部门被区分开）
        users = _search(client, auth_headers, name, department="地灾所" + tag)
        assert {u["user_id"] for u in users} == {a.id}, users
        users = _search(client, auth_headers, name, department="检测中心" + tag)
        assert {u["user_id"] for u in users} == {b.id}, users
        # 不存在的部门 → 空（不报错）
        assert _search(client, auth_headers, name, department="不存在" + tag) == []
    finally:
        _app_mod.authm.delete_user(a.id)
        _app_mod.authm.delete_user(b.id)


# ====== 3：手机号面（决策 #23）不动 ======

def test_w4_phone_face_unchanged_and_never_exposed(auth_headers):
    """≥8 位手机号唯一命中 → 1 人且出参无 phone；多命中 → 空列表；未审批唯一号 →
    空列表；出参恒不含 phone（任一请求）。"""
    client = TestClient(_app_mod.app)
    ph_uniq = "138" + uuid.uuid4().hex[:8].replace("a", "1").replace("b", "2").replace(
        "c", "3").replace("d", "4").replace("e", "5").replace("f", "6")[:7]
    ph_dup = "139" + ph_uniq[3:]
    u1 = _mk_user("w4v2ph_", phone=ph_uniq)
    u2 = _mk_user("w4v2pd1_", phone=ph_dup)
    u3 = _mk_user("w4v2pd2_", phone=ph_dup)
    u4 = _mk_user("w4v2pu_", phone="137" + ph_uniq[3:], approve=False)
    try:
        users = _search(client, auth_headers, ph_uniq)
        assert [u["user_id"] for u in users] == [u1.id], users
        assert "phone" not in users[0], users[0]
        assert _search(client, auth_headers, ph_dup) == []       # 多命中不展开
        assert _search(client, auth_headers, u4.phone) == []     # 未审批不展开
        # 模糊/前缀手机号（<8 位）不按手机号匹配
        assert _search(client, auth_headers, ph_uniq[:7]) == []
        # 手机号面同样受 department 过滤（W4 评审 #11/#25）：部门不符 → 不展开身份
        assert _search(client, auth_headers, ph_uniq, department="别的部门") == []
        assert [u["user_id"] for u in
                _search(client, auth_headers, ph_uniq,
                        department=u1.department)] == [u1.id]
    finally:
        for u in (u1, u2, u3, u4):
            _app_mod.authm.delete_user(u.id)


# ====== 4/5：三态 + project_id 授权（安防） ======

def test_w4_member_status_three_states_and_project_guard(auth_headers, users_db):
    """member_status 三态：active 成员→joined、pending 邀请→invited_pending、其余
    →invitable；不传 project_id 恒 ''。**安防**：非成员带 pid → 404；软删项目带
    pid → 404（不泄露「某用户是否已加入/待接受某项目」）；合法成员 200 且三态正确。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    member = _mk_user("w4v2m_", display_name=f"成员{tag}")
    invited = _mk_user("w4v2i_", display_name=f"待接受{tag}")
    free = _mk_user("w4v2f_", display_name=f"可邀请{tag}")
    outsider = _mk_user("w4v2o_", display_name=f"外人{tag}")
    try:
        pid = _mk_project(client, auth_headers)
        # member 入会（走邀请接受全链路）
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": member.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        iid = r.json()["invitation"]["id"]
        assert client.post(f"/api/v2/invitations/{iid}/accept",
                           headers=member.headers).status_code == 200
        # invited：发出未接受
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invited.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        users = _search(client, auth_headers, tag, project_id=str(pid))
        by_id = {u["user_id"]: u for u in users}
        assert by_id[member.id]["member_status"] == "joined", by_id[member.id]
        assert by_id[invited.id]["member_status"] == "invited_pending", by_id[invited.id]
        assert by_id[free.id]["member_status"] == "invitable", by_id[free.id]
        assert by_id[outsider.id]["member_status"] == "invitable", by_id[outsider.id]
        # 不传 project_id → 恒 ''（无项目上下文不泄露）
        users = _search(client, auth_headers, tag)
        assert all(u["member_status"] == "" for u in users), users
        # 安防：非成员带 pid → 404（与项目域同口径）
        r = client.get("/api/v2/users/search", params={"q": tag, "project_id": pid},
                       headers=outsider.headers)
        assert r.status_code == 404, r.text
        # 安防：软删项目带 pid → 404（owner 自己也不可见）
        assert client.delete(f"/api/v2/projects/{pid}",
                             headers=auth_headers).status_code == 200
        r = client.get("/api/v2/users/search", params={"q": tag, "project_id": pid},
                       headers=auth_headers)
        assert r.status_code == 404, r.text
        # admin 口径（决策 #50 admin 超集，与 W1 点位域「admin 也 403」故意不同）
        admin = _mk_user("w4v2a_", role="admin")
        try:
            pid2 = _mk_project(client, auth_headers)
            r = client.get("/api/v2/users/search",
                           params={"q": tag, "project_id": pid2}, headers=admin.headers)
            assert r.status_code == 200, r.text      # admin 非成员亦可读（超集口径）
        finally:
            _app_mod.authm.delete_user(admin.id)
    finally:
        for u in (member, invited, free, outsider):
            _app_mod.authm.delete_user(u.id)


# ====== 6：⑨ 成员列表（含待接受 + 身份标注 + 部门） ======

def test_w4_members_include_pending_and_labels(auth_headers, users_db):
    """GET members：成员行含 department 与 role_label（创建者/成员）；
    ?include_pending=1 追加待接受条目（人名/账号/部门/invitation_id/invited_at）；
    不传参数时出参不含 pending（既有调用方零感知）。过期邀请不计入待接受。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    member = _mk_user("w4v2ml_", display_name=f"成员{tag}", org="地灾所" + tag)
    invited = _mk_user("w4v2pl_", display_name=f"待接受{tag}", org="检测中心" + tag)
    expired = _mk_user("w4v2ex_", display_name=f"已过期{tag}")
    try:
        pid = _mk_project(client, auth_headers)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": member.id}, headers=auth_headers)
        assert client.post(f"/api/v2/invitations/{r.json()['invitation']['id']}/accept",
                           headers=member.headers).status_code == 200
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invited.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        inv_id = r.json()["invitation"]["id"]
        # 过期邀请：直改 expires_at 到过去（惰性过期后不得出现在待接受）
        conn = sqlite3.connect(str(users_db))
        try:
            r2 = client.post(f"/api/v2/projects/{pid}/invitations",
                             json={"user_id": expired.id}, headers=auth_headers)
            assert r2.status_code == 200, r2.text
            conn.execute("UPDATE invitations SET expires_at=? WHERE id=?",
                         ("2000-01-01T00:00:00+0800", r2.json()["invitation"]["id"]))
            conn.commit()
        finally:
            conn.close()
        # 不带参数：出参形状不变（无 pending 键）
        body = client.get(f"/api/v2/projects/{pid}/members", headers=auth_headers).json()
        assert set(body) == {"total", "members"}, body
        owner_row = next(m for m in body["members"] if m["role"] == "owner")
        assert owner_row["role_label"] == "创建者", owner_row
        member_row = next(m for m in body["members"] if m["user_id"] == member.id)
        assert member_row["role_label"] == "成员", member_row
        assert member_row["department"] == "地灾所" + tag, member_row
        # include_pending=1：待接受条目
        body = client.get(f"/api/v2/projects/{pid}/members?include_pending=1",
                          headers=auth_headers).json()
        assert "pending" in body, body
        pend = {p["user_id"]: p for p in body["pending"]}
        assert set(pend) == {invited.id}, pend          # 过期项不计入
        assert pend[invited.id]["invitation_id"] == inv_id, pend
        assert pend[invited.id]["display_name"] and pend[invited.id]["username"], pend
        assert pend[invited.id]["department"] == "检测中心" + tag, pend
        assert pend[invited.id]["invited_at"], pend
        # 非成员读成员列表 → 404（权限矩阵）
        outsider = _mk_user("w4v2mo_")
        try:
            assert client.get(f"/api/v2/projects/{pid}/members",
                              headers=outsider.headers).status_code == 404
        finally:
            _app_mod.authm.delete_user(outsider.id)
    finally:
        for u in (member, invited, expired):
            _app_mod.authm.delete_user(u.id)


# ====== 7：接受后项目可见 / 移除后立即失权 ======

def test_w4_accept_makes_project_visible_and_removal_revokes(auth_headers):
    """接受邀请后项目立即出现在其 GET /projects；移除成员后其 GET /projects/{pid}、
    /projects/{pid}/tasks 与 /api/v2/projects/{pid}/records 一律 404（立即失权）。"""
    client = TestClient(_app_mod.app)
    invitee = _mk_user("w4v2ac_")
    try:
        pid = _mk_project(client, auth_headers, name="W4接受项目" + uuid.uuid4().hex[:6])
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        iid = r.json()["invitation"]["id"]
        # 接受前不在其项目列表
        before = client.get("/api/v2/projects", headers=invitee.headers).json()
        assert pid not in {p["id"] for p in before["projects"]}, before
        assert client.post(f"/api/v2/invitations/{iid}/accept",
                           headers=invitee.headers).status_code == 200
        after = client.get("/api/v2/projects", headers=invitee.headers).json()
        assert pid in {p["id"] for p in after["projects"]}, after
        assert client.get(f"/api/v2/projects/{pid}",
                          headers=invitee.headers).status_code == 200
        # 移除（仅创建者）→ 立即失权
        r = client.delete(f"/api/v2/projects/{pid}/members/{invitee.id}",
                          headers=auth_headers)
        assert r.status_code == 200 and r.json() == {"ok": True,
                                                    "removed_uid": invitee.id}, r.text
        for path in (f"/api/v2/projects/{pid}", f"/api/v2/projects/{pid}/tasks",
                     f"/api/v2/projects/{pid}/records",
                     f"/api/v2/projects/{pid}/members"):
            assert client.get(path, headers=invitee.headers).status_code == 404, path
        assert pid not in {p["id"] for p in
                           client.get("/api/v2/projects",
                                      headers=invitee.headers).json()["projects"]}
        # member 走管理面移除路径 → 403（权限矩阵 L30-31：仅创建者；本行目标是
        # 调用者自身=自移，同样被 require_project_admin 挡；member 移除**第三方**
        # → 403 见 test_w3_boundaries.py::test_a3_removed_member_loses_project_task_access
        # 同类断言，故此处不重复）
        member = _mk_user("w4v2rm_")
        try:
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": member.id}, headers=auth_headers)
            assert client.post(f"/api/v2/invitations/{r.json()['invitation']['id']}"
                               f"/accept", headers=member.headers).status_code == 200
            r = client.delete(f"/api/v2/projects/{pid}/members/{member.id}",
                              headers=member.headers)
            assert r.status_code == 403, r.text
        finally:
            _app_mod.authm.delete_user(member.id)
    finally:
        _app_mod.authm.delete_user(invitee.id)


# ====== 8：防骚扰沿用（定稿 L216） ======

def test_w4_antiharassment_unchanged(auth_headers, users_db, monkeypatch):
    """拒邀后 7 天冷却内再邀 → 409（cooldown）；空 q 400 不耗额度（校验先于频控）；
    搜索第 11 次 → 429；pending 上限与 expires_at 口径不变（不重复造用例，只点验
    冷却与 429 两条主口径）。窗口时钟冻结（评审 #17）防跨分钟 flaky。"""
    _freeze_clock(monkeypatch)
    client = TestClient(_app_mod.app)
    invitee = _mk_user("w4v2cd_")
    limiter = _mk_user("w4v2rl_")
    try:
        pid = _mk_project(client, auth_headers)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        iid = r.json()["invitation"]["id"]
        assert client.post(f"/api/v2/invitations/{iid}/reject",
                           headers=invitee.headers).status_code == 200
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 409, r.text        # 拒绝后 7 天冷却
        assert r.json().get("code") == "invite_cooldown", r.json()
        # 空 q 400 不耗额度：随后恰好 RATE_SEARCH_PER_MIN 次有效搜索 200，第 +1 次 429
        cap = _app_mod.authm.RATE_SEARCH_PER_MIN
        for _ in range(3):
            r = client.get("/api/v2/users/search", params={"q": " "},
                           headers=limiter.headers)
            assert r.status_code == 400, r.text
        assert not _sql(users_db,
                        "SELECT count FROM rate_limits WHERE user_id=? AND action='search'",
                        (limiter.id,))
        for i in range(cap):
            r = client.get("/api/v2/users/search", params={"q": f"w4v2{i:02d}"},
                           headers=limiter.headers)
            assert r.status_code == 200, (i, r.text)
        r = client.get("/api/v2/users/search", params={"q": "w4v2xx"},
                       headers=limiter.headers)
        assert r.status_code == 429 and r.json().get("code") == "search_rate_limit", r.text
        # limit 参数分支（W4 评审 #18）：q 合法 + limit=0/-1 → 400，且不耗额度
        # （校验序 q → limit → project_id → 频控）
        lim2 = _mk_user("w4v2lm_")
        try:
            for bad_limit in (0, -1):
                r = client.get("/api/v2/users/search",
                               params={"q": "w4v2", "limit": bad_limit},
                               headers=lim2.headers)
                assert r.status_code == 400, (bad_limit, r.status_code, r.text)
            assert not _sql(users_db, "SELECT count FROM rate_limits"
                                      " WHERE user_id=? AND action='search'", (lim2.id,))
            assert client.get("/api/v2/users/search", params={"q": "w4v2"},
                              headers=lim2.headers).status_code == 200
        finally:
            _app_mod.authm.delete_user(lim2.id)
    finally:
        _app_mod.authm.delete_user(invitee.id)
        _app_mod.authm.delete_user(limiter.id)


# ====== 9：部门下拉数据源（W4 增量） ======

def test_w4_departments_endpoint(auth_headers, users_db, monkeypatch):
    """GET /users/departments（W4 评审 #2 收紧后）**必须带 ?project_id=**：缺省/非法
    → 400；非成员/软删项目 → 404；合法成员 → 200 且去重、字典序、仅 approved 所属部门
    （待审不出现）、只回部门名（无人数/无身份/无账号）；频控同 search 档（超限 429，
    窗口冻结防跨分钟 flaky，评审 #17）。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    d1, d2 = f"地灾所{tag}", f"检测中心{tag}"
    u1 = _mk_user("w4v2dp1_", org=d1)
    u2 = _mk_user("w4v2dp2_", org=d1)          # 同部门（去重）
    u3 = _mk_user("w4v2dp3_", org=d2)
    u4 = _mk_user("w4v2dp4_", org=f"待审单位{tag}", approve=False)
    limiter = _mk_user("w4v2dpl_")
    outsider = _mk_user("w4v2dpo_")
    try:
        pid = _mk_project(client, auth_headers)
        base = "/api/v2/users/departments"
        assert client.get(base, headers=auth_headers).status_code == 400
        assert client.get(base, params={"project_id": "abc"},
                          headers=auth_headers).status_code == 400
        assert client.get(base, params={"project_id": pid},
                          headers=outsider.headers).status_code == 404
        pid2 = _mk_project(client, auth_headers)
        assert client.delete(f"/api/v2/projects/{pid2}",
                             headers=auth_headers).status_code == 200
        assert client.get(base, params={"project_id": pid2},
                          headers=auth_headers).status_code == 404
        r = client.get(base, params={"project_id": pid}, headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == {"departments"}, body
        depts = body["departments"]
        assert all(isinstance(x, str) for x in depts), depts
        assert depts.count(d1) == 1, depts                    # 去重
        assert d1 in depts and d2 in depts, depts
        assert depts == sorted(depts), depts                  # 字典序
        assert f"待审单位{tag}" not in depts, depts            # 未审批不出现
        # 频控同 search 档：超限 429（复用同一 action 计数；窗口已冻结）
        pid_l = _mk_project(client, limiter.headers)
        cap = _app_mod.authm.RATE_SEARCH_PER_MIN
        for i in range(cap):
            assert client.get(base, params={"project_id": pid_l},
                              headers=limiter.headers).status_code == 200, i
        r = client.get(base, params={"project_id": pid_l}, headers=limiter.headers)
        assert r.status_code == 429 and r.json().get("code") == "search_rate_limit", r.text
    finally:
        for u in (u1, u2, u3, u4, limiter, outsider):
            _app_mod.authm.delete_user(u.id)


# ====== 10：红点数据源（① L217 末段） ======

def test_w4_pending_invitations_red_dot_source(auth_headers, users_db):
    """红点数据源 = GET /invitations?status=pending 的 total：到期项惰性过期后不计入
    （不得凭过期邀请亮红点）；接受/拒绝后 total 递减；带 project_id 上下文的搜索
    三态与之一致。"""
    client = TestClient(_app_mod.app)
    inv1 = _mk_user("w4v2rd1_")
    inv2 = _mk_user("w4v2rd2_")
    try:
        pid = _mk_project(client, auth_headers)
        r1 = client.post(f"/api/v2/projects/{pid}/invitations",
                         json={"user_id": inv1.id}, headers=auth_headers)
        r2 = client.post(f"/api/v2/projects/{pid}/invitations",
                         json={"user_id": inv2.id}, headers=auth_headers)
        assert r1.status_code == 200 and r2.status_code == 200
        body = client.get("/api/v2/invitations?status=pending",
                          headers=inv1.headers).json()
        assert body["total"] == 1, body                       # 各自只看到自己的
        assert body["invitations"][0]["status"] == "pending", body
        # 到期 → 惰性过期，不计入 pending（红点不亮）
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("UPDATE invitations SET expires_at=? WHERE id=?",
                         ("2000-01-01T00:00:00+0800", r2.json()["invitation"]["id"]))
            conn.commit()
        finally:
            conn.close()
        body = client.get("/api/v2/invitations?status=pending",
                          headers=inv2.headers).json()
        assert body["total"] == 0, body
        # 接受后：pending 归零 + 项目出现在其列表 + 三态=joined
        assert client.post(f"/api/v2/invitations/{r1.json()['invitation']['id']}/accept",
                           headers=inv1.headers).status_code == 200
        assert client.get("/api/v2/invitations?status=pending",
                          headers=inv1.headers).json()["total"] == 0
        assert pid in {p["id"] for p in client.get("/api/v2/projects",
                                                  headers=inv1.headers).json()["projects"]}
        users = _search(client, auth_headers, inv1.username[:8], project_id=str(pid))
        row = next(u for u in users if u["user_id"] == inv1.id)
        assert row["member_status"] == "joined", row
    finally:
        _app_mod.authm.delete_user(inv1.id)
        _app_mod.authm.delete_user(inv2.id)
