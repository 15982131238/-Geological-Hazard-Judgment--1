"""
audit.py - 审计接口（SQLite + 追踪文件）
- init_audit(db_path)
- write_event(db_path, action, target, payload, actor, trace_file)
- list_events(db_path, action, limit)
- write_trace_file(traces_dir, event_id, payload)
- connect_wal(db_path, ...)  统一加固连接工厂（G1 数据层加固）

G1 加固口径（仅标准库，零新依赖）：
- 全部 sqlite3.connect 站点统一经 connect_wal：timeout=30.0 +
  PRAGMA busy_timeout=30000（先设，后续 PRAGMA 遇锁可等待而非立即报错）+
  journal_mode=WAL（读写不互斥；返回值回读校验）+ synchronous=NORMAL；
- PRAGMA 失败/降级不再静默（原 except pass）：stderr 告警后返回仍可用的连接，
  :memory: 临时库与只读连接（URI mode=ro 等）兼容——WAL 不可用时仅告警不抛；
- 连接在 finally 中显式关闭（Python sqlite3 的 with 只提交事务、不关连接）；
- init_audit 结果按库路径做进程内门闩（_INIT_DONE，同 auth_module._DDL_DONE
  口径），write_event/list_events 热路径不再每次重复 executescript 建表；
  门闩失效（如库文件被删）时自动重建兜底，见 _ensure_init 与两处
  no-such-table 重试。
"""
from __future__ import annotations
import json
import os
import sqlite3
import sys
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

# G1 目标值（与 13_backend/auth_module._conn、app_v2._audit、app._open_db 同口径）
CONNECT_TIMEOUT = 30.0        # sqlite3.connect timeout（秒）
BUSY_TIMEOUT_MS = 30000       # PRAGMA busy_timeout（毫秒）
_MEMORY_DB = ":memory:"       # 内存库无法启用 WAL（journal_mode 恒 memory），仅兼容不告警


def _warn(msg: str) -> None:
    """连接加固告警唯一出口（stderr；对齐 app.py _open_db 的 'db pragma warn' 先例）：
    PRAGMA 失败/降级必须留信号，严禁静默吞错。"""
    print(f"audit pragma warn: {msg}", file=sys.stderr, flush=True)


def connect_wal(db_path, *, timeout: float = CONNECT_TIMEOUT,
                row_factory=None, **connect_kwargs) -> sqlite3.Connection:
    """统一加固连接工厂（G1①）：所有 sqlite3.connect 站点共用同一初始化。

    - timeout=30.0（Python 默认 5.0s 不满足 30s 忙等待口径）；
    - busy_timeout=30000 先设：journal_mode 切换遇锁时在内核重试而非立即失败；
    - journal_mode=WAL 并回读结果——降级（网络盘/文件被占等）留 stderr 告警；
    - synchronous=NORMAL（WAL 下兼顾持久性与吞吐）；
    - 失败兜底：任何 PRAGMA 异常都只告警、连接照常返回（只读连接/:memory:
      临时库等 WAL 不可用场景保持兼容，不因加固把连接弄坏）；
    - row_factory / uri 等其余 connect 参数原样透传 sqlite3.connect。
    """
    conn = sqlite3.connect(str(db_path), timeout=timeout, **connect_kwargs)
    if row_factory is not None:
        conn.row_factory = row_factory
    try:
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS};")
        mode_row = conn.execute("PRAGMA journal_mode=WAL;").fetchone()
        conn.execute("PRAGMA synchronous=NORMAL;")
        mode = str(mode_row[0]).lower() if mode_row else ""
        if mode != "wal" and str(db_path) != _MEMORY_DB:
            _warn(f"journal_mode={mode or 'unknown'} != wal (db={db_path})")
    except Exception as exc:  # noqa: BLE001 - 加固失败不阻断建连，但必须留告警信号
        _warn(f"pragma setup failed (connection still usable): {exc!r} (db={db_path})")
    return conn


_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT,
    action TEXT NOT NULL,
    target TEXT,
    payload TEXT,
    trace_file TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_event(action);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_event(ts);
"""

_INSERT_SQL = (
    "INSERT INTO audit_event(ts, actor, action, target, payload, trace_file)"
    " VALUES(?, ?, ?, ?, ?, ?)"
)

# 进程内建表门闩（键=归一化库路径）：write_event/list_events 热路径不再每次
# executescript。并发下最坏重复建表一次（CREATE IF NOT EXISTS 幂等），无正确性影响。
_INIT_DONE: set = set()


def _init_key(db_path) -> str:
    try:
        return os.path.normcase(str(Path(db_path).resolve()))
    except OSError:
        return os.path.normcase(str(db_path))


def _ensure_init(db_path) -> None:
    """门闩命中则跳过建表；未命中（首次/新库路径）走 init_audit 并登记。"""
    key = _init_key(db_path)
    if key in _INIT_DONE:
        return
    init_audit(db_path)


def init_audit(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect_wal(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()
    _INIT_DONE.add(_init_key(db_path))


def _reinit_after_missing_table(db_path) -> None:
    """门闩失效兜底（库文件被删/换盘等）：作废门闩并重建表。"""
    _INIT_DONE.discard(_init_key(db_path))
    init_audit(db_path)


def write_event(db_path: Path, action: str, target: str,
                payload: Optional[Dict[str, Any]] = None,
                actor: str = "system",
                trace_file: Optional[str] = None) -> int:
    _ensure_init(db_path)
    ts = datetime.now(tz=timezone.utc).isoformat()
    row = (ts, actor, action, target,
           json.dumps(payload or {}, ensure_ascii=False), trace_file)
    conn = connect_wal(db_path)
    try:
        try:
            cur = conn.execute(_INSERT_SQL, row)
            conn.commit()
            return cur.lastrowid
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                raise
            conn.close()
            conn = None
            _reinit_after_missing_table(db_path)
            conn = connect_wal(db_path)
            cur = conn.execute(_INSERT_SQL, row)
            conn.commit()
            return cur.lastrowid
    finally:
        if conn is not None:
            conn.close()


def _select_events(conn: sqlite3.Connection, action: Optional[str],
                   limit: int) -> List[tuple]:
    if action:
        return conn.execute(
            "SELECT id, ts, actor, action, target, payload, trace_file FROM audit_event WHERE action=? ORDER BY id DESC LIMIT ?",
            (action, limit),
        ).fetchall()
    return conn.execute(
        "SELECT id, ts, actor, action, target, payload, trace_file FROM audit_event ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()


def list_events(db_path: Path, action: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    _ensure_init(db_path)
    conn = connect_wal(db_path)
    try:
        try:
            rows = _select_events(conn, action, limit)
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                raise
            conn.close()
            conn = None
            _reinit_after_missing_table(db_path)
            conn = connect_wal(db_path)
            rows = _select_events(conn, action, limit)
    finally:
        if conn is not None:
            conn.close()
    return [
        {"id": r[0], "ts": r[1], "actor": r[2], "action": r[3], "target": r[4],
         "payload": r[5], "trace_file": r[6]}
        for r in rows
    ]


def write_trace_file(traces_dir: Path, event_id: int, payload: Dict[str, Any]) -> Path:
    """写追踪文件（如果 payload 较大也保留原始证据）"""
    traces_dir.mkdir(parents=True, exist_ok=True)
    path = traces_dir / f"event_{event_id:08d}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
