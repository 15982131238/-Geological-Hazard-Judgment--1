# -*- coding: utf-8 -*-
"""
12_tests/integration/test_w1_auth_boundaries.py - W1 鉴权边界与异常用例

覆盖工单要求的边界/异常面：
- 越权 403/404：非管理员进后台 403、跨用户历史访问/删除 404、缺记录 404
- 非法状态：重复注册/弱口令/待审-驳回-禁用登录拦截、最后管理员不可降级、
  不可删除自己、不存在用户操作、伪造/过期令牌 401、/api/v2 非法 status 400
- 并发写：多线程并发写历史（API 层）全部落隔离库，现网 users 库字节不变

测试用户经 auth_module API 自建自足（隔离库），所有 /api/v2 请求携带
Authorization: Bearer 头（conftest 的 auth_headers fixture 统一提供），
不调真实模型（上传/建任务为文件落地流程，无模型推理）。
"""
from __future__ import annotations

import io
import sys
import threading
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u

_s = _u.spec_from_file_location("app_w1b", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_w1b"] = app
_s.loader.exec_module(app)

from fastapi.testclient import TestClient

_client = None


@pytest.fixture(scope="module")
def c():
    global _client
    if _client is None:
        _client = TestClient(app.app)
    return _client


def _png_bytes() -> bytes:
    try:
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), (90, 100, 110)).save(buf, "JPEG")
        return buf.getvalue()
    except Exception:
        return bytes.fromhex("FFD8FFE000104A46494600010100000100" + "00" * 64 + "FFD9")


def _uid_of(username: str) -> int:
    rows = [u for u in app.authm.list_users(search=username) if u["username"] == username]
    assert rows, f"用户不存在: {username}"
    return rows[0]["id"]


def _mk_user(username: str, password: str) -> int:
    ok, msg = app.authm.register(username, password)
    assert ok, msg
    uid = _uid_of(username)
    assert app.authm.approve_user(uid, 0)
    return uid


def _hdr(client, username: str, password: str) -> dict:
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.json()["ok"] is True, r.text
    return {"Authorization": "Bearer " + r.json()["data"]["token"]}


@pytest.fixture()
def actors(c):
    """管理员 + 用户A + 用户B（已审批），teardown 清理。只动隔离库。"""
    sfx = uuid.uuid4().hex[:8]
    admin_un, a_un, b_un = f"w1badmin_{sfx}", f"w1buA_{sfx}", f"w1buB_{sfx}"
    admin_pw, a_pw, b_pw = "W1b-Admin#2026", "W1b-UserA#2026", "W1b-UserB#2026"
    admin_id = _mk_user(admin_un, admin_pw)
    ok, msg = app.authm.admin_update_user(admin_id, {"role": "admin"})
    assert ok, msg
    a_id = _mk_user(a_un, a_pw)
    b_id = _mk_user(b_un, b_pw)
    ns = SimpleNamespace(
        admin=_hdr(c, admin_un, admin_pw),
        a=_hdr(c, a_un, a_pw),
        b=_hdr(c, b_un, b_pw),
        admin_id=admin_id, a_id=a_id, b_id=b_id,
    )
    yield ns
    for uid in (admin_id, a_id, b_id):
        app.authm.delete_user(uid)


# ====== 越权 403/404 ======

def test_unauthenticated_requests_401(c):
    assert c.get("/history").status_code == 401
    assert c.delete("/history").status_code == 401
    assert c.get("/admin/users").status_code == 401
    assert c.get("/auth/me").status_code == 401


def test_non_admin_forbidden_403(c, actors):
    assert c.get("/admin/users", headers=actors.a).status_code == 403
    assert c.get("/admin/stats", headers=actors.a).status_code == 403
    assert c.post(f"/admin/users/{actors.b_id}/approve", headers=actors.a).status_code == 403
    assert c.delete(f"/admin/users/{actors.b_id}", headers=actors.a).status_code == 403


def test_cross_user_history_access_and_delete_404(c, actors):
    r = c.post("/history", headers=actors.a,
               json={"description": "A的记录", "result": {}})
    assert r.json()["ok"] is True
    hid = c.get("/history", headers=actors.a).json()["history"][0]["id"]
    # 越权读/删他人记录 → 404（不泄露存在性）
    assert c.get(f"/history/{hid}", headers=actors.b).status_code == 404
    assert c.delete(f"/history/{hid}", headers=actors.b).status_code == 404
    # 记录仍在
    ha = c.get("/history", headers=actors.a).json()["history"]
    assert len(ha) == 1 and ha[0]["id"] == hid
    # 本人可删
    assert c.delete(f"/history/{hid}", headers=actors.a).json()["ok"] is True


def test_missing_history_404(c, actors):
    assert c.get("/history/99999999", headers=actors.a).status_code == 404
    assert c.delete("/history/99999999", headers=actors.a).status_code == 404


def test_v2_missing_task_404_with_bearer(c, auth_headers):
    """/api/v2 不存在的任务统一 404（方案 7.1），带合法 Bearer 头。"""
    assert c.get("/api/v2/analysis-tasks/w1b_no_such_task", headers=auth_headers).status_code == 404
    assert c.post("/api/v2/analysis-tasks/w1b_no_such_task/review",
                  json={"decision": "approve"}, headers=auth_headers).status_code == 404


# ====== 非法状态 ======

def test_illegal_register_and_login_states(c, actors):
    sfx = uuid.uuid4().hex[:8]
    un = f"w1bpend_{sfx}"
    # 重复注册
    assert c.post("/auth/register", json={"username": un, "password": "pass12345"}).json()["ok"] is True
    dup = c.post("/auth/register", json={"username": un, "password": "pass12345"}).json()
    assert dup["ok"] is False and "已存在" in dup["message"]
    # 弱口令/短用户名
    weak = c.post("/auth/register", json={"username": f"w1bx_{sfx}", "password": "123"}).json()
    assert weak["ok"] is False
    short = c.post("/auth/register", json={"username": "x", "password": "pass12345"}).json()
    assert short["ok"] is False
    # 待审登录被拒
    pend = c.post("/auth/login", json={"username": un, "password": "pass12345"}).json()
    assert pend["ok"] is False and "审核" in pend["message"]
    # 审批后登录成功，驳回后再拒
    uid = _uid_of(un)
    assert c.post(f"/admin/users/{uid}/approve", headers=actors.admin).json()["ok"] is True
    assert c.post("/auth/login", json={"username": un, "password": "pass12345"}).json()["ok"] is True
    assert c.post(f"/admin/users/{uid}/reject", headers=actors.admin).status_code == 200
    rej = c.post("/auth/login", json={"username": un, "password": "pass12345"}).json()
    assert rej["ok"] is False
    # 禁用后登录被拒
    assert c.post(f"/admin/users/{uid}/enable", headers=actors.admin).status_code == 200
    assert c.post(f"/admin/users/{uid}/disable", headers=actors.admin).status_code == 200
    dis = c.post("/auth/login", json={"username": un, "password": "pass12345"}).json()
    assert dis["ok"] is False and "禁用" in dis["message"]
    # 错误口令
    bad = c.post("/auth/login", json={"username": un, "password": "wrong-pass-1"}).json()
    assert bad["ok"] is False
    # 自清理（只动隔离库）
    app.authm.delete_user(_uid_of(un))


def test_illegal_admin_state_transitions(c, actors):
    am = app.authm
    # 先把其余管理员临时降级，使 actors.admin 成为最后一个管理员（finally 恢复）
    others = [u["id"] for u in am.list_users()
              if u["role"] == "admin" and u["id"] != actors.admin_id]
    demoted: list = []
    try:
        for uid in others:
            ok, msg = am.admin_update_user(uid, {"role": "user"})
            assert ok, msg
            demoted.append(uid)
        r = c.put(f"/admin/users/{actors.admin_id}", headers=actors.admin,
                  json={"role": "user"})
        assert r.status_code == 400 and "管理员" in r.json()["message"]
    finally:
        for uid in demoted:
            am.admin_update_user(uid, {"role": "admin"})
    # 不可删除自己
    r = c.delete(f"/admin/users/{actors.admin_id}", headers=actors.admin)
    assert r.status_code == 400
    # 不存在用户的操作
    assert c.post("/admin/users/99999999/approve", headers=actors.admin).json()["ok"] is False
    assert c.post("/admin/users/99999999/reject", headers=actors.admin).json()["ok"] is False
    assert c.delete("/admin/users/99999999", headers=actors.admin).status_code == 400
    # 非法批量动作
    r = c.post("/admin/users/batch", headers=actors.admin,
               json={"ids": [actors.a_id], "action": "frobnicate"})
    assert r.status_code == 400


def test_forged_expired_or_ghost_token_401(c, actors):
    # 无签名/畸形令牌
    assert c.get("/auth/me", headers={"Authorization": "Bearer not-a-token"}).status_code == 401
    # 篡改签名
    tok = actors.a["Authorization"].split(" ", 1)[1]
    body, sig = tok.rsplit(".", 1)
    forged = body + "." + ("0" if sig[0] != "0" else "1") + sig[1:]
    assert c.get("/auth/me", headers={"Authorization": "Bearer " + forged}).status_code == 401
    # 篡改载荷
    assert c.get("/auth/me", headers={"Authorization": "Bearer " + sig + "." + sig}).status_code == 401
    # 过期令牌
    expired = app.authm.make_token(actors.a_id, "user", "w1b", ttl=timedelta(seconds=-10))
    assert c.get("/auth/me", headers={"Authorization": "Bearer " + expired}).status_code == 401
    # 不存在用户的令牌
    ghost = app.authm.make_token(99999999, "user", "ghost")
    assert c.get("/auth/me", headers={"Authorization": "Bearer " + ghost}).status_code == 401


def test_v2_illegal_status_400(c, auth_headers):
    """/api/v2 状态机非法值一律 400（大小写敏感、缺字段、未知值）。"""
    r = c.post("/api/v2/uploads",
               files=[("files", ("img.jpg", _png_bytes(), "image/jpeg"))],
               data={"submitter_id": "w1b"}, headers=auth_headers)
    h = r.json()["saved"][0]["image_hash"]
    r = c.post("/api/v2/analysis-tasks",
               json={"image_hashes": [h], "submitter_id": "w1b"}, headers=auth_headers)
    tid = r.json()["task_id"]
    for bad in ("FOO", "", "draft", "cancelled ", None):
        r = c.patch(f"/api/v2/analysis-tasks/{tid}/status",
                    json={"status": bad}, headers=auth_headers)
        assert r.status_code == 400, (bad, r.status_code, r.text)
    # 缺 status 字段
    r = c.patch(f"/api/v2/analysis-tasks/{tid}/status", json={}, headers=auth_headers)
    assert r.status_code == 400


# ====== 并发写 ======

def test_concurrent_history_writes_via_api(c, actors):
    """6 线程 × 5 条并发 POST /history：全部成功、总数正确、现网 users 库字节不变。"""
    import hashlib
    probe = _u.spec_from_file_location("auth_module_w1probe_b", str(ROOT / "13_backend" / "auth_module.py"))
    am_probe = _u.module_from_spec(probe)
    sys.modules["auth_module_w1probe_b"] = am_probe
    probe.loader.exec_module(am_probe)
    prod = Path(am_probe.USERS_DB)
    before = hashlib.sha256(prod.read_bytes()).hexdigest() if prod.exists() else None

    n_threads, per = 6, 5
    errs: list = []
    done: list = []
    appmod = app

    def worker(k: int):
        try:
            tc = TestClient(appmod.app)
            for i in range(per):
                r = tc.post("/history", headers=actors.a,
                            json={"description": f"cc-{k}-{i}", "result": {}})
                if r.status_code != 200 or not r.json().get("ok"):
                    errs.append((k, i, r.status_code, r.text))
                else:
                    done.append((k, i))
        except Exception as e:  # noqa: BLE001
            errs.append((k, repr(e)))

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)

    assert not errs, errs
    assert len(done) == n_threads * per
    hist = c.get("/history", headers=actors.a).json()["history"]
    assert len(hist) == n_threads * per, f"并发写历史条数不符: {len(hist)}"
    after = hashlib.sha256(prod.read_bytes()).hexdigest() if prod.exists() else None
    assert after == before, "并发写下现网 users 库字节发生变化"
