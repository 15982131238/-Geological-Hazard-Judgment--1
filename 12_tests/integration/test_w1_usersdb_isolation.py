# -*- coding: utf-8 -*-
"""
12_tests/integration/test_w1_usersdb_isolation.py - W1 A1：users 库隔离的行为验证

- 全流程（注册/登录/历史/用量/删除）与并发写下，现网 users 库字节不变（sha256 一致）
- 兜底层：sqlite3.connect 指向现网库的连接被改指隔离库（app.py:2292-2296 每次
  exec 重建 auth_module 实例的场景由该层兜住），写落点核验在隔离库
- auth_module.USERS_DB 属性被 conftest 的 users_db 夹具 monkeypatch 到隔离库
- 非现网路径不被重定向（边界）

现网库路径不写死字面量：由独立装载的 auth_module 副本导出（auth_module.py:23）。
"""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import threading
import uuid
from pathlib import Path
from importlib import util as _u

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_PW = "W1-Iso-pass#2026"


def _load_probe_auth(name: str):
    """独立装载一份 auth_module（与 app.py:2292-2296 同款机制），
    其 USERS_DB 仍为现网库常量——用于验证兜底重定向。"""
    spec = _u.spec_from_file_location(name, str(ROOT / "13_backend" / "auth_module.py"))
    mod = _u.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _sha256(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def _norm(p) -> str:
    return str(p).replace("\\", "/").lower()


def _isolated_auth():
    am = sys.modules.get("auth_module")
    assert am is not None, "conftest 应已装载 auth_module"
    return am


def _uid_of(am, username: str) -> int:
    rows = [u for u in am.list_users(search=username) if u["username"] == username]
    assert rows, f"用户不存在: {username}"
    return rows[0]["id"]


def _count_in(db_path, username: str) -> int:
    con = sqlite3.connect(str(db_path))
    try:
        return con.execute(
            "SELECT COUNT(*) FROM users WHERE username=?", (username,)).fetchone()[0]
    finally:
        con.close()


def test_a1_full_api_flow_leaves_prod_users_db_untouched(users_db):
    """A1：注册→审批→登录→写历史→删用户 全程现网库 sha256 不变，数据落隔离库。"""
    probe = _load_probe_auth("auth_module_w1probe_flow")
    prod = Path(probe.USERS_DB)
    before = _sha256(prod)

    am = _isolated_auth()
    uname = "w1iso_" + uuid.uuid4().hex[:10]
    ok, msg = am.register(uname, _PW)
    assert ok, msg
    uid = _uid_of(am, uname)
    assert am.approve_user(uid, 0)
    ok, msg, data = am.login(uname, _PW)
    assert ok and data and data["token"], msg
    am.add_history(uid, "隔离验证", 1, "崩塌", "E2", "{}")
    am.touch_usage(uid)

    # 落点核验：写进了隔离库，现网库无此用户
    assert _count_in(users_db, uname) == 1
    assert _sha256(prod) == before, "现网 users 库在 API 全流程后字节发生变化"

    assert am.delete_user(uid)
    assert _count_in(users_db, uname) == 0
    assert _sha256(prod) == before, "现网 users 库在删除后字节发生变化"


def test_a1_sqlite_connect_redirects_prod_path_to_isolated(users_db):
    """A1 兜底层：指向现网库的 sqlite3.connect 被改指隔离库，写落点在隔离库。"""
    probe = _load_probe_auth("auth_module_w1probe_redir")
    prod = Path(probe.USERS_DB)
    before = _sha256(prod)

    con = sqlite3.connect(str(prod))
    rows = con.execute("PRAGMA database_list").fetchall()
    files = {_norm(r[2]) for r in rows}
    assert any(_norm(users_db) == f for f in files), (
        f"连接未被重定向到隔离库: database_list={files}")
    con.execute("CREATE TABLE IF NOT EXISTS w1_redir_probe(x TEXT)")
    con.execute("INSERT INTO w1_redir_probe VALUES('redir')")
    con.commit()
    con.close()

    # 写落点：隔离库可见；现网库字节不变
    con2 = sqlite3.connect(str(users_db))
    got = con2.execute("SELECT x FROM w1_redir_probe").fetchall()
    con2.execute("DROP TABLE w1_redir_probe")
    con2.commit()
    con2.close()
    assert got == [("redir",)]
    assert _sha256(prod) == before, "兜底连接写到了现网 users 库"


def test_a1_redirect_ignores_other_paths(users_db, tmp_path):
    """A1 边界：非现网库路径（含同名 users.db 的其他目录）不被重定向。"""
    other = tmp_path / "users.db"
    con = sqlite3.connect(str(other))
    f = con.execute("PRAGMA database_list").fetchall()[0][2]
    con.close()
    assert _norm(f) == _norm(other), f"非现网路径被误重定向: {f}"

    probe = _load_probe_auth("auth_module_w1probe_otherdir")
    prod_name = Path(probe.USERS_DB).name
    decoy = tmp_path / "decoy" / prod_name
    decoy.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(decoy))
    f = con.execute("PRAGMA database_list").fetchall()[0][2]
    con.close()
    assert _norm(f) == _norm(decoy), f"同名不同目录的库被误重定向: {f}"


def test_a1_users_db_fixture_patches_auth_module_attr(users_db):
    """A1：夹具把 auth_module.USERS_DB 指向隔离库；独立副本保留现网常量供比对。"""
    probe = _load_probe_auth("auth_module_w1probe_attr")
    am = _isolated_auth()
    assert Path(am.USERS_DB) == Path(users_db), "auth_module.USERS_DB 未被夹具隔离"
    assert Path(users_db) != Path(probe.USERS_DB), "隔离库不应等于现网库路径"
    assert Path(users_db).parent != Path(probe.USERS_DB).parent


def test_a1_fresh_auth_module_exec_cannot_touch_prod(users_db):
    """A1 兜底场景（app.py:2292-2296）：新 exec 的 auth_module 实例 init_db+注册
    亦被重定向，现网库字节不变。"""
    probe = _load_probe_auth("auth_module_w1probe_fresh")
    prod = Path(probe.USERS_DB)
    before = _sha256(prod)

    probe.init_db()
    uname = "w1fresh_" + uuid.uuid4().hex[:10]
    ok, msg = probe.register(uname, _PW)
    assert ok, msg

    assert _sha256(prod) == before, "fresh auth_module 实例写到了现网 users 库"
    assert _count_in(users_db, uname) == 1, "写入应落在隔离库"


def test_a1_concurrent_register_and_history_writes(users_db):
    """A1 并发写：8 线程并发注册 + 并发写历史（WAL + busy_timeout 加固路径），
    全部落隔离库、无锁库异常、现网库字节不变。"""
    probe = _load_probe_auth("auth_module_w1probe_conc")
    prod = Path(probe.USERS_DB)
    before = _sha256(prod)

    n_threads, per = 8, 2
    names: list = []
    errs: list = []

    def worker():
        try:
            for _ in range(per):
                un = "w1cc_" + uuid.uuid4().hex[:10]
                ok, msg = probe.register(un, _PW)
                if not ok:
                    errs.append(f"register {un}: {msg}")
                else:
                    names.append(un)
        except Exception as e:  # noqa: BLE001
            errs.append(repr(e))

    threads = [threading.Thread(target=worker) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)

    assert not errs, errs
    assert len(names) == n_threads * per
    con = sqlite3.connect(str(users_db))
    found = {r[0] for r in con.execute("SELECT username FROM users").fetchall()}
    con.close()
    assert set(names) <= found, "并发注册用户缺失于隔离库"

    # 并发写历史
    uname = names[0]
    uid = _uid_of(probe, uname)
    h_errs: list = []

    def h_worker(k: int):
        try:
            for i in range(5):
                probe.add_history(uid, f"cc-{k}-{i}", 1, "崩塌", "E2", "{}")
        except Exception as e:  # noqa: BLE001
            h_errs.append(repr(e))

    h_threads = [threading.Thread(target=h_worker, args=(k,)) for k in range(n_threads)]
    for t in h_threads:
        t.start()
    for t in h_threads:
        t.join(timeout=120)

    assert not h_errs, h_errs
    hist = probe.list_history(uid)
    assert len(hist) == n_threads * 5, f"并发写历史条数不符: {len(hist)}"
    assert _sha256(prod) == before, "并发写下现网 users 库字节发生变化"

    for n in names:
        probe.delete_user(_uid_of(probe, n))
