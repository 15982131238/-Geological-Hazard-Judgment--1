# -*- coding: utf-8 -*-
"""
12_tests/professional/test_w5_migration_boundaries.py - W5 双源迁移边界补充

在 test_migration.py 五大用例（双跑主流程 + mapping.json + 决策 #14 + 6.5
摘要列 + verdict 映射）之外补齐可判定的边界/异常（工单要求「越权 404/非法
状态/并发写」；迁移无认证面，焦点是错误码/参数/幂等的边界）：
- A3 --dry-run 只统计不落库（脚本 help 原文「不建表、不落库、不改写 JSON、
  不留底」）：tmp db 上跑 → 报告 dry_run true，project_tasks/review_records
  行数=0，task JSON 字节未变，无 snapshot_dir 创建；report["errors"] 为空。
- A3 不可读 JSON → errors[] 记录 + rc=1（main 函数「return 1 if errors」，
  app_v2 主面 500 端点不在迁移职责内）：旁证合法文件仍被处理（部分成功
  语义），rc=1 表示需运维介入。
- A3 mapping 值非整数 uid → SystemExit（_load_mapping:74-76 raise
  SystemExit「mapping 值必须是整数 uid」），避免静默走 0 兜底；bool（True
  是 int 的子类，故显式排除）同样拒绝。
- A4 终态 FAILED 原样保留且原 failure 文本不被覆盖（_plan_rewrite 仅在
  status 非终态时改写；failure 仅在缺省时填默认，故已有文本不被替换）；
  非终态 QUEUED 带既有 failure → 状态归 FAILED 但 failure 文本不变；
  status 缺省/空字符串按非终态归一。
- A5 reviewer_uid 数字映射：reviewed_by 为合法整数字符串且 uid 存在 →
  reviewer_uid=该值；不存在 → 0；缺 reviewed_by → 0；reviewed_at 字段
  透传原值；原 comments/edits/added_questions 全文入 comment（防误触定
  稿锁的同时保留审计信息）。
- A6 快照仅对改写任务：一份改写 + 一份终态无变化 → 快照数=1；二次跑零
  新增快照（端到端已在 test_migration 覆盖，此处单测小样本）。
W1 隔离：跑迁移前后比对 auth_module.USERS_DB 常量对应的 sha256 不变。
"""
from __future__ import annotations
import hashlib
import json
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u

_am_spec = _u.spec_from_file_location("authmod_w5mb", str(ROOT / "13_backend" / "auth_module.py"))
_am = _u.module_from_spec(_am_spec)
sys.modules["authmod_w5mb"] = _am
_am_spec.loader.exec_module(_am)

_mig_spec = _u.spec_from_file_location("migrate_w5b", str(ROOT / "16_scripts" / "migrate_v2_tasks.py"))
_mig = _u.module_from_spec(_mig_spec)
sys.modules["migrate_w5b"] = _mig
_mig_spec.loader.exec_module(_mig)

REAL_USERS_DB = Path(_am.USERS_DB)
NORMALIZE_FAILURE = "历史数据未完成（迁移归一）"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _sql(db: Path, sql: str, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _fresh_users_db(tmp_path, monkeypatch):
    db = tmp_path / "users.db"
    monkeypatch.setattr(_am, "USERS_DB", db)
    _am.init_db()
    return db


def _run(tasks_dir, review_dir, db, mapping_path, backup_root, out_name, *,
         extra_args=None):
    out = tasks_dir.parent / out_name
    argv = [
        "--tasks-dir", str(tasks_dir),
        "--review-dir", str(review_dir),
        "--users-db", str(db),
        "--mapping", str(mapping_path),
        "--backup-root", str(backup_root),
        "--out", str(out),
    ]
    if extra_args:
        argv += list(extra_args)
    rc = _mig.main(argv)
    return rc, json.loads(out.read_text(encoding="utf-8"))


def _write_task(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ====== A3：--dry-run 只统计不落库 ======

def test_a3_dry_run_writes_nothing(tmp_path, monkeypatch):
    real_sha_before = _sha(REAL_USERS_DB)   # W1：跑测试不动现网库
    db = _fresh_users_db(tmp_path, monkeypatch)
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({}), encoding="utf-8")
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True)
    review_dir.mkdir(parents=True)
    # 1 份非终态 + 1 份终态：dry-run 也应给出 normalization/degraded 计数
    non_terminal = {
        "task_id": "ts_w5dr000000001", "status": "QUEUED", "stage": "uploading",
        "created_at": "2026-08-14T15:27:16+0800",
        "updated_at": "2026-08-14T15:27:16+0800",
        "submitter_id": "x", "image_hashes": [],
        "metadata": {}, "failure": None,
        "professional_report": {   # 新 schema 但应被「_is_old_schema_report」排除 → 非 degraded
            "summary": "", "hazard_type": {}, "risk_assessment": {},
            "cost_assessment": {},
        },
    }
    terminal = {
        "task_id": "ts_w5dr000000002", "status": "COMPLETED", "stage": "uploaded",
        "created_at": "2026-08-14T15:27:16+0800",
        "updated_at": "2026-08-14T15:27:16+0800",
        "submitter_id": "x", "image_hashes": [], "metadata": {}, "failure": None,
    }
    non_path = tasks_dir / f"{non_terminal['task_id']}.json"
    term_path = tasks_dir / f"{terminal['task_id']}.json"
    _write_task(non_path, non_terminal)
    _write_task(term_path, terminal)
    (review_dir / "ts_w5dr000000001.review.json").write_text(
        json.dumps({"verdict": "return", "reviewed_by": "expert1"},
                   ensure_ascii=False, indent=2),
        encoding="utf-8")
    orig_non = non_path.read_bytes()
    orig_term = term_path.read_bytes()

    rc, rep = _run(tasks_dir, review_dir, db, mapping_path,
                   tmp_path / "trash", "rep.json", extra_args=["--dry-run"])
    assert rc == 0, rep
    assert rep["dry_run"] is True
    # 计数应当被报告（含 normalized_failed=1），但 db 写入=0、文件未改、无快照
    assert rep["tasks"]["inserted"] == 0
    assert rep["tasks"]["scanned"] == 2
    assert rep["tasks"]["rewritten"] == 1     # 非终态有 changes → 改写计划触发
    assert rep["tasks"]["snapshots"] == 1     # 同上计数
    assert rep["tasks"]["snapshot_dir"] is None   # dry-run 不创建
    assert rep["tasks"]["status_final"] == {"FAILED": 1, "COMPLETED": 1}
    # 0 行：--dry-run 不落库（即使 init_db 已建表）
    assert _sql(db, "SELECT COUNT(*) AS n FROM project_tasks")[0]["n"] == 0
    assert _sql(db, "SELECT COUNT(*) AS n FROM review_records")[0]["n"] == 0
    # 文件字节不变
    assert non_path.read_bytes() == orig_non
    assert term_path.read_bytes() == orig_term
    assert _sha(REAL_USERS_DB) == real_sha_before


# ====== A3：unreadable JSON → errors + rc=1 ======

def test_a3_unreadable_json_recorded_in_errors_rc1(tmp_path, monkeypatch):
    real_sha_before = _sha(REAL_USERS_DB)
    db = _fresh_users_db(tmp_path, monkeypatch)
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({}), encoding="utf-8")
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True)
    review_dir.mkdir(parents=True)
    bad = tasks_dir / "ts_w5bad000000001.json"
    bad.write_text("{ this is not valid JSON", encoding="utf-8")
    good = tasks_dir / "ts_w5good000000001.json"
    _write_task(good, {"task_id": "ts_w5good000000001", "status": "COMPLETED",
                       "stage": "uploaded", "created_at": "2026-08-14T15:27:16+0800",
                       "updated_at": "2026-08-14T15:27:16+0800",
                       "submitter_id": "x", "image_hashes": [], "metadata": {},
                       "failure": None})
    rc, rep = _run(tasks_dir, review_dir, db, mapping_path,
                   tmp_path / "trash", "rep.json")
    assert rc == 1, rep
    assert rep["tasks"]["inserted"] == 1   # 旁证：合法文件仍被处理
    assert any(e["file"] == "ts_w5bad000000001.json" and e["stage"] == "tasks"
               for e in rep["errors"]), rep["errors"]
    assert _sha(REAL_USERS_DB) == real_sha_before


# ====== A3：mapping 值非整数 → SystemExit ======

def test_a3_mapping_value_must_be_int(tmp_path):
    cases = [
        {"tester": "1"},     # 字符串（数字字面量也拒）
        {"tester": True},   # bool（int 子类但显式排除：migrate_v2_tasks.py:74）
        {"tester": None},
        {"tester": 1.5},
    ]
    for raw in cases:
        path = tmp_path / f"map_{uuid.uuid4().hex[:6]}.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        with pytest.raises(SystemExit) as ei:
            _mig._load_mapping(path)
        assert "mapping 值必须是整数" in str(ei.value), (raw, ei.value)


def test_a3_mapping_meta_keys_ignored(tmp_path):
    """_meta 键（前缀下划线）不参与映射，只随 _load_mapping meta 透传。
    评审 #17：uid==0 被 loader 拒绝（决策 #14 失败兜底专用值不可作合法映射），
    故用合法非零 uid 验证「_meta 透传 + 不进 mapping」语义。"""
    path = tmp_path / "m.json"
    path.write_text(json.dumps({
        "tester": 12, "_meta": {"degraded_count": 13}, "_note": "ok"
    }), encoding="utf-8")
    mapping, meta = _mig._load_mapping(path)
    assert mapping == {"tester": 12}
    assert meta == {"_meta": {"degraded_count": 13}, "_note": "ok"}


# ====== A4：终态保留 + failure 不覆盖 + 缺省 status 归一 ======

def test_a4_terminal_preserves_failure_and_empty_status_normalized(tmp_path, monkeypatch):
    real_sha_before = _sha(REAL_USERS_DB)
    db = _fresh_users_db(tmp_path, monkeypatch)
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({}), encoding="utf-8")
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True)
    review_dir.mkdir(parents=True)
    cases = {
        "ts_w5t1000000001": {"status": "FAILED", "failure": "原始失败原因",
                             "expected_rewrite": False, "expected_failure": "原始失败原因",
                             "expected_status": "FAILED"},
        "ts_w5t2000000001": {"status": "QUEUED", "failure": "既有 failure 文本",
                             "expected_rewrite": True, "expected_failure": "既有 failure 文本",
                             "expected_status": "FAILED"},
        "ts_w5t3000000001": {"status": "", "failure": None,
                             "expected_rewrite": True, "expected_failure": NORMALIZE_FAILURE,
                             "expected_status": "FAILED"},
        "ts_w5t4000000001": {"status": "CANCELLED", "failure": None,
                             "expected_rewrite": False, "expected_failure": None,
                             "expected_status": "CANCELLED"},
        # 评审 #13：补 COMPLETED 终态用例——与 FAILED/CANCELLED 对齐原样保留（最常见终态
        # 但此前用例矩阵未覆盖；A3-A6 双跑主流程 149 份 fixture 全是非终态+APPROVED，
        # 未含 COMPLETED，按评审补齐边界）。
        "ts_w5t5000000001": {"status": "COMPLETED", "failure": None,
                             "expected_rewrite": False, "expected_failure": None,
                             "expected_status": "COMPLETED"},
    }
    for tid, meta in cases.items():
        _write_task(tasks_dir / f"{tid}.json",
                    {"task_id": tid, "status": meta["status"],
                     "stage": "uploaded",
                     "created_at": "2026-08-14T15:27:16+0800",
                     "updated_at": "2026-08-14T15:27:16+0800",
                     "submitter_id": "x", "image_hashes": [], "metadata": {},
                     "failure": meta["failure"]})
    rc, rep = _run(tasks_dir, review_dir, db, mapping_path,
                   tmp_path / "trash", "rep.json")
    assert rc == 0, rep
    assert rep["tasks"]["inserted"] == 5   # 评审 #13：补 COMPLETED 用例后从 4 → 5
    # 改写计划：仅非终态（QUEUED + 空状态）触发 changes；终态 FAILED/CANCELLED/COMPLETED 无 changes
    assert rep["tasks"]["rewritten"] == 2 == rep["tasks"]["snapshots"]
    rows = {r["task_id"]: r for r in _sql(db, "SELECT * FROM project_tasks")}
    for tid, meta in cases.items():
        j = json.loads((tasks_dir / f"{tid}.json").read_text(encoding="utf-8"))
        if meta["expected_rewrite"]:
            assert j["status"] == "FAILED", (tid, j)
            assert j["failure"] == meta["expected_failure"], (tid, j)
        else:
            # 终态 FAILED/CANCELLED：原文件原样保留（_plan_rewrite 无 changes）
            assert j["status"] == meta["expected_status"], (tid, j)
            assert j["failure"] == meta["failure"], (tid, j)
        # 索引行 status 由最终 status（changes 后）回填
        assert rows[tid]["status"] == meta["expected_status"], (tid, rows[tid])
    assert _sha(REAL_USERS_DB) == real_sha_before


# ====== A5：reviewer 数字映射 + reviewed_at 透传 + comments 原文入 comment ======

def test_a5_reviewer_numeric_uid_resolution_and_comment_payload(tmp_path, monkeypatch):
    real_sha_before = _sha(REAL_USERS_DB)
    db = _fresh_users_db(tmp_path, monkeypatch)
    # 在临时库建一个真实 uid=2（映射目标）
    _am.register("w5r_uid2_" + uuid.uuid4().hex[:5], "W5-mig-pass#2026")
    uid2 = next(u["id"] for u in _am.list_users(search="w5r_")
                if u["username"].startswith("w5r_uid2_"))
    _am.approve_user(uid2, 0)
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({}), encoding="utf-8")
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True)
    review_dir.mkdir(parents=True)
    cases = [
        ("ts_w5rn1000000001", str(uid2), "2026-08-14T15:27:16+0800",   # 数字且存在
         uid2, "return", ["ok"], {"foo": "bar"}, ["q1"]),
        ("ts_w5rn2000000001", "999999", "2026-08-15T10:00:00+0800",    # 数字不存在
         0, "pass", ["x"], {}, []),
        ("ts_w5rn3000000001", "expert1", "",                            # 非数字
         0, None, [], {}, []),
    ]
    for tid, reviewed_by, reviewed_at, _exp_uid, verdict, comments, edits, aq in cases:
        _write_task(tasks_dir / f"{tid}.json",
                    {"task_id": tid, "status": "COMPLETED",
                     "stage": "uploaded",
                     "created_at": "2026-08-14T15:27:16+0800",
                     "updated_at": "2026-08-14T15:27:16+0800",
                     "submitter_id": "x", "image_hashes": [], "metadata": {},
                     "failure": None})
        (review_dir / f"{tid}.review.json").write_text(json.dumps({
            "verdict": verdict, "reviewed_by": reviewed_by,
            "reviewed_at": reviewed_at,
            "comments": comments, "edits": edits, "added_questions": aq,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    rc, rep = _run(tasks_dir, review_dir, db, mapping_path,
                   tmp_path / "trash", "rep.json")
    assert rc == 0, rep
    rows = {r["task_id"]: r for r in _sql(db, "SELECT * FROM review_records")}
    assert rep["reviews"]["inserted"] == 3
    # verdict pass 命中仅 ts_w5rn2000000001（"pass"），其余置空
    assert rep["reviews"]["verdict_pass_rows"] == 1
    # reviewer_uid 数字映射：ts_w5rn1 → uid2；ts_w5rn2/ts_w5rn3 → 0
    assert rows["ts_w5rn1000000001"]["reviewer_uid"] == uid2
    assert rows["ts_w5rn1000000001"]["verdict"] is None
    assert "原 verdict=return" in rows["ts_w5rn1000000001"]["comment"]
    # comments/edits/added_questions 全部入 comment
    assert "原 comments=" in rows["ts_w5rn1000000001"]["comment"]
    assert "原 edits=" in rows["ts_w5rn1000000001"]["comment"]
    assert "原 added_questions=" in rows["ts_w5rn1000000001"]["comment"]
    # verdict=='pass' 落原 verdict=pass 但未走 pass 透传？原 verdict=='pass' → 映射 'pass'
    assert rows["ts_w5rn2000000001"]["verdict"] == "pass"
    assert rows["ts_w5rn2000000001"]["reviewer_uid"] == 0
    # 非数字 reviewed_by → reviewer_uid=0
    assert rows["ts_w5rn3000000001"]["reviewer_uid"] == 0
    assert rows["ts_w5rn3000000001"]["verdict"] is None
    # reviewed_at 透传：缺省时落空字符串 ""
    assert rows["ts_w5rn1000000001"]["reviewed_at"] == "2026-08-14T15:27:16+0800"
    assert rows["ts_w5rn3000000001"]["reviewed_at"] == ""
    assert _sha(REAL_USERS_DB) == real_sha_before


# ====== A6：快照仅对改写任务 ======

def test_a6_snapshot_only_for_rewritten_files(tmp_path, monkeypatch):
    real_sha_before = _sha(REAL_USERS_DB)
    db = _fresh_users_db(tmp_path, monkeypatch)
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({}), encoding="utf-8")
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True)
    review_dir.mkdir(parents=True)
    # 一份改写（QUEUED → FAILED）+ 一份终态（COMPLETED 不改）
    rewrite = tasks_dir / "ts_w5writ000000001.json"
    terminal = tasks_dir / "ts_w5term000000001.json"
    _write_task(rewrite, {"task_id": "ts_w5writ000000001", "status": "QUEUED",
                          "stage": "uploading",
                          "created_at": "2026-08-14T15:27:16+0800",
                          "updated_at": "2026-08-14T15:27:16+0800",
                          "submitter_id": "x", "image_hashes": [], "metadata": {},
                          "failure": None})
    _write_task(terminal, {"task_id": "ts_w5term000000001", "status": "COMPLETED",
                          "stage": "uploaded",
                          "created_at": "2026-08-14T15:27:16+0800",
                          "updated_at": "2026-08-14T15:27:16+0800",
                          "submitter_id": "x", "image_hashes": [], "metadata": {},
                          "failure": None})
    orig_term_bytes = terminal.read_bytes()

    rc, rep = _run(tasks_dir, review_dir, db, mapping_path,
                   tmp_path / "trash", "rep.json")
    assert rc == 0, rep
    snap_dir = Path(rep["tasks"]["snapshot_dir"])
    assert rep["tasks"]["rewritten"] == 1 == rep["tasks"]["snapshots"]
    # 仅被改写文件进入快照
    snap_files = {p.name for p in snap_dir.glob("*.json")}
    assert snap_files == {"ts_w5writ000000001.json"}, snap_files
    # 终态文件未被快照、字节不变
    assert terminal.read_bytes() == orig_term_bytes
    assert not (snap_dir / "ts_w5term000000001.json").exists()
    # 二次跑：零改写零新快照
    rc2, rep2 = _run(tasks_dir, review_dir, db, mapping_path,
                     tmp_path / "trash", "rep2.json")
    assert rc2 == 0
    assert rep2["tasks"]["rewritten"] == 0
    assert rep2["tasks"]["snapshots"] == 0
    assert rep2["tasks"]["snapshot_dir"] is None
    assert _sha(REAL_USERS_DB) == real_sha_before