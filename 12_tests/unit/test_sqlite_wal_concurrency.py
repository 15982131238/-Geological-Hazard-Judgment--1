"""
12_tests/unit/test_sqlite_wal_concurrency.py - G1 数据层加固：SQLite WAL 并发与统一连接初始化验证

对应工单 G1 三条要求：
① 全部（边界内）sqlite3.connect 站点统一走带 PRAGMA journal_mode=WAL、
   busy_timeout=30000、synchronous=NORMAL 的连接初始化
   ——03_core/audit.py 三处直连收口到统一工厂 connect_wal（本文件验证其目标值
   落点）；13_backend/auth_module._conn / app_v2._audit 同口径（auth 侧由
   users.db 并发用例验证行为面）。
② 10 线程并发写临时库各 ≥50 条：断言 100% 成功、无 "database is locked"、
   耗时 <5s（审计库 + users.db 两侧各一组）。
③ 临时库（:memory:）与只读连接（URI mode=ro）兼容：WAL 不可用/不需切换时
   降级为 stderr 告警、连接照常可用，不因加固抛异常。

边界约束：仅 Python 标准库（threading/concurrent.futures/sqlite3），零新依赖；
与 test_audit.py 同款 importlib 装载（03_core 目录名以数字开头、非包）。
users.db 用例经独立装载的 auth_module 副本 + monkeypatch USERS_DB 指向 tmp_path，
conftest 的 sqlite3.connect 现网库重定向兜底继续生效——零写现网库。
"""
from __future__ import annotations

import os
import sys
import time
import concurrent.futures
from importlib import util as _u
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent

# 独立命名空间装载 03_core/audit.py（不与 app_v2 的 "audit_core"、
# test_audit.py 的 "c_a" 模块名冲突；门闩 _INIT_DONE 每副本独立）
_spec = _u.spec_from_file_location("audit_g1_wal", str(ROOT / "03_core" / "audit.py"))
audit = _u.module_from_spec(_spec)
sys.modules["audit_g1_wal"] = audit
_spec.loader.exec_module(audit)

THREADS = 10
WRITES_PER_THREAD = 50   # G1② 下限：各 ≥50 条


def _load_auth_module_copy(unique: str):
    """独立装载 auth_module 副本（模块级代码无副作用；_DDL_DONE/_INIT_DONE
    等门闩随副本独立，init_db 落点由 USERS_DB 决定）。"""
    spec = _u.spec_from_file_location(unique, str(ROOT / "13_backend" / "auth_module.py"))
    mod = _u.module_from_spec(spec)
    sys.modules[unique] = mod
    spec.loader.exec_module(mod)
    return mod


# ====== G1①：统一连接工厂的 PRAGMA 目标值落点 ======

def test_connect_wal_applies_target_pragmas(tmp_path):
    """新临时库经 connect_wal 初始化后：journal_mode=wal、busy_timeout=30000、
    synchronous=NORMAL（读回值 1=NORMAL）。"""
    db = tmp_path / "wal.db"
    conn = audit.connect_wal(db)
    try:
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 30000
        assert int(conn.execute("PRAGMA synchronous").fetchone()[0]) == 1  # 1=NORMAL
    finally:
        conn.close()
    # journal_mode 为持久化属性：换新连接仍在（落盘态，非仅连接级）
    conn2 = audit.connect_wal(db)
    try:
        assert str(conn2.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
    finally:
        conn2.close()


def test_connect_wal_memory_and_readonly_compat(tmp_path):
    """G1①「临时库/只读连接也要兼容」：:memory:（WAL 恒 memory，仅兼容不告警）
    与 URI mode=ro 只读连接均不抛异常、可正常读写各自语义内的操作。"""
    # :memory: 临时库
    mem = audit.connect_wal(":memory:")
    try:
        mem.execute("CREATE TABLE t(a INTEGER)")
        mem.execute("INSERT INTO t VALUES(1)")
        mem.commit()
        assert mem.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 1
    finally:
        mem.close()
    # 只读连接：先经 connect_wal 建库落数，再以 mode=ro 重开读
    db = tmp_path / "ro.db"
    w = audit.connect_wal(db)
    try:
        w.execute("CREATE TABLE t(a INTEGER)")
        w.execute("INSERT INTO t VALUES(7)")
        w.commit()
    finally:
        w.close()
    ro = audit.connect_wal(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        assert ro.execute("SELECT a FROM t").fetchall() == [(7,)]
    finally:
        ro.close()


def test_write_event_latch_skips_reinit_and_recovers_deleted_db(tmp_path, monkeypatch):
    """G1 缺口修复验证：write_event 经 _INIT_DONE 门闩后不再每次重复建表；
    库文件被删等异常态下门闩自动失效重建（防御兜底，不裸抛、不留死门闩）。"""
    db = tmp_path / "latch.db"
    calls = {"n": 0}
    real_init = audit.init_audit

    def counting_init(p):
        calls["n"] += 1
        real_init(p)

    monkeypatch.setattr(audit, "init_audit", counting_init)
    audit.write_event(db, "a", "t1", {"k": 1})
    audit.write_event(db, "a", "t2", {"k": 2})
    assert calls["n"] == 1, "第二次写入应复用门闩，不再重复 executescript 建表"

    os.remove(db)  # 模拟库文件丢失（干净关闭后 -wal/-shm 已回收，只剩主文件）
    eid3 = audit.write_event(db, "a", "t3", {"k": 3})
    events = audit.list_events(db)
    assert len(events) == 1 and events[0]["id"] == eid3
    assert events[0]["action"] == "a" and events[0]["target"] == "t3"


def test_list_events_latch_and_readback(tmp_path):
    """list_events 读路径同口径：门闩生效 + 返回结构（键集）与原实现一致。"""
    db = tmp_path / "list.db"
    eid = audit.write_event(db, "x", "y", {"k": 1}, actor="t", trace_file="f.json")
    rows = audit.list_events(db)
    assert len(rows) == 1
    assert rows[0] == {"id": eid, "ts": rows[0]["ts"], "actor": "t", "action": "x",
                       "target": "y", "payload": '{"k": 1}', "trace_file": "f.json"}
    rows_f = audit.list_events(db, action="x")
    assert len(rows_f) == 1
    assert audit.list_events(db, action="none") == []


# ====== G1②：10 线程并发写临时库各 ≥50 条（审计库侧） ======

def test_g1_concurrent_writes_10_threads_no_lock(tmp_path):
    """G1② 核心验收：10 线程并发写同一临时审计库各 50 条（经统一加固的
    write_event：WAL + busy_timeout=30000 + synchronous=NORMAL）——
    100% 成功、无 "database is locked"、总耗时 <5s；落库条数精确 500、
    库文件 journal_mode 落盘态为 wal。"""
    db = tmp_path / "conc_audit.db"
    errors: list = []

    def worker(tid: int) -> int:
        ok = 0
        for i in range(WRITES_PER_THREAD):
            try:
                eid = audit.write_event(db, "concurrent_write", f"t{tid}",
                                        {"tid": tid, "i": i}, actor=f"thread-{tid}")
                if not isinstance(eid, int) or eid <= 0:
                    raise AssertionError(f"bad lastrowid: {eid!r}")
                ok += 1
            except Exception as exc:  # noqa: BLE001 - 收集后统一断言，不静默
                errors.append(f"thread-{tid}#{i}: {exc!r}")
        return ok

    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=THREADS) as ex:
        results = list(ex.map(worker, range(THREADS)))
    elapsed = time.monotonic() - t0

    assert errors == [], f"并发写出现失败: {errors[:5]}"
    assert not any("database is locked" in e for e in errors), "不允许出现 database is locked"
    assert all(n == WRITES_PER_THREAD for n in results), f"100% 成功要求未达成: {results}"
    conn = audit.connect_wal(db)
    try:
        total = conn.execute(
            "SELECT COUNT(*) FROM audit_event WHERE action='concurrent_write'"
        ).fetchone()[0]
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    finally:
        conn.close()
    assert total == THREADS * WRITES_PER_THREAD
    assert mode == "wal"
    assert elapsed < 5.0, f"耗时 {elapsed:.2f}s 超出 5s 预算"


# ====== G1②（users.db 侧）：auth_module._conn 同口径承载并发写 ======

def test_g1_concurrent_usersdb_writes_auth_module(tmp_path, monkeypatch):
    """G1① 后端 users.db 侧验收：auth_module._conn（WAL/busy_timeout=30000/
    synchronous=NORMAL 同口径）承载 10 线程并发写临时库各 50 条——历史插入与
    登录打标更新混载，100% 成功、无 "database is locked"、耗时 <5s。"""
    am = _load_auth_module_copy("auth_module_g1_conc")
    users_db = tmp_path / "users.db"
    monkeypatch.setattr(am, "USERS_DB", users_db)
    am.init_db()
    ok, msg = am.register("g1_user", "g1-pass-2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search="g1_user") if u["username"] == "g1_user")
    errors: list = []

    def writer(tid: int) -> int:
        ok_n = 0
        for i in range(WRITES_PER_THREAD):
            try:
                if tid % 2 == 0:
                    am.add_history(uid, f"并发历史 tid={tid} i={i}", 1, "滑坡", "E2", "{}")
                else:
                    am.record_login(uid, ip="127.0.0.1")
                ok_n += 1
            except Exception as exc:  # noqa: BLE001 - 收集后统一断言，不静默
                errors.append(f"thread-{tid}#{i}: {exc!r}")
        return ok_n

    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=THREADS) as ex:
        results = list(ex.map(writer, range(THREADS)))
    elapsed = time.monotonic() - t0

    assert errors == [], f"并发写出现失败: {errors[:5]}"
    assert not any("database is locked" in e for e in errors), "不允许出现 database is locked"
    assert all(n == WRITES_PER_THREAD for n in results), f"100% 成功要求未达成: {results}"
    conn = am._conn()
    try:
        hist = conn.execute(
            "SELECT COUNT(*) FROM history WHERE user_id=?", (uid,)).fetchone()[0]
        logs = conn.execute(
            "SELECT COUNT(*) FROM login_logs WHERE user_id=?", (uid,)).fetchone()[0]
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    finally:
        conn.close()
    assert hist == (THREADS // 2) * WRITES_PER_THREAD
    assert logs == (THREADS - THREADS // 2) * WRITES_PER_THREAD
    assert mode == "wal"
    assert elapsed < 5.0, f"耗时 {elapsed:.2f}s 超出 5s 预算"
