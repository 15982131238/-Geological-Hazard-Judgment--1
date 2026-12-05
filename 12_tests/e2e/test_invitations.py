# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_invitations.py - W4 邀请状态机/防骚扰/入会/频控（验收 A1/A2/A3/A5）

覆盖工单 W4 ②③⑤：
- A1 邀请五态：pending/accepted/rejected/expired/撤销(revoked) 各转移断言；
  非受邀人 accept/reject → 404（invitations.id 可枚举，决策 #6）；
  已 accept/reject/expired/撤销 的复操作 → 409（决策 #6）
- A2 防骚扰（评审问题 6）：拒绝后 7 天内同项目再邀 → 409（写 responded_at 验证
  边界：第 6 天 409、第 8 天 200）；被移出项目后 7 天内再邀 → 409（left_at 同款
  边界）；目标 pending 总数 ≥50 后发起 → 409
- A3 accept 入会：project_members 落 active 行（无二次审批，决策 #7）；移出成员
  后用原 token 请求项目面 → 404（决策 #8：令牌不带项目上下文，每请求实时查
  project_members，移出即时生效）
- A5 频控（邀请面）：第 21 次发起邀请 → 429；被邀 20 次/天/人后再投递 → 429；
  计数持久化在 rate_limits 表（重建连接后计数仍在，重启不丢）
- DDL 幂等：invitations/rate_limits 建表 + 唯一索引（方案 4.2）；8 条邀请/搜索
  路由运行时在位

真实模型密钥调用：无（全程规则化端点 + 隔离 users 库）。所有 /api/v2 请求携带
Authorization: Bearer 头。
"""
from __future__ import annotations
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w4inv", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w4inv"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

_INVITE_API = (
    ("POST", "/api/v2/projects/{pid}/invitations"),
    ("GET", "/api/v2/projects/{pid}/invitations"),
    ("GET", "/api/v2/invitations"),
    ("GET", "/api/v2/invitations/by-code"),
    ("POST", "/api/v2/invitations/{iid}/accept"),
    ("POST", "/api/v2/invitations/{iid}/reject"),
    ("DELETE", "/api/v2/invitations/{iid}"),
    ("GET", "/api/v2/users/search"),
    ("GET", "/api/v2/users/departments"),   # W4 收口增量（⑩ 部门下拉数据源）
)


def _mk_user(prefix: str):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W4-inv-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    token = am.make_token(uid, am.normalize_role("user"), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers, tag: str = "w4i") -> int:
    r = client.post("/api/v2/projects",
                    json={"name": f"{tag}项目" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _users_db():
    return Path(_app_mod.authm.USERS_DB)


def _iso_days_ago(days: float) -> str:
    """与 project_auth._now_iso 同格式（%Y-%m-%dT%H:%M:%S%z）的过去时间串——
    写库验证冷却/过期边界（工单 A2 允许写冷却字段验证边界）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S%z",
                         time.localtime(time.time() - days * 86400.0))


def _sql(users_db, sql: str, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _invite_rows(users_db, iid: int):
    return _sql(users_db, "SELECT * FROM invitations WHERE id=?", (iid,))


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


def test_w4_ddl_idempotent_and_api_surfaces(users_db):
    """A1 前置：invitations/rate_limits DDL 幂等（init_db 重跑无错、表与唯一索引
    在位）；9 条邀请/搜索/部门路由（W4 收口补 /users/departments）运行时全部在位（源/运行时对账由
    test_auth_coverage.py 门禁覆盖）。"""
    am = _app_mod.authm
    am.init_db()
    am.init_db()   # 幂等重跑
    names = {r["name"] for r in _sql(users_db, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"invitations", "rate_limits"} <= names, names
    idx = {r["name"] for r in _sql(users_db, "SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_invitations_code", "idx_rate_unique"} <= idx, idx
    client = TestClient(_app_mod.app)
    routes = {(m.upper(), r.path) for r in client.app.routes if hasattr(r, "methods")
              for m in r.methods}
    # FastAPI 运行时 path 保留模板字面量（/api/v2/invitations/{iid}/accept），直接比模板
    missing = [pair for pair in _INVITE_API if pair not in routes]
    assert not missing, (missing, sorted(routes))


def test_a1_invite_five_states(auth_headers):
    """A1：五态转移全覆盖 + 防遍历（决策 #6）。
    pending → accepted（本人 accept）/ rejected（本人 reject）/ revoked（owner
    撤销）/ expired（过期惰性置）；非受邀人 accept/reject 一律 404；
    非 pending 复操作一律 409；by-code 仅本人 pending 命中。"""
    invitee = _mk_user("w4st_")
    bystander = _mk_user("w4stb_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        # ---- pending：创建即未决，invite_code 8 位、expires_at 在未来
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        inv1 = r.json()["invitation"]
        assert inv1["status"] == "pending", inv1
        assert len(inv1["invite_code"]) == 8, inv1
        assert inv1["expires_at"] > inv1["created_at"], inv1
        assert inv1["invitee"]["user_id"] == invitee.id, inv1
        # ---- 非受邀人 accept/reject → 404（id 可枚举，决策 #6 硬约束）
        r = client.post(f"/api/v2/invitations/{inv1['id']}/accept",
                        headers=bystander.headers)
        assert r.status_code == 404, r.text
        r = client.post(f"/api/v2/invitations/{inv1['id']}/reject",
                        headers=bystander.headers)
        assert r.status_code == 404, r.text
        assert _invite_rows(udb, inv1["id"])[0]["status"] == "pending"
        # ---- accepted：本人 accept → 入会；复操作 409（决策 #6）
        r = client.post(f"/api/v2/invitations/{inv1['id']}/accept",
                        headers=invitee.headers)
        assert r.status_code == 200 and r.json()["ok"] is True, r.text
        assert _invite_rows(udb, inv1["id"])[0]["status"] == "accepted"
        r = client.post(f"/api/v2/invitations/{inv1['id']}/accept",
                        headers=invitee.headers)
        assert r.status_code == 409, r.text
        r = client.post(f"/api/v2/invitations/{inv1['id']}/reject",
                        headers=invitee.headers)
        assert r.status_code == 409, r.text
        # ---- 已 accepted 复操作：DELETE → 409（决策 #6；评审 W4#14 补断言）
        r = client.delete(f"/api/v2/invitations/{inv1['id']}", headers=auth_headers)
        assert r.status_code == 409, r.text
        # ---- rejected：第二邀请本人 reject → rejected；复操作 409
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": bystander.id}, headers=auth_headers)
        inv2 = r.json()["invitation"]
        r = client.post(f"/api/v2/invitations/{inv2['id']}/reject",
                        headers=bystander.headers)
        assert r.status_code == 200, r.text
        assert _invite_rows(udb, inv2["id"])[0]["status"] == "rejected"
        r = client.post(f"/api/v2/invitations/{inv2['id']}/accept",
                        headers=bystander.headers)
        assert r.status_code == 409, r.text
        r = client.post(f"/api/v2/invitations/{inv2['id']}/reject",
                        headers=bystander.headers)
        assert r.status_code == 409, r.text
        # ---- revoked（撤销）：owner DELETE → revoked；再 accept/DELETE → 409
        outsider = _mk_user("w4sto_")
        try:
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": outsider.id}, headers=auth_headers)
            inv3 = r.json()["invitation"]
            r = client.delete(f"/api/v2/invitations/{inv3['id']}", headers=auth_headers)
            assert r.status_code == 200 and r.json() == {"ok": True}, r.text
            assert _invite_rows(udb, inv3["id"])[0]["status"] == "revoked"
            r = client.post(f"/api/v2/invitations/{inv3['id']}/accept",
                            headers=outsider.headers)
            assert r.status_code == 409, r.text
            r = client.delete(f"/api/v2/invitations/{inv3['id']}", headers=auth_headers)
            assert r.status_code == 409, r.text
            # 受邀人自撤 pending → 403（应走 reject，7.1 可见不允许）
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": outsider.id}, headers=auth_headers)
            inv3b = r.json()["invitation"]
            r = client.delete(f"/api/v2/invitations/{inv3b['id']}",
                              headers=outsider.headers)
            assert r.status_code == 403, r.text
            r = client.delete(f"/api/v2/invitations/{inv3b['id']}",
                              headers=bystander.headers)
            assert r.status_code == 404, r.text   # 无关人不可见
            client.delete(f"/api/v2/invitations/{inv3b['id']}", headers=auth_headers)
        finally:
            _app_mod.authm.delete_user(outsider.id)
        # ---- expired：expires_at 写成过去 → accept 409 且惰性置 expired
        late = _mk_user("w4stl_")
        try:
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": late.id}, headers=auth_headers)
            inv4 = r.json()["invitation"]
            _sql(udb, "UPDATE invitations SET expires_at=? WHERE id=?",
                 (_iso_days_ago(1), inv4["id"]))
            r = client.post(f"/api/v2/invitations/{inv4['id']}/accept",
                            headers=late.headers)
            assert r.status_code == 409, r.text
            assert _invite_rows(udb, inv4["id"])[0]["status"] == "expired"
        finally:
            _app_mod.authm.delete_user(late.id)
        # ---- by-code：仅本人 pending 命中；他人/非 pending → 404
        share = _mk_user("w4stc_")
        try:
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": share.id}, headers=auth_headers)
            inv5 = r.json()["invitation"]
            r = client.get("/api/v2/invitations/by-code",
                           params={"code": inv5["invite_code"]}, headers=share.headers)
            assert r.status_code == 200, r.text
            assert r.json()["invitation"]["id"] == inv5["id"]
            assert r.json()["project"]["id"] == pid
            r = client.get("/api/v2/invitations/by-code",
                           params={"code": inv5["invite_code"]}, headers=bystander.headers)
            assert r.status_code == 404, r.text
            r = client.get("/api/v2/invitations/by-code",
                           params={"code": "NOPE" + uuid.uuid4().hex[:4]},
                           headers=share.headers)
            assert r.status_code == 404, r.text
            client.post(f"/api/v2/invitations/{inv5['id']}/reject", headers=share.headers)
            r = client.get("/api/v2/invitations/by-code",
                           params={"code": inv5["invite_code"]}, headers=share.headers)
            assert r.status_code == 404, r.text   # 非 pending 不命中
        finally:
            _app_mod.authm.delete_user(share.id)
        # ---- 列表：我收到的/我发出的（出参含 invite_code/status，【补缺 #R34】）
        r = client.get("/api/v2/invitations", headers=invitee.headers)
        assert r.status_code == 200, r.text
        got = r.json()
        assert got["total"] >= 1 and all("invite_code" in x and "status" in x
                                         for x in got["invitations"]), got
        r = client.get(f"/api/v2/projects/{pid}/invitations", headers=auth_headers)
        assert r.status_code == 200 and r.json()["total"] >= 4, r.text
    finally:
        _app_mod.authm.delete_user(invitee.id)
        _app_mod.authm.delete_user(bystander.id)


def test_a2_anti_harassment_cooldown_and_pending_cap(auth_headers):
    """A2 防骚扰（评审问题 6）：
    - 拒绝后 7 天内同项目再邀 → 409；边界（写 responded_at）：第 6 天 409、
      第 8 天 200（冷却与 GEA_INVITE_EXPIRE_DAYS=7 同值，方案 9.6）
    - 被移出项目后 7 天内再邀 → 409（left_at 同款边界）
    - pending 上限双维度（评审 W4#17）：被邀请人全局 ≥50 或本项目 ≥50 后发起 →
      409（各限 50，方案 4.4「每项目 50」∪ 工单 W4③「目标 pending 总数 50」）"""
    invitee = _mk_user("w4cd_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        # 拒绝 → 立即再邀 409
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        inv = r.json()["invitation"]
        assert client.post(f"/api/v2/invitations/{inv['id']}/reject",
                           headers=invitee.headers).status_code == 200
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 409, r.text
        # 边界：拒绝发生在第 6 天 → 仍 409
        _sql(udb, "UPDATE invitations SET responded_at=? WHERE id=?",
             (_iso_days_ago(6), inv["id"]))
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 409, r.text
        # 边界：拒绝发生在第 8 天 → 冷却已过，200
        _sql(udb, "UPDATE invitations SET responded_at=? WHERE id=?",
             (_iso_days_ago(8), inv["id"]))
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        inv2 = r.json()["invitation"]
        client.delete(f"/api/v2/invitations/{inv2['id']}", headers=auth_headers)  # 清场
        # 被移出 → 冷却（left_at 近 409 / 8 天前 200）
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        inv3 = r.json()["invitation"]
        assert client.post(f"/api/v2/invitations/{inv3['id']}/accept",
                           headers=invitee.headers).status_code == 200
        assert client.delete(f"/api/v2/projects/{pid}/members/{invitee.id}",
                             headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 409, r.text   # 移出后 7 天内再邀 409
        _sql(udb, "UPDATE project_members SET left_at=? WHERE project_id=? AND user_id=?",
             (_iso_days_ago(8), pid, invitee.id))
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        inv4 = r.json()["invitation"]
        client.delete(f"/api/v2/invitations/{inv4['id']}", headers=auth_headers)
        # pending 上限（被邀请人全局维度，工单 W4③）：目标已有 50 条未决 → 发起 409
        heavy = _mk_user("w4cap_")
        try:
            for i in range(50):
                _sql(udb,
                     "INSERT INTO invitations(project_id, inviter_id, invitee_id,"
                     " invite_code, status, created_at, expires_at)"
                     " VALUES(?,?,?,?,'pending',?,?)",
                     (100000 + i, auth_headers_uid(auth_headers), heavy.id,
                      uuid.uuid4().hex[:8].upper(), _iso_days_ago(0),
                      _iso_days_ago(-1)))
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": heavy.id}, headers=auth_headers)
            assert r.status_code == 409, r.text
        finally:
            _app_mod.authm.delete_user(heavy.id)
        # pending 上限（项目维度，方案 4.4「每项目 50」，评审 W4#17）：本项目已有
        # 50 条未决 → 向新目标发起 409（与被邀请人全局维度并存，双维度各限 50）
        heavy2 = _mk_user("w4cap2_")
        try:
            pid2 = _mk_project(client, auth_headers, tag="w4cap")
            for i in range(50):
                _sql(udb,
                     "INSERT INTO invitations(project_id, inviter_id, invitee_id,"
                     " invite_code, status, created_at, expires_at)"
                     " VALUES(?,?,?,?,'pending',?,?)",
                     (pid2, auth_headers_uid(auth_headers), 200000 + i,
                      uuid.uuid4().hex[:8].upper(), _iso_days_ago(0),
                      _iso_days_ago(-1)))
            r = client.post(f"/api/v2/projects/{pid2}/invitations",
                            json={"user_id": heavy2.id}, headers=auth_headers)
            assert r.status_code == 409, r.text
        finally:
            _app_mod.authm.delete_user(heavy2.id)
    finally:
        _app_mod.authm.delete_user(invitee.id)


def auth_headers_uid(headers) -> int:
    """auth_headers 对应 uid（令牌 payload 解析）。"""
    token = headers["Authorization"].split(" ", 1)[1]
    return int(_app_mod.authm.verify_token(token)["uid"])


def test_a3_accept_membership_and_removal_live(auth_headers):
    """A3（决策 #7/#8）：accept 后 project_members 多一条 active 行（无二次审批）；
    移出成员后用原 token 请求项目任务/详情 → 404（令牌不带项目上下文、每请求实时
    查 project_members，移出即时失效）。"""
    invitee = _mk_user("w4ac_")
    client = TestClient(_app_mod.app)
    udb = _users_db()
    try:
        pid = _mk_project(client, auth_headers)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitee.id}, headers=auth_headers)
        inv = r.json()["invitation"]
        # 未决邀请数真实取数（评审 W4#13）：pending 存续期 stats.open_invites==1
        r = client.get(f"/api/v2/projects/{pid}", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["stats"]["open_invites"] == 1, r.json()["stats"]
        rows_before = _sql(udb,
                           "SELECT * FROM project_members WHERE project_id=? AND user_id=?",
                           (pid, invitee.id))
        assert not [m for m in rows_before if m["status"] == "active"], rows_before
        assert client.post(f"/api/v2/invitations/{inv['id']}/accept",
                           headers=invitee.headers).status_code == 200
        # accept 后未决清零（评审 W4#13）
        r = client.get(f"/api/v2/projects/{pid}", headers=invitee.headers)
        assert r.status_code == 200, r.text
        assert r.json()["stats"]["open_invites"] == 0, r.json()["stats"]
        rows = _sql(udb, "SELECT * FROM project_members WHERE project_id=? AND user_id=?",
                    (pid, invitee.id))
        act = [m for m in rows if m["status"] == "active"]
        assert len(act) == 1 and act[0]["role"] == "member", rows
        assert act[0]["invited_by"] == auth_headers_uid(auth_headers), act[0]
        # 入会即可见项目（决策 #8：每请求实时查 members）
        r = client.get(f"/api/v2/projects/{pid}", headers=invitee.headers)
        assert r.status_code == 200 and r.json()["my_role"] == "member", r.text
        r = client.get(f"/api/v2/projects/{pid}/tasks", headers=invitee.headers)
        assert r.status_code == 200, r.text
        # 移出后旧 token 下一请求即失效（404，决策 #8/7.1 被移出不可见）
        assert client.delete(f"/api/v2/projects/{pid}/members/{invitee.id}",
                             headers=auth_headers).status_code == 200
        r = client.get(f"/api/v2/projects/{pid}/tasks", headers=invitee.headers)
        assert r.status_code == 404, r.text
        r = client.get(f"/api/v2/projects/{pid}", headers=invitee.headers)
        assert r.status_code == 404, r.text
    finally:
        _app_mod.authm.delete_user(invitee.id)


def test_a5_invite_rate_limits_persist(users_db, monkeypatch):
    """A5（邀请面，方案 9.6）：发起 20 次/天/人，第 21 次发起 → 429；被邀 20 次/
    天/人后再投递 → 429；计数持久化在 rate_limits 表（重建连接后计数仍在，
    重启不丢）。全程自建用户（auth_headers 为 function 级，避免跨文件窗口串扰）。
    日窗键冻结防跨午夜 flaky（评审 W4#15）。"""
    _freeze_clock(monkeypatch)
    owner = _mk_user("w4rt_")
    owner_b = _mk_user("w4rtB_")
    target = None
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, owner.headers)
        invitees = []
        for i in range(21):
            u = _mk_user(f"w4ri{i % 3}_")
            invitees.append(u)
        # 发起频控：前 20 次成功、第 21 次 429
        for i in range(20):
            r = client.post(f"/api/v2/projects/{pid}/invitations",
                            json={"user_id": invitees[i].id}, headers=owner.headers)
            assert r.status_code == 200, (i, r.text)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": invitees[20].id}, headers=owner.headers)
        assert r.status_code == 429, r.text
        rows = _sql(users_db,
                    "SELECT window_key, count FROM rate_limits WHERE user_id=?"
                    " AND action='invite'", (owner.id,))
        assert rows and int(rows[0]["count"]) == 20, rows
        # 被邀频控：同一人被 20 个不同项目投递后，第 21 次投递 → 429
        target = _mk_user("w4rtX_")
        for i in range(20):
            p = _mk_project(client, owner_b.headers, tag=f"w4rp{i}")
            r = client.post(f"/api/v2/projects/{p}/invitations",
                            json={"user_id": target.id}, headers=owner_b.headers)
            assert r.status_code == 200, (i, r.text)
        p21 = _mk_project(client, owner_b.headers, tag="w4rp21")
        r = client.post(f"/api/v2/projects/{p21}/invitations",
                        json={"user_id": target.id}, headers=owner_b.headers)
        assert r.status_code == 429, r.text   # 被邀档超限（invited 20/天/人）
        rows = _sql(users_db,
                    "SELECT window_key, count FROM rate_limits WHERE user_id=?"
                    " AND action='invited'", (target.id,))
        assert rows and int(rows[0]["count"]) == 20, rows
        # 持久化（重启模拟：重建连接后计数仍在；owner 档同断言）
        conn = sqlite3.connect(str(users_db))
        try:
            n = conn.execute(
                "SELECT count FROM rate_limits WHERE user_id=? AND action='invite'",
                (owner.id,)).fetchone()
            assert n and int(n[0]) == 20, n
        finally:
            conn.close()
    finally:
        for u in invitees:
            _app_mod.authm.delete_user(u.id)
        _app_mod.authm.delete_user(owner.id)
        _app_mod.authm.delete_user(owner_b.id)
        if target is not None:
            _app_mod.authm.delete_user(target.id)
