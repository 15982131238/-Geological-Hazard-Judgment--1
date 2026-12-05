"""
12_tests/e2e/test_w2_boundaries.py - W2 边界与异常（越权 403/404、非法状态、并发写）

- 越权：member 提交/复核/取消他人记录 403；缺任务 404；匿名/伪造/过期/幽灵令牌 401
  （strict 默认下匿名一律 401，见 test_anonymous_create_rejected_strict；评审2#R7
  头注释对齐——不再写「匿名创建」口径）；存量未归属记录（owner_uid=0）仅全局
  admin 只读
- 错误序（app_v2 实测契约）：
  review = 401→404→403→400→409（先身份、再任务、再权限、再入参、最后状态）
  submit = 401→404→403→409(pass 锁)→409(源态)
  PATCH status = 401→404→400→403(仅 CANCELLED)→403(权限)→409(终态)；
  认证前置（评审 #5/#23：无令牌一律 401，不得凭返回码分辨值校验结果），
  取值校验仍先于授权（已认证非 owner 发非法值报 400 而非 403，参数错误与
  身份错误不混报）
- 非法状态：非待审态 review 409、待审两态均可 review、CANCELLED 从 RETURNED 可取消、
  review 非对象/缺 body 入参被拒（不得 2xx/5xx）
- 并发写：同任务 submit×5 + review×5 交叉，无 5xx、JSON 无撕裂、留痕行合法

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 统一提供）；全程规则化端点 + 合成 image_hashes，不触真实模型。
"""
from __future__ import annotations
import json
import sqlite3
import sys
import threading
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w2bnd", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w2bnd"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"


def _task_file(tid: str) -> Path:
    return TASK_DIR / f"{tid}.json"


def _point_id(client: TestClient, headers, pid: int) -> int:
    """W2① 起「项目内建单必挂点位」：前置夹具建一个点位并返回其 id
    （本文件断言不涉点位数，仅满足建单契约）。"""
    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": 30.0, "lng": 103.0}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]["id"]


def _create(client, headers, **extra) -> str:
    payload = {"image_hashes": ["w2bh" + uuid.uuid4().hex[:12] + "0" * 47],
               "submitter_id": "w2bnd"}
    payload.update(extra)
    if payload.get("project_id") and not payload.get("point_id"):
        payload["point_id"] = _point_id(client, headers, payload["project_id"])   # W2①
    r = client.post("/api/v2/analysis-tasks", json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _cleanup(*tids) -> None:
    for tid in tids:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def _force_status(tid: str, status: str) -> None:
    p = _task_file(tid)
    task = json.loads(p.read_text(encoding="utf-8"))
    task["status"] = status
    p.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")


def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W2-bnd-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers) -> int:
    """建项目（W3 起 403/400 语义面在项目上下文断言，见各用例 docstring）。"""
    r = client.post("/api/v2/projects",
                    json={"name": "w2b项目" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _add_member(users_db, pid, uid) -> None:
    """本期无邀请接口（W4 邀请票），成员行直插 project_members（隔离库）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?, 'member', 'active', datetime('now'))", (pid, uid))
        conn.commit()
    finally:
        conn.close()


# ====== 越权：403/404/401 ======

def test_member_cannot_submit_review_or_cancel_others(auth_headers, users_db):
    """member 对他人项目记录：submit 403、review 403、PATCH CANCELLED 403；admin 全放行。

    【W3 有意行为变更】W2 原以他人**个人**任务断言 403/200；W3 归属三元判定
    （决策 #14/#15）后他人个人任务一律 404（含 admin，见 test_task_access.py），
    故本用例改在项目上下文断言原 403/400 语义面：项目 active 成员可见（gate
    放行），写/管理细分在 handler——member 对他人记录 → 403、admin → 200。"""
    member = _mk_user("w2bmem_")
    admin = _mk_user("w2badm_", role="admin")
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    _add_member(users_db, pid, member.id)
    tid = _create(client, auth_headers, project_id=pid)   # 创建者=项目 owner
    try:
        # submit=write：member 提交他人记录 → 403
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=member.headers)
        assert r.status_code == 403, r.text
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        # review=manage：member 出具 verdict → 403
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=member.headers)
        assert r.status_code == 403, r.text
        # 取消：member → 403；admin 他人记录 → 200
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "RETURNED"},
                         headers=member.headers)
        assert r.status_code == 403, r.text   # 非 CANCELLED 词先 403（仅 CANCELLED 闸门）
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=member.headers)
        assert r.status_code == 403, r.text   # 权限闸门
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=admin.headers)
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(admin.id)


def test_missing_task_404_authenticated(auth_headers):
    """带合法令牌访问不存在的任务：submit/review/PATCH/GET 一律 404（方案 7.1）。"""
    client = TestClient(_app_mod.app)
    for method, path, kwargs in (
        ("get", "/api/v2/analysis-tasks/w2b_no_such", {}),
        ("post", "/api/v2/analysis-tasks/w2b_no_such/submit", {}),
        ("post", "/api/v2/analysis-tasks/w2b_no_such/review", {"json": {"verdict": "pass"}}),
        ("post", "/api/v2/analysis-tasks/w2b_no_such/additional-data", {"json": {"x": 1}}),
        ("patch", "/api/v2/analysis-tasks/w2b_no_such/status", {"json": {"status": "CANCELLED"}}),
    ):
        r = getattr(client, method)(path, headers=auth_headers, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code, r.text)


def test_bad_or_ghost_tokens_401_on_state_actions(auth_headers):
    """伪造/篡改/过期/幽灵 uid 令牌在 submit/review/PATCH 上一律 401。"""
    am = _app_mod.authm
    tok = auth_headers["Authorization"].split(" ", 1)[1]
    body, sig = tok.rsplit(".", 1)
    forged = body + "." + ("0" if sig[0] != "0" else "1") + sig[1:]
    expired = am.make_token(1, "user", "x", ttl=timedelta(seconds=-10))
    ghost = am.make_token(99999999, "user", "ghost")
    bad_headerss = [
        {"Authorization": "Bearer not-a-token"},
        {"Authorization": "Bearer " + forged},
        {"Authorization": "Bearer " + expired},
        {"Authorization": "Bearer " + ghost},
    ]
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        for bh in bad_headerss:
            r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=bh)
            assert r.status_code == 401, (bh["Authorization"][:30], r.status_code)
            r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                            json={"verdict": "pass"}, headers=bh)
            assert r.status_code == 401
            r = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                             json={"status": "CANCELLED"}, headers=bh)
            assert r.status_code == 401
    finally:
        _cleanup(tid)


def test_anonymous_create_rejected_strict(auth_headers):
    """【W3 有意行为变更】W2 的「匿名创建 owner_uid=0、admin 可 submit」废止：
    V2_AUTH=strict（默认，决策 #9）下无 Authorization 头的 create → 401，
    owner_uid 一律令牌派生（决策 #13）；带非法令牌 → 401（防半认证状态）。
    未归属存量任务（owner_uid=0）的「admin 只读」语义由 test_task_access.py
    在 V2_AUTH=off 下构造后断言。"""
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": ["w2banon" + "0" * 56], "submitter_id": "anon"},
                    headers={})
    assert r.status_code == 401, r.text
    # create 带无效令牌 → 401（既不匿名也不放行）
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": ["w2bhalf"]},
                    headers={"Authorization": "Bearer not-a-token"})
    assert r.status_code == 401


# ====== 错误序 ======

def test_review_error_order_401_404_403_400_409(auth_headers, users_db):
    """review 错误序=401→404→403→400→409（逐级短路，与实现注释同序）。

    【W3 有意行为变更】403 档改在项目上下文（member 对他人个人任务已改 404）；
    r4/r5 由项目 owner（=创建者）触发，manage 细分见 project_auth.task_manage_ok。"""
    member = _mk_user("w2bord_")
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    _add_member(users_db, pid, member.id)
    tid = _create(client, auth_headers, project_id=pid)
    try:
        r1 = client.post(f"/api/v2/analysis-tasks/{tid}/review", json={"verdict": "pass"},
                         headers={})
        r2 = client.post("/api/v2/analysis-tasks/w2b_no_such/review",
                         json={"verdict": "pass"}, headers=auth_headers)
        r3 = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                         json={"verdict": "pass"}, headers=member.headers)   # 权限先于入参/状态
        r4 = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                         json={"verdict": "bogus"}, headers=auth_headers)    # 入参先于状态
        r5 = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                         json={"verdict": "pass"}, headers=auth_headers)     # 状态闸门
        assert [r1.status_code, r2.status_code, r3.status_code,
                r4.status_code, r5.status_code] == [401, 404, 403, 400, 409], \
            [r1.text, r2.text, r3.text, r4.text, r5.text]
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)


def test_submit_error_order_401_404_403_then_409(auth_headers, users_db):
    """submit 错误序=401→404→403→409(pass 锁)→409(源态)。

    【W3 有意行为变更】403 档（member 提交他人记录）改在项目上下文断言。"""
    member = _mk_user("w2bords_")
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    _add_member(users_db, pid, member.id)
    tid = _create(client, auth_headers, project_id=pid)
    tid_locked = _create(client, auth_headers, project_id=pid)
    tid_cancelled = _create(client, auth_headers, project_id=pid)
    try:
        r1 = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers={})
        r2 = client.post("/api/v2/analysis-tasks/w2b_no_such/submit", headers=auth_headers)
        r3 = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=member.headers)
        # pass 锁分支：走完一轮 pass 后再 submit → 409
        assert client.post(f"/api/v2/analysis-tasks/{tid_locked}/submit",
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/v2/analysis-tasks/{tid_locked}/review",
                           json={"verdict": "pass"}, headers=auth_headers).status_code == 200
        r4 = client.post(f"/api/v2/analysis-tasks/{tid_locked}/submit", headers=auth_headers)
        # 源态分支：CANCELLED（无 pass 留痕）→ 409
        _force_status(tid_cancelled, "CANCELLED")
        r5 = client.post(f"/api/v2/analysis-tasks/{tid_cancelled}/submit", headers=auth_headers)
        assert [r1.status_code, r2.status_code, r3.status_code,
                r4.status_code, r5.status_code] == [401, 404, 403, 409, 409], \
            [r1.text, r2.text, r3.text, r4.text, r5.text]
    finally:
        _cleanup(tid, tid_locked, tid_cancelled)
        _app_mod.authm.delete_user(member.id)


def test_patch_status_error_order_identity_first(auth_headers, users_db):
    """PATCH status 错误序=401→404→400→403(仅 CANCELLED)→403(权限)→409(终态)。
    认证前置（评审 #5/#23）：无令牌一律 401，不再出现「无令牌发 COMPLETED
    得 403（仅 CANCELLED 闸门先于身份）」的值面泄露；取值校验仍先于授权
    （r2：已认证非 owner 发非法值报 400 而非 403）。

    【W3 有意行为变更】r2/r5 的 member 面改在项目上下文（项目 active 成员对
    项目任务可见——gate 放行后才能命中「取值先于授权」的 400 档）。"""
    member = _mk_user("w2bordp_")
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    _add_member(users_db, pid, member.id)
    tid = _create(client, auth_headers, project_id=pid)
    try:
        r1 = client.patch("/api/v2/analysis-tasks/w2b_no_such/status",
                          json={"status": "CANCELLED"}, headers=auth_headers)
        # 取值先于授权：已认证 member 发非法值 → 400（不是 403/401）
        r2 = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                          json={"status": "FOO"}, headers=member.headers)
        # 认证前置：无令牌发白名单非 CANCELLED 值 → 401（原 403 值面泄露废止）
        r3 = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                          json={"status": "COMPLETED"}, headers={})
        r4 = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                          json={"status": "CANCELLED"}, headers={})          # 认证闸门 → 401
        r5 = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                          json={"status": "CANCELLED"}, headers=member.headers)  # 权限 → 403
        assert [r1.status_code, r2.status_code, r3.status_code,
                r4.status_code, r5.status_code] == [404, 400, 401, 401, 403], \
            [r1.text, r2.text, r3.text, r4.text, r5.text]
        # 终态闸门：owner 取消成功后再取消 → 409
        assert client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                            json={"status": "CANCELLED"}, headers=auth_headers).status_code == 200
        r6 = client.patch(f"/api/v2/analysis-tasks/{tid}/status",
                          json={"status": "CANCELLED"}, headers=auth_headers)
        assert r6.status_code == 409, r6.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)


# ====== 非法状态与入参 ======

def test_review_state_gate_covers_both_pending_states(auth_headers):
    """待审两态（PENDING_REVIEW / PENDING_PROFESSIONAL_REVIEW）均可 review；
    RETURNED 等非待审态 review → 409；RETURNED 可被取消（非终态）。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        _force_status(tid, "PENDING_PROFESSIONAL_REVIEW")
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "return", "reason": "补证据"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "RETURNED", r.text
        # RETURNED 非待审态 → 409
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 409, r.text
        # RETURNED 仍可 submit（不入锁）但此处只测状态闸门：先取消（非终态可取消）
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    finally:
        _cleanup(tid)


def test_review_payload_type_rejected(auth_headers):
    """review 入参非对象（list）/缺 body：必须被拒（不得 2xx/5xx，400 或 422）。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review", json=[1, 2], headers=auth_headers)
        assert r.status_code in (400, 422), r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review", headers=auth_headers)
        assert r.status_code in (400, 422), r.text
    finally:
        _cleanup(tid)


def test_create_rejects_bad_payload(auth_headers):
    """create 非法入参必须被拒（不得 2xx/5xx）：非对象 payload → 400/422，
    image_hashes 缺失/空/非列表 → 400。"""
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/analysis-tasks", json=[1, 2], headers=auth_headers)
    assert r.status_code in (400, 422), (r.status_code, r.text)
    for bad in (
        {"submitter_id": "x"},
        {"image_hashes": []},
        {"image_hashes": "notalist"},
    ):
        r = client.post("/api/v2/analysis-tasks", json=bad, headers=auth_headers)
        assert r.status_code == 400, (bad, r.status_code, r.text)


# ====== 并发写补强 ======

def test_concurrent_submit_and_review_no_tearing(auth_headers, users_db):
    """同任务 submit×5 + review×5 并发交叉：无 5xx（合法竞争结果 200/409）、
    JSON 可解析无撕裂、review_records 行 verdict 合法、轮次连续且未决行至多 1、
    最终 status 与留痕一致（评审 #13/#21）。

    断言边界说明：≥1 submit 200 是硬断言（首发必达：QUEUED 源态恒可发起）；
    review 成功数不设下限——5 次 review 全部 409 亦合法（可能全部打在非待审态），
    此处只锁「有成功的就落对行、状态与留痕不互相矛盾」。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    results: list = []

    def _submitter():
        try:
            tc = TestClient(_app_mod.app)
            for i in range(5):
                r = tc.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
                results.append(("s", i, r.status_code))
        except Exception as e:  # noqa: BLE001
            results.append(("s", "exc", repr(e)))

    def _reviewer():
        try:
            tc = TestClient(_app_mod.app)
            for i in range(5):
                r = tc.post(f"/api/v2/analysis-tasks/{tid}/review",
                            json={"verdict": "return", "reason": f"r{i}"},
                            headers=auth_headers)
                results.append(("r", i, r.status_code))
        except Exception as e:  # noqa: BLE001
            results.append(("r", "exc", repr(e)))

    threads = [threading.Thread(target=_submitter), threading.Thread(target=_reviewer)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert not any(isinstance(e[2], str) and e[2].startswith("exc") for e in results), results
    bad = [e for e in results if isinstance(e[2], int) and e[2] >= 500]
    assert not bad, bad
    codes = [e[2] for e in results if isinstance(e[2], int)]
    assert codes and set(codes) <= {200, 409}, codes
    submit_ok = [e for e in results if e[0] == "s" and e[2] == 200]
    assert len(submit_ok) >= 1, results   # 首发必达（评审 #13）：QUEUED 源态恒可发起

    task = json.loads(_task_file(tid).read_text(encoding="utf-8"))   # 无撕裂
    assert task["task_id"] == tid
    import sqlite3
    conn = sqlite3.connect(str(users_db))
    try:
        rows = conn.execute(
            "SELECT round, verdict FROM review_records WHERE task_id=? ORDER BY round",
            (tid,)).fetchall()
    finally:
        conn.close()
    assert rows, "并发后应有复核留痕"
    for rnd, verdict in rows:
        assert verdict in (None, "pass", "return"), (rnd, verdict)
    # 留痕结构不变量（评审 #21）：轮次连续 1..n、未决行至多一轮（submit 不叠未决）
    assert [rnd for rnd, _ in rows] == list(range(1, len(rows) + 1)), rows
    undecided = [r for r in rows if r[1] is None]
    assert len(undecided) <= 1, rows
    # status ↔ 留痕一致性（评审 #13）：最终状态与最新一轮结论不互相矛盾
    status = task["status"]
    if status == "RETURNED":
        assert not undecided and rows[-1][1] == "return", (status, rows)
    elif status == "COMPLETED":
        assert not undecided and rows[-1][1] == "pass", (status, rows)
    else:
        assert status == "PENDING_REVIEW" and len(undecided) == 1, (status, rows)
    _cleanup(tid)
