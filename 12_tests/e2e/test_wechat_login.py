# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_wechat_login.py - W6 微信小程序登录（打桩，三态出参）

覆盖工单 W6①：
- A2 登录打桩：GEA_WX_STUB=1 下 wechat-login 不出网；三态出参各一用例
  （bound-approved / bound-pending / unbound）；
- make_token(extra={'src':'wechat'}) 签发的 token 经 verify_token 解出 extra；
- 9.6：密钥不入 git + 缺 GEA_WX_SECRET 时默认走打桩，零外网请求。

真实模型密钥调用：无（纯接口层 + W1 隔离 users 库）。
"""
from __future__ import annotations
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
# 工单 W6 评审 #16：强制打桩路径——缺 GEA_WX_SECRET 即默认走打桩（9.6）
os.environ.setdefault("GEA_WX_STUB", "1")
os.environ.pop("GEA_WX_SECRET", None)
os.environ.pop("GEA_WX_APPID", None)

_app_spec = _u.spec_from_file_location("appmod_w6login", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w6login"] = _app_mod
_app_spec.loader.exec_module(_app_mod)


def _users_db():
    return Path(_app_mod.authm.USERS_DB)


def _mk_user(prefix: str = "w6l_", approve: bool = True, phone: str = ""):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W6-login-pass#2026", phone=phone)
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    if approve:
        assert am.approve_user(uid, 0)
    return uid, name


def _set_openid(uid: int, openid: str):
    db = _users_db()
    import sqlite3
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("UPDATE users SET openid=? WHERE id=?", (openid, int(uid)))
        conn.commit()
    finally:
        conn.close()


# ====== A2 三态出参 ======

def test_a2_bound_approved_returns_token_with_extra():
    """已绑定且审批通过：bound=true, status=approved, token 带 extra src=wechat，
    且登录写库 login_channel='wechat'（评审 #4 决策 #29）。"""
    client = TestClient(_app_mod.app)
    uid, _ = _mk_user(approve=True)
    code = "wx_code_approved_" + uuid.uuid4().hex[:6]
    stub_openid = _app_mod._wechat_stub_openid(code)
    _set_openid(uid, stub_openid)

    r = client.post("/auth/wechat-login", json={"code": code})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bound"] is True
    assert body["status"] == "approved"
    assert "token" in body and body["token"]
    # verify_token 解出 extra + 基础四字段（评审 #21 token 完整性）
    payload = _app_mod.authm.verify_token(body["token"])
    assert payload, "verify_token 应返回 payload"
    assert payload.get("src") == "wechat", payload
    assert payload.get("openid") == stub_openid, payload
    assert payload.get("uid") == uid, payload
    assert payload.get("role") in ("user", "admin"), payload
    assert payload.get("name"), payload
    assert payload.get("exp", 0) > int(__import__("time").time()), payload
    # 评审 #4：登录后 users.login_channel='wechat'
    import sqlite3 as _sq
    conn = _sq.connect(str(_users_db())); cur = conn.execute(
        "SELECT login_channel FROM users WHERE id=?", (uid,))
    ch = cur.fetchone()[0]
    conn.close()
    assert ch == "wechat", ch


def test_a2_bound_pending_no_token_message_set():
    """已绑定但审批中：bound=true, status=pending, 无 token。"""
    client = TestClient(_app_mod.app)
    uid, _ = _mk_user(approve=False)   # 未审批 → pending
    code = "wx_code_pending_" + uuid.uuid4().hex[:6]
    stub_openid = _app_mod._wechat_stub_openid(code)
    _set_openid(uid, stub_openid)

    r = client.post("/auth/wechat-login", json={"code": code})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bound"] is True
    assert body["status"] == "pending"
    assert "token" not in body
    assert "message" in body and body["message"]
    # 评审 #4：pending 路径不写 login_channel（仅 approved 路径写）
    import sqlite3 as _sq
    conn = _sq.connect(str(_users_db())); cur = conn.execute(
        "SELECT login_channel FROM users WHERE id=?", (uid,))
    ch = cur.fetchone()[0]
    conn.close()
    assert ch == "", ch


def test_a2_unbound_no_match_returns_binded_false_with_stub_hint():
    """评审 #3：打桩态返回 openid_hint 便于前端绑定流；真实态禁带 openid_hint
    （防攻击者借绑定尝试窥探真实 openid）。"""
    client = TestClient(_app_mod.app)
    code = "wx_code_unbound_" + uuid.uuid4().hex[:6]    # 无用户绑此 openid
    # 缺省打桩环境（本文件顶部已 pop WX_SECRET + set STUB=1）
    r = client.post("/auth/wechat-login", json={"code": code})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bound"] is False
    assert "token" not in body
    assert body.get("openid_hint") == _app_mod._wechat_stub_openid(code), body


def test_a2_real_session_unbound_does_not_leak_openid(monkeypatch):
    """评审 #3：即使真实 code2Session 返回 openid，未绑定场景下也不应回传
    openid_hint 给客户端——仅 stub 门卫才能回。"""
    # 强制「真实路径」：置 GEA_WX_STUB=0；spy code2Session 返回带 openid 的 sess
    monkeypatch.setenv("GEA_WX_STUB", "0")
    fake_openid = "real_openid_" + uuid.uuid4().hex[:6]

    def fake_sess(code):
        return {"openid": fake_openid, "session_key": "x"}
    monkeypatch.setattr(_app_mod, "_wechat_code2session", fake_sess)

    client = TestClient(_app_mod.app)
    code = "real_path_unbound_" + uuid.uuid4().hex[:6]
    r = client.post("/auth/wechat-login", json={"code": code})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bound"] is False
    # 评审 #3：真实路径不返 openid_hint（防攻击者借该字段窥探真实 openid）
    assert "openid_hint" not in body, body
    # 还原
    monkeypatch.undo()


def test_a2_code_required_returns_consistent_shape():
    """评审 #11：缺 code → 400 且返回 JSONResponse 与仓库契约一致（ok/message）。"""
    client = TestClient(_app_mod.app)
    r = client.post("/auth/wechat-login", json={})
    assert r.status_code == 400, r.text
    body = r.json()
    assert "ok" in body and body["ok"] is False
    assert "message" in body and "code" in str(body["message"]).lower()


def test_a2_token_signature_tamper_returns_none():
    """评审 #21：token 签名被改 → verify_token 必须返 None，不接受。"""
    uid, _ = _mk_user(approve=True)
    code = "wx_code_tamper_" + uuid.uuid4().hex[:6]
    stub_openid = _app_mod._wechat_stub_openid(code)
    _set_openid(uid, stub_openid)

    body = TestClient(_app_mod.app).post(
        "/auth/wechat-login", json={"code": code}).json()
    tok = body["token"]
    # 把签名首字符换成另一个 hex 字符（保证必与原 token 不同）
    # 【W4 附带修正】原实现 `("a" if sig[-1] != "a" else "b") + sig[1:]` 用 sig[-1]
    # 作判据却替换 sig[0]：当 sig[0]=='a' 且 sig[-1]!='a' 时「篡改后」与原 token
    # **完全相同**，verify_token 正常返回 payload → 断言假红（实测 400 次采样命中 20
    # 次 ≈5%）。该 flaky 非 W4 引入（本工单未触碰签名/验签）；断言不变，只修篡改构造。
    body_part, sig = tok.rsplit(".", 1)
    flipped = "b" if sig[0] != "b" else "c"
    tampered = body_part + "." + flipped + sig[1:]
    assert _app_mod.authm.verify_token(tampered) is None, "签名被改应返 None"


def test_a2_stub_env_forces_early_return_and_zero_outbound(monkeypatch):
    """评审 #15（原 test_a2_stub_does_not_hit_network）：
    改名 + 加 urllib urlopen spy 抓真零外网。GEA_WX_STUB=1 时 _wechat_code2session
    早返 None（不出网），urlopen 调用次数==0。"""
    import urllib.request as _urlr

    outbound = {"n": 0}
    orig_urlopen = _urlr.urlopen

    def spy_urlopen(url, *a, **kw):
        outbound["n"] += 1
        return orig_urlopen(url, *a, **kw)
    monkeypatch.setattr(_urlr, "urlopen", spy_urlopen)

    code = "wx_stub_no_net_" + uuid.uuid4().hex[:6]
    r = TestClient(_app_mod.app).post("/auth/wechat-login", json={"code": code})
    assert r.status_code == 200, r.text
    # 关键断言：早返 None → urlopen 调用次数==0（评审 #15 真正抓外网）
    assert outbound["n"] == 0, outbound
    # GEA_WX_STUB=1 在本文件顶部已 setdefault
    assert _app_mod.os.environ.get("GEA_WX_STUB") == "1"