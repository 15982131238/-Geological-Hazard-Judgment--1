# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_g2_dept_linked_search.py - G2 ⑩邀请页部门联动（后端契约面）

owner 2026-11-15 裁决（防枚举契约最小让步）：
- q 与 department **同时**为空/纯空白 → 400（全目录枚举闸门保留，既有 5 处断言不动）
- q 为空但 department 非空 → **200**，返回该部门全部已审批用户
  （出参口径不变：六字段、恒无 phone、三态与既有一致）
- 校验序、频控（10 次/分）、project_id 鉴权、邀请权限门槛零变化

本文件只覆盖**新增分支**（q 空 + department 非空），既有「双空 → 400」的回归锚
仍由 test_invite_search_v2.py:174-177 / test_w4_search_rate_boundaries.py:136-139,281-289
/ test_w4_members_invites_boundaries.py:211-214 原样守住——本文件不改它们，只额外复述
一条双空 400 的锚点，防未来把闸门整体拆掉。

零出网：TestClient + 隔离 users 库（conftest users_db autouse）；所有 /api/v2 调用
带 Authorization: Bearer 头。
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_g2", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_g2"] = _app_mod
_app_spec.loader.exec_module(_app_mod)

_BRIEF_FIELDS = {"user_id", "username", "display_name", "org", "department",
                 "member_status"}
_SEARCH = "/api/v2/users/search"


def _mk_user(prefix: str, display_name: str = "", org: str = "", approve: bool = True,
             role: str = "user") -> SimpleNamespace:
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "G2-dept-pass#2026", display_name=display_name or name,
                          org=org, department=org)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if approve:
        assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, display_name=display_name or name,
                           org=org, headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": "g2部门联动" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _assert_brief(users) -> None:
    for u in users:
        assert set(u) == _BRIEF_FIELDS, u
        assert "phone" not in u, u


def _freeze_clock(monkeypatch, frozen=None):
    """冻结各 auth_module 实例的 datetime.now()（照抄先例
    test_w4_search_rate_boundaries.py:84-105，评审 W4#15 口径）：频控窗口键取自
    now()（auth_module.py:1144 search=分钟窗 '%Y-%m-%dT%H:%M'），真实时间跨分钟会
    重置窗口致「cap 次 200 + 第 cap+1 次 429」断言 flaky（检察 2026-11-15 打回实证）。
    app.py 同名重载会产生多个 auth_module 实例（conftest._iter_auth_modules 同口径），
    逐一冻结；带 tz 的 now(tz)（令牌时间戳）透传真实时间，不影响令牌签发/校验。
    返回冻结时刻供断言用。"""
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


# ====== 1：q 空 + department 非空 → 200 且只出该部门的人 ======

def test_g2_empty_q_with_department_lists_that_department(auth_headers):
    """q='' + department=X → 200；命中集合 ⊆ 该部门；同部门其它人也在；
    异部门同名前缀的人不出现；出参六字段且无 phone。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    dept_a = f"地灾所{tag}"
    dept_b = f"检测中心{tag}"
    a1 = _mk_user("g2a1_", display_name=f"张三{tag}", org=dept_a)
    a2 = _mk_user("g2a2_", display_name=f"李四{tag}", org=dept_a)
    b1 = _mk_user("g2b1_", display_name=f"王五{tag}", org=dept_b)
    try:
        r = client.get(_SEARCH, params={"q": "", "department": dept_a},
                       headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        users = body["users"]
        _assert_brief(users)
        ids = {u["user_id"] for u in users}
        assert a1.id in ids and a2.id in ids, users
        assert b1.id not in ids, "异部门用户不得出现"
        assert all(u["department"] == dept_a for u in users), users
        # 纯空白 q 视同空（与既有 strip 口径一致）
        r2 = client.get(_SEARCH, params={"q": "   ", "department": dept_a},
                        headers=auth_headers)
        assert r2.status_code == 200, r2.text
        assert {u["user_id"] for u in r2.json()["users"]} == ids, r2.json()
        # department 值带空白 → strip 后精确命中（与既有 department 口径一致）
        r3 = client.get(_SEARCH, params={"q": "", "department": f"  {dept_a}  "},
                        headers=auth_headers)
        assert r3.status_code == 200, r3.text
        assert {u["user_id"] for u in r3.json()["users"]} == ids, r3.json()
        # 不存在的部门 → 200 空列表（不是 404/400）
        r4 = client.get(_SEARCH, params={"q": "", "department": f"不存在{tag}"},
                        headers=auth_headers)
        assert r4.status_code == 200, r4.text
        assert r4.json()["users"] == [], r4.json()
    finally:
        for u in (a1, a2, b1):
            _app_mod.authm.delete_user(u.id)


# ====== 2：待审用户不进部门浏览结果（approved 口径零变化） ======

def test_g2_department_browse_only_approved(auth_headers):
    """部门浏览同样只返回 status='approved'：待审用户即便同部门也不出现。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    dept = f"地灾所{tag}"
    live = _mk_user("g2ok_", display_name=f"已审批{tag}", org=dept)
    pending = _mk_user("g2pd_", display_name=f"待审核{tag}", org=dept, approve=False)
    try:
        r = client.get(_SEARCH, params={"q": "", "department": dept},
                       headers=auth_headers)
        assert r.status_code == 200, r.text
        ids = {u["user_id"] for u in r.json()["users"]}
        assert live.id in ids, ids
        assert pending.id not in ids, ids
    finally:
        _app_mod.authm.delete_user(live.id)
        _app_mod.authm.delete_user(pending.id)


# ====== 3：带上 project_id 时三态口径不变 ======

def test_g2_department_browse_keeps_member_status_three_states(auth_headers):
    """q 空 + department + project_id → 三态照旧：成员=joined、pending=invited_pending、
    非成员=invitable（部门浏览不得绕过三态语义，否则⑩会把已加入者渲染成可邀请）。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    dept = f"地灾所{tag}"
    member = _mk_user("g2mm_", display_name=f"成员{tag}", org=dept)
    invited = _mk_user("g2ii_", display_name=f"待接受{tag}", org=dept)
    free = _mk_user("g2ff_", display_name=f"可邀请{tag}", org=dept)
    try:
        pid = _mk_project(client, auth_headers)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": member.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert client.post(f"/api/v2/invitations/{r.json()['invitation']['id']}/accept",
                           headers=member.headers).status_code == 200
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invited.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        r = client.get(_SEARCH, params={"q": "", "department": dept,
                                        "project_id": str(pid)},
                       headers=auth_headers)
        assert r.status_code == 200, r.text
        states = {u["user_id"]: u["member_status"] for u in r.json()["users"]}
        assert states.get(member.id) == "joined", states
        assert states.get(invited.id) == "invited_pending", states
        assert states.get(free.id) == "invitable", states
    finally:
        for u in (member, invited, free):
            _app_mod.authm.delete_user(u.id)


# ====== 4：权限门槛与 project_id 鉴权零变化 ======

def test_g2_department_browse_keeps_access_gates(auth_headers):
    """部门浏览不是越权旁路：非成员带 pid → 404；非法 pid → 400；无令牌 → 401；
    admin 超集口径不变（决策 #50）。"""
    client = TestClient(_app_mod.app)
    tag = uuid.uuid4().hex[:6]
    dept = f"地灾所{tag}"
    owner = _mk_user("g2ow_", display_name=f"创建者{tag}", org=dept)
    outsider = _mk_user("g2os_", display_name=f"外人{tag}", org=dept)
    admin = _mk_user("g2ad_", display_name=f"管理员{tag}", org=dept, role="admin")
    try:
        pid = _mk_project(client, owner.headers)
        # 非成员带 pid → 404（防枚举：不泄露「该部门某人是否在本项目」）
        r = client.get(_SEARCH, params={"q": "", "department": dept,
                                        "project_id": str(pid)},
                       headers=outsider.headers)
        assert r.status_code == 404, r.text
        # 非法 pid → 400（校验序：双空检查后才是 pid 解析）
        r = client.get(_SEARCH, params={"q": "", "department": dept,
                                        "project_id": "abc"},
                       headers=owner.headers)
        assert r.status_code == 400, r.text
        # 无效令牌 → 401（带 Authorization 头：W1 静态闸门禁的是「无鉴权头的
        # 裸 v2 调用」；bogus 令牌保持 401 语义不变——2026-11-15 终审条件②）
        r = client.get(_SEARCH, params={"q": "", "department": dept},
                       headers={"Authorization": "Bearer bogus-invalid-token-401-case"})
        assert r.status_code == 401, r.text
        # admin 超集：非成员亦可带 pid 读（决策 #50，与既有 search 口径一致）
        r = client.get(_SEARCH, params={"q": "", "department": dept,
                                        "project_id": str(pid)},
                       headers=admin.headers)
        assert r.status_code == 200, r.text
    finally:
        for u in (owner, outsider, admin):
            _app_mod.authm.delete_user(u.id)


# ====== 5：双空闸门回归锚（既有 5 处断言的复述，不替换它们） ======

def test_g2_both_empty_still_400_and_does_not_consume_quota(auth_headers, monkeypatch):
    """q 空 + department 空/纯空白 → 仍 400（全目录枚举闸门）；且不耗搜索额度
    （校验先于频控，既有设计不变）。
    冻结时钟（评审 W4#15 口径，同 test_w4_search_rate_boundaries.py:277 先例）：
    频控窗口键是分钟窗（auth_module.py:1144），不冻结则 cap+1 次请求一旦跨分钟，
    窗口重置返回 200 而非 429——全量 e2e 三跑一红的真实 flaky（检察打回实证）。"""
    _freeze_clock(monkeypatch)
    client = TestClient(_app_mod.app)
    for params in ({"q": ""}, {"q": "   "}, {"q": "", "department": ""},
                   {"q": "", "department": "   "}, {}):
        r = client.get(_SEARCH, params=params, headers=auth_headers)
        assert r.status_code == 400, (params, r.text)
    # 双空 400 不耗额度：随后 cap 次合法部门浏览全部 200，第 cap+1 次才 429
    cap = _app_mod.authm.RATE_SEARCH_PER_MIN
    tag = uuid.uuid4().hex[:6]
    dept = f"地灾所{tag}"
    u = _mk_user("g2qt_", display_name=f"配额{tag}", org=dept)
    try:
        for i in range(cap):
            r = client.get(_SEARCH, params={"q": "", "department": dept},
                           headers=auth_headers)
            assert r.status_code == 200, (i, r.text)
        r = client.get(_SEARCH, params={"q": "", "department": dept},
                       headers=auth_headers)
        assert r.status_code == 429, r.text
        assert r.json().get("code") == "search_rate_limit", r.text
    finally:
        _app_mod.authm.delete_user(u.id)
