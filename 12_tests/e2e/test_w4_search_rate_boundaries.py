# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w4_search_rate_boundaries.py - W4 搜索防枚举/频控边界补充（验收 A4/A5）

在 test_search_antienum.py / test_invitations.py 正面用例之外补齐：
- A4 防枚举边界（决策 #23）：手机号唯一命中但账号非 approved → 不展开（空列表，
  phone 路径同样只认 approved）；≥8 位纯数字非精确号（如号段前缀）→ 精确路径
  0 命中不展开；q 空/纯空白 → 400；**缺省 limit=10、封顶 20（limit=100 亦截到
  20；工单 W4 §五 e 改写：原封顶 10 随单字命中面大提升，改因见用例注释）**；同单位候选
  真实排前（【补缺 #R13】排序断言）
- A5 频控边界（方案 9.6）：额度按用户隔离（A 打满 429 不影响 B）；校验失败的
  发起不耗额度（先 25 次非法发起，再 20 次合法发起全部 200，第 21 次才 429）；
  q 过短 400 不耗搜索额度；被邀档超限时发起人档不白耗（peek 先查后计数）；
  窗口键格式：search=分钟窗 'YYYY-MM-DDTHH:MM'、invite/invited=日窗
  'YYYY-MM-DD'
- 并发写：多线程并发搜索不撕裂（响应只允许 200/429、计数==成功次数且≤上限）

所有 /api/v2 请求携带 Authorization: Bearer 头（_mk_user 自签）。全程规则化
端点，不触真实模型。
"""
from __future__ import annotations
import sqlite3
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w4sr", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w4sr"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

_SEARCH_CAP = _app_mod.authm.RATE_SEARCH_PER_MIN      # 10/分钟（env 可配）
_INVITE_CAP = _app_mod.authm.RATE_INVITE_PER_DAY      # 20/天（env 可配）
_INVITED_CAP = _app_mod.authm.RATE_INVITED_PER_DAY    # 20/天/人（env 可配）


def _mk_user(prefix: str, phone: str = "", org: str = "", approve: bool = True,
             display_name: str = ""):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W4-sr-pass#2026", display_name=display_name, phone=phone)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if approve:
        assert am.approve_user(uid, 0)
    if org:
        # admin_update_user 以 "department" 落 org 列（auth_module.py:506-510）
        ok, msg = am.admin_update_user(uid, {"department": org})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role("user"), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers, tag: str = "w4s") -> int:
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


# ====== A4：防枚举边界 ======

def test_a4_phone_path_edges(auth_headers):
    """手机号唯一命中但非 approved → 不展开（空列表）；≥8 位纯数字非精确号
    （号段前缀）→ 精确路径 0 命中、不展开身份；q 空/纯空白 → 400。"""
    client = TestClient(_app_mod.app)
    ph_pending = "1350013501"
    ph_live = "1360013601"
    u_pending = _mk_user("w4sp_", phone=ph_pending, approve=False)
    u_live = _mk_user("w4sl_", phone=ph_live)
    try:
        # 未审批的唯一手机号命中 → 不展开身份（phone 路径同样只认 approved）
        r = client.get("/api/v2/users/search", params={"q": ph_pending},
                       headers=auth_headers)
        assert r.status_code == 200 and r.json()["users"] == [], r.text
        # 已审批唯一手机号 → 恰 1 人（对照组，证明上面是防枚举而非路径失效）
        r = client.get("/api/v2/users/search", params={"q": ph_live},
                       headers=auth_headers)
        users = r.json()["users"]
        assert len(users) == 1 and users[0]["user_id"] == u_live.id, users
        # W4 收口：出参增 department/member_status；恒不含 phone（工单（五）改写）
        assert set(users[0]) == {"user_id", "username", "display_name", "org",
                                 "department", "member_status"}, users
        assert "phone" not in users[0], users
        # ≥8 位纯数字但非精确号（前缀 8 位）→ 精确路径 0 命中，不展开身份
        r = client.get("/api/v2/users/search", params={"q": ph_live[:8]},
                       headers=auth_headers)
        assert r.status_code == 200 and r.json()["users"] == [], r.text
        # q 空/纯空白 → 400
        for q in ("", "  ", "\t"):
            r = client.get("/api/v2/users/search", params={"q": q}, headers=auth_headers)
            assert r.status_code == 400, (repr(q), r.text)
    finally:
        _app_mod.authm.delete_user(u_pending.id)
        _app_mod.authm.delete_user(u_live.id)


def test_a4_limit_cap_and_org_priority(auth_headers):
    """缺省 limit=10、封顶 20（W4 一.7：limit=100 → 14 命中全出；24 命中 → 截到 20）；
    同单位候选真实排前（【补缺 #R13】）。工单 W4 §五 e 改写（原断言「封顶 10」）。"""
    client = TestClient(_app_mod.app)
    prefix_name = "w4org_" + uuid.uuid4().hex[:6]
    same_org = "地灾甲队-" + uuid.uuid4().hex[:4]
    viewer = _mk_user("w4vw_", org=same_org)
    peers = []
    try:
        # 候选 14 人（>10）：u_same 与 viewer 同 org；用户名前缀 w4oz 保证 u_same/
        # u_other 在排序上先于 peers（组内按 username 升序）
        u_same = _mk_user("w4os_", org=same_org, display_name=prefix_name)
        u_other = _mk_user("w4oo_", org="地灾乙队-" + uuid.uuid4().hex[:4],
                           display_name=prefix_name + "乙")
        peers.extend([u_same, u_other])
        for i in range(12):
            peers.append(_mk_user(f"w4oz{i:02d}_", display_name=prefix_name + "f"))
        # 同单位排前：viewer 与 u_same 同 org → u_same 在 u_other 之前（且都在前 10）
        r = client.get("/api/v2/users/search", params={"q": prefix_name},
                       headers=viewer.headers)
        assert r.status_code == 200, r.text
        order = [x["user_id"] for x in r.json()["users"]]
        assert u_same.id in order and u_other.id in order, order
        assert order.index(u_same.id) < order.index(u_other.id), order
        # 缺省 limit=10 → 10 条（14 命中被页长截断）；limit 封顶 20（W4 一.7：
        # 单字/常见字命中面大，原封顶 10 提为 20）→ limit=100 时 14 条全出
        r = client.get("/api/v2/users/search", params={"q": prefix_name},
                       headers=viewer.headers)
        assert r.status_code == 200 and len(r.json()["users"]) == 10, r.json()
        r = client.get("/api/v2/users/search", params={"q": prefix_name, "limit": 100},
                       headers=viewer.headers)
        assert r.status_code == 200 and len(r.json()["users"]) == 14, r.json()
        for x in r.json()["users"]:
            assert set(x) == {"user_id", "username", "display_name", "org",
                              "department", "member_status"}, x
            assert "phone" not in x, x
        # 超过新封顶（>20 命中）时截到 20：再补 10 个同前缀候选（共 24 命中）
        for i in range(10):
            peers.append(_mk_user(f"w4oy{i:02d}_", display_name=prefix_name + "g"))
        r = client.get("/api/v2/users/search", params={"q": prefix_name, "limit": 100},
                       headers=viewer.headers)
        assert r.status_code == 200, r.text
        assert len(r.json()["users"]) == 20, r.json()
    finally:
        _app_mod.authm.delete_user(viewer.id)
        for u in peers:
            _app_mod.authm.delete_user(u.id)


# ====== A5：频控边界 ======

def test_a5_rate_isolation_between_users(users_db, monkeypatch):
    """额度按用户隔离：A 打满搜索额度 → 429；B 正常 200；rate_limits 行互不串。
    窗口键冻结防跨分钟 flaky（评审 W4#15）。"""
    _freeze_clock(monkeypatch)
    user_a = _mk_user("w4ia_")
    user_b = _mk_user("w4ib_")
    client = TestClient(_app_mod.app)
    try:
        for i in range(_SEARCH_CAP):
            r = client.get("/api/v2/users/search", params={"q": f"w4ia{i:02d}"},
                           headers=user_a.headers)
            assert r.status_code == 200, (i, r.text)
        r = client.get("/api/v2/users/search", params={"q": "w4ia99"},
                       headers=user_a.headers)
        assert r.status_code == 429, r.text
        r = client.get("/api/v2/users/search", params={"q": "w4ib01"},
                       headers=user_b.headers)
        assert r.status_code == 200, r.text
        rows = {r["user_id"]: r["count"] for r in _sql(
            users_db, "SELECT user_id, count FROM rate_limits WHERE action='search'")}
        assert rows.get(user_a.id) == _SEARCH_CAP, rows
        assert rows.get(user_b.id) == 1, rows
    finally:
        _app_mod.authm.delete_user(user_a.id)
        _app_mod.authm.delete_user(user_b.id)


def test_a5_failed_requests_do_not_consume_invite_quota(users_db, monkeypatch):
    """发起面：校验失败（400/404/409）不耗额度——先 25 次非法发起，再 _INVITE_CAP
    次合法发起全部 200，第 _INVITE_CAP+1 次才 429；rate_limits.count==成功次数。
    窗口键冻结防跨午夜 flaky（评审 W4#15）。"""
    _freeze_clock(monkeypatch)
    owner = _mk_user("w4fq_")
    client = TestClient(_app_mod.app)
    invitees = []
    try:
        pid = _mk_project(client, owner.headers)
        # 25 次非法发起（role 非法 400 / 目标不存在 404 / 自邀 409）
        for i in range(25):
            if i % 3 == 0:
                body = {"user_id": owner.id}
            elif i % 3 == 1:
                body = {"user_id": 99999999}
            else:
                body = {"user_id": owner.id, "role": "owner"}
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json=body, headers=owner.headers)
            assert r.status_code in (400, 404, 409), (i, r.status_code, r.text)
        rows = _sql(users_db,
                    "SELECT count FROM rate_limits WHERE user_id=? AND action='invite'",
                    (owner.id,))
        assert not rows, rows   # 非法请求零计数
        # 合法发起满额全过，第 +1 次 429
        for i in range(_INVITE_CAP):
            u = _mk_user(f"w4fi{i:02d}_")
            invitees.append(u)
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": u.id}, headers=owner.headers)
            assert r.status_code == 200, (i, r.text)
        extra = _mk_user("w4fx_")
        invitees.append(extra)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": extra.id}, headers=owner.headers)
        assert r.status_code == 429, r.text
        rows = _sql(users_db,
                    "SELECT count FROM rate_limits WHERE user_id=? AND action='invite'",
                    (owner.id,))
        assert rows and int(rows[0]["count"]) == _INVITE_CAP, rows
    finally:
        for u in invitees:
            _app_mod.authm.delete_user(u.id)
        _app_mod.authm.delete_user(owner.id)


def test_a5_short_q_does_not_consume_search_quota(users_db, monkeypatch):
    """q 为空/纯空白 400 发生在频控之前，不耗额度：5 次 400 后 _SEARCH_CAP 次有效
    搜索全部 200，第 +1 次才 429；count==_SEARCH_CAP。窗口键冻结防跨分钟 flaky
    （评审 W4#15）。
    **W4 收口改写（工单（五））**：原用例用 q='w' 表达「过短」，但定稿 L212 要求单字
    可搜（q 下限 2 → 1，单字 200），故「过短」改用空串/纯空白表达——校验序
    （q → limit → project_id → 频控）与「400 不耗额度」的原意不变。"""
    _freeze_clock(monkeypatch)
    user = _mk_user("w4sq_")
    client = TestClient(_app_mod.app)
    try:
        for empty in ("", " ", "	"):
            r = client.get("/api/v2/users/search", params={"q": empty},
                           headers=user.headers)
            assert r.status_code == 400, (repr(empty), r.text)
        rows = _sql(users_db,
                    "SELECT count FROM rate_limits WHERE user_id=? AND action='search'",
                    (user.id,))
        assert not rows, rows
        for i in range(_SEARCH_CAP):
            r = client.get("/api/v2/users/search", params={"q": f"w4sq{i:02d}"},
                           headers=user.headers)
            assert r.status_code == 200, (i, r.text)
        r = client.get("/api/v2/users/search", params={"q": "w4sq99"},
                       headers=user.headers)
        assert r.status_code == 429, r.text
        rows = _sql(users_db,
                    "SELECT count FROM rate_limits WHERE user_id=? AND action='search'",
                    (user.id,))
        assert rows and int(rows[0]["count"]) == _SEARCH_CAP, rows
    finally:
        _app_mod.authm.delete_user(user.id)


def test_a5_invited_cap_blocks_without_charging_inviter(users_db, monkeypatch):
    """被邀档超限（invited 达上限）→ 429，且发起人档不白耗（原子占额整体回滚，
    评审 W4#2）：rate_limits 中发起人 action='invite' 无计数行。窗口键冻结防
    跨午夜 flaky（评审 W4#15）。"""
    frozen = _freeze_clock(monkeypatch)
    owner = _mk_user("w4ic_")
    target = _mk_user("w4it_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, owner.headers)
        # 预置被邀档满额（冻结日窗——与窗口键同源，防跨午夜分裂，评审 W4#15）
        day = frozen.strftime("%Y-%m-%d")
        _sql(users_db,
             "INSERT INTO rate_limits(user_id, action, project_id, window_key, count)"
             " VALUES(?, 'invited', 0, ?, ?)", (target.id, day, _INVITED_CAP))
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": target.id}, headers=owner.headers)
        assert r.status_code == 429, r.text
        rows = _sql(users_db,
                    "SELECT count FROM rate_limits WHERE user_id=? AND action='invite'",
                    (owner.id,))
        assert not rows, rows   # 发起人额度未被白耗
    finally:
        _app_mod.authm.delete_user(owner.id)
        _app_mod.authm.delete_user(target.id)


def test_a5_window_key_formats(users_db, monkeypatch):
    """窗口键格式（方案 4.2 DDL 注释）：search=分钟窗 'YYYY-MM-DDTHH:MM'（16 位含
    T）；invite/invited=日窗 'YYYY-MM-DD'（10 位无 T）。窗口键冻结防跨午夜
    flaky（评审 W4#15）。"""
    frozen = _freeze_clock(monkeypatch)
    owner = _mk_user("w4wk_")
    target = _mk_user("w4wkt_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, owner.headers)
        assert client.get("/api/v2/users/search", params={"q": "w4wk"},
                          headers=owner.headers).status_code == 200
        assert client.post(f"/api/v2/projects/{pid}/invitations",
                           json={"user_id": target.id},
                           headers=owner.headers).status_code == 200
        rows = _sql(users_db, "SELECT action, window_key FROM rate_limits WHERE user_id IN (?,?)",
                    (owner.id, target.id))
        by_action = {r["action"]: r["window_key"] for r in rows}
        wk = by_action.get("search", "")
        assert len(wk) == 16 and "T" in wk, by_action
        for act in ("invite", "invited"):
            wk = by_action.get(act, "")
            assert len(wk) == 10 and "T" not in wk and wk == \
                frozen.strftime("%Y-%m-%d"), (act, by_action)
    finally:
        _app_mod.authm.delete_user(owner.id)
        _app_mod.authm.delete_user(target.id)


# ====== 并发写 ======

def test_a5_concurrent_search_count_consistent(users_db, monkeypatch):
    """多线程并发搜索（总数远超上限）：响应只允许 200/429、无 5xx；终态强断言
    （评审 W4#2 收紧）：成功数恰等于上限、计数==成功数==上限——原子占额被破坏
    （放量突破或欠计）即失败。窗口键冻结防跨分钟 flaky（评审 W4#15）。"""
    _freeze_clock(monkeypatch)
    user = _mk_user("w4cc_")
    n_threads, per_thread = 5, 5
    barrier = threading.Barrier(n_threads)
    results: list = []
    lock = threading.Lock()
    try:
        def _searcher(idx: int):
            c = TestClient(_app_mod.app)
            barrier.wait(timeout=30)
            for i in range(per_thread):
                try:
                    r = c.get("/api/v2/users/search",
                              params={"q": f"w4cc{idx}{i}"}, headers=user.headers)
                    with lock:
                        results.append(r.status_code)
                except Exception as e:  # noqa: BLE001 - 收集后统一断言
                    with lock:
                        results.append("exc:" + repr(e))

        threads = [threading.Thread(target=_searcher, args=(k,)) for k in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        assert all(not t.is_alive() for t in threads), "搜索线程未在超时内结束"
        assert results and all(code in (200, 429) for code in results), results
        n_ok = sum(1 for code in results if code == 200)
        expect = min(n_threads * per_thread, _SEARCH_CAP)
        assert n_ok == expect, results   # 恰等于上限：放量突破即失败（评审 W4#2）
        rows = _sql(users_db,
                    "SELECT count FROM rate_limits WHERE user_id=? AND action='search'",
                    (user.id,))
        assert rows and int(rows[0]["count"]) == n_ok == expect, (rows, n_ok)   # 计数==成功数==上限
    finally:
        _app_mod.authm.delete_user(user.id)
