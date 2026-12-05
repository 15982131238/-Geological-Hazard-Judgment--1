# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_search_antienum.py - W4 用户搜索防枚举 + 搜索频控（验收 A4/A5）

覆盖工单 W4 ④⑤：
- A4 搜索防枚举（决策 #23）：手机号仅精确匹配（≥8 位）且结果唯一才返回身份；
  模糊/前缀手机号不按手机号匹配且返回体不回手机号字段；命中 0 或 >1 不展开
  身份（空列表）；**名字面为 display_name/real_name/username 三列 contains 模糊
  搜索（W4 收口，原前缀匹配废止；单字可搜）**；出参六字段 user_id/username/
  display_name/org/**department/member_status**（任何情况不回手机号明文）；
  仅 approved；**q 空/纯空白 → 400（下限 2→1，单字 200）**；
  同单位候选优先（【补缺 #R13】）
  （本文件断言改写见工单 W4 §五 a/b，改因随断言登记）
- A5 搜索频控：连续第 11 次搜索 → 429（GEA_RATE_SEARCH_PER_MIN=10 次/分钟/
  用户）；计数持久化在 rate_limits 表（重建连接后计数仍在，重启不丢）

真实模型密钥调用：无（全程规则化端点 + 隔离 users 库）。所有 /api/v2 请求携带
Authorization: Bearer 头。
"""
from __future__ import annotations
import sqlite3
import sys
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w4se", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w4se"] = _app_mod; _app_spec.loader.exec_module(_app_mod)


def _mk_user(prefix: str, phone: str = "", org: str = "", approve: bool = True):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W4-se-pass#2026", phone=phone)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if approve:
        assert am.approve_user(uid, 0)
    if org:
        # admin_update_user 以 "department" 落 org 列（auth_module.py:506-510）；
        # "org" 键是 no-op（评审 W4#11：曾以 org 键造数致同单位用例空转）
        ok, msg = am.admin_update_user(uid, {"department": org})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role("user"), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _users_db():
    return Path(_app_mod.authm.USERS_DB)


def _freeze_clock(monkeypatch, frozen=None):
    """冻结各 auth_module 实例的 datetime.now()（评审 W4#15）：窗口键取自 now()，
    真实时间跨分钟/午夜会分裂窗口致 flaky。app.py 同名重载会产生多个 auth_module
    实例（conftest._iter_auth_modules 同口径），逐一冻结；带 tz 的 now(tz)（令牌
    时间戳）透传真实时间，不影响令牌签发/校验。返回冻结时刻供断言用。"""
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


def _assert_brief_only(users):
    """出参最小字段面（W4 收口后）：user_id/username/display_name/org + department
    （=COALESCE(department,org)）+ member_status（无 project_id 上下文时恒 ''）；
    **任何情况不含手机号**（决策 #23）。字段集由「恰四字段」改为「含且仅含这六项」
    ——定稿 §四⑩ L213 要求展示部门，member_status 承载「已加入/待接受/可邀请」。"""
    for u in users:
        assert set(u) == {"user_id", "username", "display_name", "org", "department",
                          "member_status"}, u
        assert "phone" not in u, u


def test_a4_search_antienum(auth_headers):
    """A4（决策 #23，W4 收口口径）：精确手机号（唯一命中）→ 返回 1 人；模糊/前缀
    手机号 → 不返回手机号字段（出参恒六字段且无 phone）；命中 0 或 >1 不展开身份
    （空列表）；名字面三列 contains（单字/中部子串均可命中）；**空/纯空白 → 400**
    （工单 W4 §五 a 改写：原「q<2 → 400」随单字可搜废止）；非 approved 不出。"""
    client = TestClient(_app_mod.app)
    ph_u = "13800138011"
    ph_dup = "13900139011"
    u1 = _mk_user("w4se1_", phone=ph_u, org="地灾一队")
    u2 = _mk_user("w4se2_", phone=ph_dup)
    u3 = _mk_user("w4se3_", phone=ph_dup)      # 与 u2 同号（>1 命中）
    u4 = _mk_user("w4se4_", phone="13700137011", approve=False)   # 未审批
    # 同单位排序对照（评审 W4#11）：u5 与 viewer 同 org、用户名序最末
    u5 = _mk_user("w4sez_", org="地灾一队")
    viewer = _mk_user("w4svw_", org="地灾一队")
    try:
        # 精确手机号唯一命中 → 恰 1 人（身份展开）
        r = client.get("/api/v2/users/search", params={"q": ph_u},
                       headers=auth_headers)
        assert r.status_code == 200, r.text
        users = r.json()["users"]
        assert len(users) == 1 and users[0]["user_id"] == u1.id, users
        _assert_brief_only(users)
        # 同号多命中（>1）→ 不展开身份
        r = client.get("/api/v2/users/search", params={"q": ph_dup},
                       headers=auth_headers)
        assert r.status_code == 200 and r.json()["users"] == [], r.text
        # 0 命中 → 不展开身份
        r = client.get("/api/v2/users/search", params={"q": "1360013601"},
                       headers=auth_headers)
        assert r.status_code == 200 and r.json()["users"] == [], r.text
        # 前缀手机号边界（评审 W4#10/#22）：≥8 位非完整号（11 位号的前 10 位）走
        # 精确路径 0 命中、<8 位只走名字面——两者都不得凭号展开身份（users==[]，
        # 出参恒四最小字段；原断言 or True 恒真、ph_u[:10] 是完整 10 位号，废止）
        for q in (ph_u[:10], "13800"):
            r = client.get("/api/v2/users/search", params={"q": q},
                           headers=auth_headers)
            assert r.status_code == 200, (q, r.text)
            users = r.json()["users"]
            _assert_brief_only(users)
            assert users == [], (q, users)   # 不得凭号展开身份
        # 名字前缀搜索：命中候选、四最小字段、非 approved 不出
        q = u1.username[:10]
        r = client.get("/api/v2/users/search", params={"q": q}, headers=auth_headers)
        assert r.status_code == 200, r.text
        users = r.json()["users"]
        assert any(x["user_id"] == u1.id for x in users), users
        assert all(x["user_id"] != u4.id for x in users), users
        _assert_brief_only(users)
        # 同单位候选优先（【补缺 #R13】，评审 W4#11 补真实排序断言）：u5 与 viewer
        # 同 org、用户名序最末——org 优先失效时 u5 会落到 u2/u3 之后，断言可判伪
        r = client.get("/api/v2/users/search", params={"q": "w4se"},
                       headers=viewer.headers)
        assert r.status_code == 200, r.text
        order = [x["user_id"] for x in r.json()["users"]]
        _assert_brief_only(r.json()["users"])
        assert u5.id in order and u2.id in order and u3.id in order, order
        assert order.index(u5.id) < order.index(u2.id), order   # 同单位排前
        assert order.index(u5.id) < order.index(u3.id), order
        # 单字搜索（W4 收口/定稿 L212「输单字张能模糊命中」）：q='w' 下限由 2 改 1
        # → 200 且能命中（原断言 400 已按工单（五）改写）；空/纯空白仍 400（在
        # test_w4_search_rate_boundaries 的边界用例覆盖）
        r = client.get("/api/v2/users/search", params={"q": "w"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        users = r.json()["users"]
        _assert_brief_only(users)
        assert any(x["user_id"] in (u1.id, u2.id, u3.id, u5.id) for x in users), users
    finally:
        for u in (u1, u2, u3, u4, u5, viewer):
            _app_mod.authm.delete_user(u.id)


def test_a5_search_rate_limit_persist(users_db, monkeypatch):
    """A5（搜索面，方案 9.6）：连续第 11 次搜索 → 429（10 次/分钟/用户）；
    计数持久化在 rate_limits 表（重建连接后计数仍在，重启不丢）。窗口键冻结防
    跨分钟 flaky（评审 W4#15）。"""
    frozen = _freeze_clock(monkeypatch)
    user = _mk_user("w4rl_")
    client = TestClient(_app_mod.app)
    try:
        for i in range(10):
            r = client.get("/api/v2/users/search", params={"q": f"w4rl{i:02d}"},
                           headers=user.headers)
            assert r.status_code == 200, (i, r.text)
        r = client.get("/api/v2/users/search", params={"q": "w4rl99"},
                       headers=user.headers)
        assert r.status_code == 429, r.text   # 连续第 11 次 → 429
        conn = sqlite3.connect(str(users_db))
        try:
            row = conn.execute(
                "SELECT window_key, count FROM rate_limits WHERE user_id=?"
                " AND action='search'", (user.id,)).fetchone()
            assert row and int(row[1]) == 10, row
            assert row[0] == frozen.strftime("%Y-%m-%dT%H:%M"), row   # 分钟窗冻结键
        finally:
            conn.close()
    finally:
        _app_mod.authm.delete_user(user.id)
