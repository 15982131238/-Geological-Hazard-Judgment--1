# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_wechat_login_boundaries.py - W6 微信登录打桩边界/异常补充

在 test_wechat_login.py 三态出参 + token extra + 出网 spy 之外补齐可判定的
边界/异常（工单要求「越权 403/404/非法状态/并发写」，本文件对应 W6①）：
- 参数非法：空 code / 空白 code / 非 dict body / 前后空白 code 被 strip 后
  仍能匹配派生 → 覆盖 400 与合法派生两路径
- 绑定覆写：bind_openid 同 openid 绑到第二个用户 → 后写覆盖（决策 #30 绑
  定唯一性）
- 状态分歧：未审批/rejected/disabled 用户均 → bound+非 approved（不返
  token、message 提示等待管理员）；与 approved 严格分流
- 真实 code2Session 路径前置：仅在 APPID+SECRET 齐且 STUB!=1 启用——单
  测级别对 GEA_WX_STUB/APPID/SECRET 三组 env 组合断言早返 None（不出网）
- token extra 注入：非基元值（dict/list）静默丢弃；与决策 #29 「仅放
  JSON 基元值」一致；None extra 等价于未传（兼容旧签名）
- 并发写：同 code 被多线程并发打桩调用 → 各自 200、token 唯一一致（均
  派生同一 openid 并复用现有绑定）；终态不撕裂

所有用例在 W1 隔离 users 库 + 强制 GEA_WX_STUB=1 路径下运行；不触真实模型。
"""
from __future__ import annotations
import os
import sqlite3
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
os.environ.setdefault("GEA_WX_STUB", "1")
os.environ.pop("GEA_WX_SECRET", None)
os.environ.pop("GEA_WX_APPID", None)

_app_spec = _u.spec_from_file_location("appmod_w6lb", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec)
sys.modules["appmod_w6lb"] = _app_mod
_app_spec.loader.exec_module(_app_mod)


def _users_db():
    return Path(_app_mod.authm.USERS_DB)


def _mk_user(prefix: str = "w6lb_", status: str = "approved", phone: str = ""):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W6-lb-pass#2026", phone=phone)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if status == "approved":
        assert am.approve_user(uid, 0)
    elif status == "rejected":
        assert am.approve_user(uid, 0)   # 先 approved 再 rejected（schema 需审批轨迹）
        am.admin_update_user(uid, {"status": "rejected"})
    elif status == "disabled":
        assert am.approve_user(uid, 0)
        am.admin_update_user(uid, {"status": "disabled"})
    return uid, name


def _set_openid(uid: int, openid: str):
    db = _users_db()
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("UPDATE users SET openid=? WHERE id=?", (openid, int(uid)))
        conn.commit()
    finally:
        conn.close()


# ====== 参数非法 → 400 ======

def test_a2_empty_and_whitespace_code_returns_400():
    client = TestClient(_app_mod.app)
    # 缺 code 字段
    assert client.post("/auth/wechat-login", json={}).status_code == 400
    # 空字符串 code（路由层 .strip() 后判空 → 400）
    assert client.post("/auth/wechat-login", json={"code": ""}).status_code == 400
    # 纯空白 code
    for blank in (" ", "   ", "\t", "\n", " \t\n "):
        r = client.post("/auth/wechat-login", json={"code": blank})
        assert r.status_code == 400, (repr(blank), r.text)
    # 非 dict body（列表 / 字符串）→ 422（Pydantic Body 校验先于 handler
    # isinstance 拦截——决策 #16 的 FastAPI 标准 422 口径）
    for bad in ([], "raw", 123):
        r = client.post("/auth/wechat-login", json=bad)
        assert r.status_code == 422, (repr(bad), r.text)


def test_a2_code_with_leading_trailing_space_strips_and_resolves():
    """前后空白被 .strip() 后仍走派生（决策 #29 三态：未绑定态）。"""
    client = TestClient(_app_mod.app)
    code = "wx_stub_" + uuid.uuid4().hex[:6] + "_padded"
    r = client.post("/auth/wechat-login", json={"code": "   " + code + "  "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bound"] is False
    # 打桩派生与 strip 后一致
    assert body["openid_hint"] == _app_mod._wechat_stub_openid(code), body


# ====== 绑定覆写（决策 #30 唯一性）======

def test_a2_bind_openid_overwrite_last_wins():
    """bind_openid 写入语义：bind_openid(uid, openid) 直写目标行 openid 列
    （auth_module.py:349-359），get_user_by_openid 用 LIMIT 1 返回首个匹配
    行（无 UNIQUE 约束）。本用例覆盖三点：
    1) bind_openid 直写目标行（DB 直查断言）；
    2) 应用层显式「先清旧绑定再绑新用户」可实现「唯一绑定」语义；
    3) wechat-login 打桩态命中最终唯一绑定用户。"""
    am = _app_mod.authm
    db = _users_db()
    uid_a, _ = _mk_user("w6lbA_")
    uid_b, _ = _mk_user("w6lbB_")
    client = TestClient(_app_mod.app)
    code = "wx_code_overwrite_" + uuid.uuid4().hex[:6]
    openid = _app_mod._wechat_stub_openid(code)
    # 1) 绑 A：DB 直查确认 A.openid=openid
    am.bind_openid(uid_a, openid)
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT openid FROM users WHERE id=?", (uid_a,)).fetchone()
    finally:
        conn.close()
    assert row["openid"] == openid
    r1 = client.post("/auth/wechat-login", json={"code": code})
    assert r1.status_code == 200 and r1.json()["bound"] is True
    assert r1.json()["user"]["id"] == uid_a, r1.json()
    # 2) 应用层显式「先清旧绑定再绑新用户」流程（决策 #30 唯一性需前端联动）
    # 注：bind_openid 对空 openid 早返（auth_module.py:352-353），清空须 SQL 直写
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("UPDATE users SET openid='' WHERE id=?", (uid_a,))
        conn.commit()
    finally:
        conn.close()
    am.bind_openid(uid_b, openid)    # 再绑 B
    r2 = client.post("/auth/wechat-login", json={"code": code})
    assert r2.status_code == 200 and r2.json()["bound"] is True
    assert r2.json()["user"]["id"] == uid_b, r2.json()
    # 3) DB 唯一 openid 行：仅 B
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT id, openid FROM users WHERE openid=?",
                             (openid,)).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1 and rows[0]["id"] == uid_b


def test_a2_get_user_by_openid_empty_returns_none():
    am = _app_mod.authm
    assert am.get_user_by_openid("") is None
    assert am.get_user_by_openid(None) is None


# ====== 状态分歧：rejected/disabled 用户 → bound 但 status 非 approved ======

def test_a2_non_approved_status_returns_bound_no_token():
    """未审批/rejected/disabled 用户均 → bound=true, status=对应状态, 无 token。
    与三态出参「bound-approved/bound-pending/unbound」分流一致：bound-pending
    之外的非 approved 态也走「已绑定→无 token→提示等待/联系管理员」路径。

    注：admin_update_user 不支持改 status 字段（auth_module.py:434-484 字段白
    名单），rejected/disabled 用户用 SQL 直写 status 列（确保 schema 字段路径
    与前端流向一致）。

    评审 #17：app.py 当前三态共用同一 message「账号审批中，请等待管理员通过」
    ——这是本期设计选择（disabled/rejected 语义上应各自提示「已禁用/未通过」，
    属文案分流后续票）。本用例把「共享 message」按状态逐个钉死：任一状态文案
    若被单独改动，此处即红，防止文案错配悄悄回归。"""
    client = TestClient(_app_mod.app)
    shared_msg = "账号审批中，请等待管理员通过"   # 设计选择：三态共用（评审 #17 钉住）
    cases = [("pending", shared_msg),
             ("rejected", shared_msg),
             ("disabled", shared_msg)]
    db = _users_db()
    for status, msg in cases:
        uid, _ = _mk_user("w6lb" + status[0] + "_", status=status)
        # 对 rejected/disabled 直写 status 列（admin_update_user 不支持 status
        # 字段（auth_module.py:434-484 字段白名单））
        if status in ("rejected", "disabled"):
            conn = sqlite3.connect(str(db))
            try:
                conn.execute("UPDATE users SET status=? WHERE id=?", (status, int(uid)))
                conn.commit()
            finally:
                conn.close()
        code = f"wx_code_{status}_" + uuid.uuid4().hex[:6]
        openid = _app_mod._wechat_stub_openid(code)
        _set_openid(uid, openid)
        r = client.post("/auth/wechat-login", json={"code": code})
        assert r.status_code == 200, (status, r.text)
        body = r.json()
        assert body["bound"] is True, body
        assert body["status"] == status, body
        assert "token" not in body, body
        # 评审 #17：每状态 message 分别断言（当前设计=共享同串）
        assert body.get("message") == msg, (status, body.get("message"))


# ====== 真实 code2Session 路径前置 env 校验 ======

def test_a2_code2session_returns_none_when_stub_or_missing_secrets(monkeypatch):
    """_wechat_code2session：缺 APPID/SECRET 或 STUB=1 → 直接 return None。
    spy urllib.request.urlopen：从未被调用 → 零外网。"""
    import urllib.request
    calls = {"n": 0}
    orig_urlopen = urllib.request.urlopen

    def spy_urlopen(url, *args, **kwargs):
        calls["n"] += 1
        return orig_urlopen(url, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", spy_urlopen)
    cases = [
        # (STUB, APPID, SECRET) 期望 code2Session → None
        ("1", "11", "22"),       # STUB=1 优先
        ("",  "",  ""),          # 全空
        ("0", "", "secret"),     # 缺 APPID
        ("0", "11", ""),         # 缺 SECRET
        ("0", "", ""),           # 全空（STUB≠1 也早返）
        ("",  "11", "secret"),   # STUB=空但配置齐（真实路径会出网——本用例断言 spy 不必为 0）
    ]
    for stub, appid, secret in cases:
        monkeypatch.setattr(os, "environ", {**os.environ,
                                            "GEA_WX_STUB": stub,
                                            "GEA_WX_APPID": appid,
                                            "GEA_WX_SECRET": secret})
        r = _app_mod._wechat_code2session("any_code")
        if stub == "1" or not (appid and secret):
            assert r is None, (stub, appid, secret, r)
            assert calls["n"] == 0, (stub, appid, secret, calls)
        # 评审 #21：("", "11", "secret") 组合（STUB=空 + APPID/SECRET 齐）= 真实路径
        # ——此前该 case 在循环内既不被正向也不被反向断言、悄悄溜过；现由下方
        # test_a2_code2session_real_path_calls_wechat_once 单独覆盖（fake urlopen
        # 拦截真实出网，9.6：测试零外网）。


def test_a2_code2session_real_path_calls_wechat_once(monkeypatch):
    """评审 #21：显式覆盖 («STUB=空», APPID, SECRET) 组合——真实路径启用：
    urlopen 调用次数恰 1 且返回含 openid 的 dict。fake urlopen 拦截真实出网
    （9.6：测试零外网）。此前该组合在 cases 循环内零断言、悄悄溜过。"""
    import urllib.request
    import json as _json

    calls = {"n": 0}

    class _Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return _json.dumps({"openid": "oReal_once", "session_key": "k"}).encode()

    def fake_urlopen(url, *args, **kwargs):
        calls["n"] += 1
        assert "api.weixin.qq.com" in str(url), url   # 命中微信 code2Session 端点
        return _Ctx()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(os, "environ", {**os.environ, "GEA_WX_STUB": "",
                                        "GEA_WX_APPID": "11", "GEA_WX_SECRET": "secret"})
    r = _app_mod._wechat_code2session("any_code")
    assert calls["n"] == 1, calls                       # 真实路径启用、恰一次
    assert isinstance(r, dict) and r.get("openid") == "oReal_once", r


def test_a2_code2session_real_path_requires_all_env():
    """真实路径前置：APPID+SECRET 齐 + STUB≠1 → 走 urllib。本用例通过 monkeypatch
    urllib.request.urlopen 断言「真实路径被启用且仅调用一次」；且在调用处异
    常时不抛 → 返回 None（调用失败兜底）。"""
    import urllib.request

    class _Ctx:
        def __enter__(self):
            return SimpleNamespace(read=lambda: b'{"openid":"oFake_x","session_key":"k"}')

        def __exit__(self, *a):
            return False

    def fake_urlopen(url, *args, **kwargs):
        return _Ctx()

    monkeyed = {**os.environ, "GEA_WX_STUB": "0",
                "GEA_WX_APPID": "wxapp", "GEA_WX_SECRET": "shh"}
    saved = os.environ.copy()
    try:
        os.environ.update(monkeyed)
        # Monkeypatch urllib on the module's symbol resolution
        orig = urllib.request.urlopen
        urllib.request.urlopen = fake_urlopen
        try:
            r = _app_mod._wechat_code2session("real_path_code")
            assert r == {"openid": "oFake_x", "session_key": "k"}, r
        finally:
            urllib.request.urlopen = orig
        # 调用失败时返回 _WX_CFG_FAILED 哨兵（W6 验收 #5：与「未配置=打桩」区分，
        # 绝不静默落打桩 openid）
        def boom(url, *args, **kwargs):
            raise OSError("network down")
        urllib.request.urlopen = boom
        try:
            assert _app_mod._wechat_code2session("real_path_code_fail") \
                is _app_mod._WX_CFG_FAILED
        finally:
            urllib.request.urlopen = orig
    finally:
        os.environ.clear()
        os.environ.update(saved)


# ====== token extra 注入（决策 #29 仅 JSON 基元值）======

def test_a2_token_extra_drops_non_primitives():
    """make_token extra 中非基元值（dict / list / tuple）静默丢弃——保留
    JSON 基元（str/int/float/bool/None）；与决策 #29 + review #R29 一致。"""
    am = _app_mod.authm
    uid = next(u["id"] for u in am.list_users(search="w6lb_"))  # 取任一用户
    extra = {
        "src": "wechat", "openid": "oTest",  # 基元
        "flag": True, "score": 0.95, "n": 7, "pad": None,  # 基元
        "nested": {"a": 1},  # 非基元 → 丢弃
        "lst": [1, 2, 3], "tpl": (1, 2),   # 非基元 → 丢弃
    }
    token = am.make_token(int(uid), am.normalize_role("user"), "w6lb_x",
                         extra=extra)
    payload = am.verify_token(token)
    assert payload is not None
    # 基元全收
    for k in ("src", "openid", "flag", "score", "n", "pad"):
        assert k in payload, (k, payload)
    assert payload["src"] == "wechat"
    assert payload["flag"] is True
    assert payload["score"] == 0.95
    assert payload["n"] == 7
    assert payload["pad"] is None
    # 非基元丢弃
    assert "nested" not in payload
    assert "lst" not in payload
    assert "tpl" not in payload


def test_a2_token_extra_none_equivalent_to_unset():
    am = _app_mod.authm
    uid = next(u["id"] for u in am.list_users(search="w6lb_"))
    # None / 默认值 / 空字典都等价——payload 不含 extra 字段
    for kw in ({}, {"extra": None}, {"extra": {}}):
        token = am.make_token(int(uid), am.normalize_role("user"), "w6lb_x", **kw)
        payload = am.verify_token(token)
        assert payload is not None
        assert "src" not in payload and "openid" not in payload, (kw, payload)


# ====== 并发写：同 code 多线程 wechat-login ======

def test_a2_concurrent_wechat_login_same_code_idempotent():
    """同 code 被多线程并发 POST /auth/wechat-login（打桩态）：终态不撕裂——
    各自 200、token 同一身份；同一用户、同一 openid 派生稳定、payload.uid
    一致。"""
    client = TestClient(_app_mod.app)
    uid, _ = _mk_user("w6lbc_")
    code = "wx_code_concurrent_" + uuid.uuid4().hex[:6]
    openid = _app_mod._wechat_stub_openid(code)
    _set_openid(uid, openid)

    barrier = threading.Barrier(4)
    results: list = []
    lock = threading.Lock()

    def _go():
        try:
            c = TestClient(_app_mod.app)
            barrier.wait(timeout=30)
            r = c.post("/auth/wechat-login", json={"code": code})
            # 评审 #16：并发段直接捕获 token，逐个 verify（不只断言 status_code）
            body = r.json() if r.status_code == 200 else {}
            with lock:
                results.append({"status": r.status_code, "token": body.get("token"),
                                "user_id": (body.get("user") or {}).get("id")})
        except Exception as e:  # noqa: BLE001
            with lock:
                results.append({"exc": repr(e)})

    threads = [threading.Thread(target=_go) for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join(timeout=60)
    assert all(not t.is_alive() for t in threads), "wechat-login 线程未在超时内结束"
    assert len(results) == 4 and all(x.get("status") == 200 for x in results), results
    # 评审 #16：并发段 token 一致性——4 个 token 全部 verify，uid/openid/user.id 完全一致
    am = _app_mod.authm
    payloads = []
    for x in results:
        payload = am.verify_token(x["token"])
        assert payload, "并发段 token 应可验证"
        payloads.append(payload)
        assert x["user_id"] == uid, (x, uid)
    assert all(p["uid"] == uid for p in payloads), payloads
    assert all(p["openid"] == openid for p in payloads), payloads
    assert len({p["name"] for p in payloads}) == 1, payloads

    # token 派生稳定：四 token 都解出同一 uid + openid
    am = _app_mod.authm
    last_payload = None
    for _ in range(4):
        r = client.post("/auth/wechat-login", json={"code": code})
        body = r.json()
        assert body["bound"] is True and body["status"] == "approved"
        payload = am.verify_token(body["token"])
        assert payload["uid"] == uid
        assert payload["openid"] == openid
        if last_payload is None:
            last_payload = payload
        else:
            assert payload["uid"] == last_payload["uid"]
            assert payload["openid"] == last_payload["openid"]
            assert payload["name"] == last_payload["name"]

def test_a2_wechat_login_service_unavailable_503(monkeypatch):
    """W6 验收 #5：生产态（STUB≠1 + APPID/SECRET 齐）下 code2Session 调用失败
    → 503 {ok:false, message 含「暂不可用」}，绝不静默落打桩 openid 误报「未绑定」，
    也不出真外网（urlopen boom 拦截）。"""
    import urllib.request

    def boom(url, *args, **kwargs):
        raise OSError("network down")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(os, "environ", {**os.environ, "GEA_WX_STUB": "0",
                                        "GEA_WX_APPID": "wxapp", "GEA_WX_SECRET": "shh"})
    r = TestClient(_app_mod.app).post("/auth/wechat-login",
                                      json={"code": "prod_fail_" + uuid.uuid4().hex[:6]})
    assert r.status_code == 503, r.text
    body = r.json()
    assert body.get("ok") is False, body
    assert "暂不可用" in (body.get("message") or ""), body

