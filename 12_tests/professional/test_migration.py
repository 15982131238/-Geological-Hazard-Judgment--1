# -*- coding: utf-8 -*-
"""
12_tests/professional/test_migration.py - W5 双源存量迁移（验收 A3-A6）

覆盖工单 W5②③④（16_scripts/migrate_v2_tasks.py）：
- A3 迁移幂等：连跑两次，第二次零变更（行数/状态分布不变、无重复行、无新快照）；
  mapping.json 记录 submitter_id→uid 映射与 degraded 标注条数
- A4 归一正确：迁移后 project_tasks 行数==149 且 status 分布=={FAILED:149}（工单
  实测基准：QUEUED 71/ANALYZING 26/GENERATING_REPORT 13/WAITING_FOR_USER_INPUT 13/
  PENDING_PROFESSIONAL_REVIEW 13/APPROVED 13，submitter tester:104/ux:32/
  test_user:13）；抽 5 条与 task JSON 一致；13 份 old-schema 报告带 degraded 标
- A5 review 迁移：review_records 新增==144 行、round 全 1、verdict='pass' 行数==0
  （防误触「已复核定稿」锁，决策 #46）、comment 含「原 verdict=APPROVED」与
  reviewed_by=expert1 原文；(task_id, round) 幂等重跑零新增
- A6 留底：22_backup/trash/migrate-<ts>/ 含被改写 JSON 的迁移前快照，条数与改写
  条数一致（抽样比对快照=改写前原文）

W1 隔离（A7 口径）：迁移测试一律指向独立临时 users 库与临时数据目录，实跑前后
比对现网 users 库（路径取 auth_module.USERS_DB 常量）的 sha256——跑迁移测试不动现网库。
真实模型密钥调用：无（纯文件/SQLite 迁移）。
"""
from __future__ import annotations
import hashlib
import json
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_am_spec = _u.spec_from_file_location("authmod_w5m", str(ROOT / "13_backend" / "auth_module.py"))
_am = _u.module_from_spec(_am_spec); sys.modules["authmod_w5m"] = _am; _am_spec.loader.exec_module(_am)

_mig_spec = _u.spec_from_file_location("migrate_w5", str(ROOT / "16_scripts" / "migrate_v2_tasks.py"))
_mig = _u.module_from_spec(_mig_spec); sys.modules["migrate_w5"] = _mig; _mig_spec.loader.exec_module(_mig)

# 现网库路径不写死字面量（conftest 同口径）：取 auth_module 的 USERS_DB 常量，
# 模块装载时即默认现网落点，早于本文件各用例的 monkeypatch。
REAL_USERS_DB = Path(_am.USERS_DB)
NORMALIZE_FAILURE = "历史数据未完成（迁移归一）"

# 工单 W5 实测基准分布（149 份）：submitter × status
_FIXTURE_PLAN = (
    [("test_user", "APPROVED", True)] * 13
    + [("tester", "QUEUED", False)] * 39
    + [("tester", "ANALYZING", False)] * 26
    + [("tester", "GENERATING_REPORT", False)] * 13
    + [("tester", "WAITING_FOR_USER_INPUT", False)] * 13
    + [("tester", "PENDING_PROFESSIONAL_REVIEW", False)] * 13
    + [("ux", "QUEUED", False)] * 32
)
_REVIEW_COUNT = 144   # 工单实测：144 份（文件名 {task_id}.review.json，每任务至多 1 份）


def _sha256(p: Path) -> str:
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
    """独立临时 users 库（W1 隔离：不写现网库）。"""
    db = tmp_path / "users.db"
    monkeypatch.setattr(_am, "USERS_DB", db)
    _am.init_db()
    return db


def _mk_users_and_mapping(tmp_path, db):
    """在临时 users 库建三名映射目标用户，写出 tmp 映射表。返回 (mapping 路径, uids)。"""
    uids = {}
    for name in ("tester", "ux", "test_user"):
        uname = f"w5m_{name}_{uuid.uuid4().hex[:6]}"
        ok, msg = _am.register(uname, "W5-mig-pass#2026")
        assert ok, msg
        uid = next(u["id"] for u in _am.list_users(search=uname) if u["username"] == uname)
        _am.approve_user(uid, 0)
        uids[name] = uid
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({
        "tester": uids["tester"], "ux": uids["ux"], "test_user": uids["test_user"],
    }), encoding="utf-8")
    return mapping_path, uids


def _build_dataset(tasks_dir: Path, review_dir: Path):
    """构造工单实测规模：149 份 task JSON（13 份 old-schema）+ 144 份 review JSON。
    返回 (task_ids 顺序表, {文件名: 改写前原始字节})。"""
    tasks_dir.mkdir(parents=True, exist_ok=True)
    review_dir.mkdir(parents=True, exist_ok=True)
    assert len(_FIXTURE_PLAN) == 149
    task_ids, originals = [], {}
    for i, (sub, status, old_schema) in enumerate(_FIXTURE_PLAN):
        tid = f"ts_w5m{i:08d}0001"
        created = f"2026-08-{(i % 28) + 1:02d}T10:00:00+0800"
        data = {
            "schema_version": "2.1.0",
            "task_id": tid,
            "status": status,
            "stage": "uploading",
            "created_at": created,
            "updated_at": created,
            "submitter_id": sub,
            "image_hashes": [f"{i:064x}"],
            "metadata": {"user_question": "危岩识别"},
            "intake_split": None,
            "failure": None,
            "professional_report_id": None,
            "miniapp_summary_id": None,
        }
        if old_schema:
            data["professional_report"] = {   # 旧 schema（hazard_candidates 等，非 output_structure.md）
                "schema_version": "2.0.0",
                "task_id": tid,
                "hazard_candidates": [{"candidate_id": "HC-1", "name": "evidence_insufficient"}],
                "emergency_screening": {"level": "E3"},
                "cost_estimate": {"mode": "no_price"},
            }
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        (tasks_dir / f"{tid}.json").write_bytes(raw)
        originals[f"{tid}.json"] = raw
        task_ids.append(tid)
    for tid in task_ids[:_REVIEW_COUNT]:
        (review_dir / f"{tid}.review.json").write_text(json.dumps({
            "verdict": "APPROVED",
            "reviewed_by": "expert1",
            "edits": {"emergency_level_adjusted": "unchanged"},
            "added_questions": [],
            "comments": ["ok"],
            "reviewed_at": "2026-08-14T15:27:16+0800",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return task_ids, originals


def _run(tasks_dir, review_dir, db, mapping_path, backup_root, out_name):
    out = tasks_dir.parent / out_name
    rc = _mig.main([
        "--tasks-dir", str(tasks_dir),
        "--review-dir", str(review_dir),
        "--users-db", str(db),
        "--mapping", str(mapping_path),
        "--backup-root", str(backup_root),
        "--out", str(out),
    ])
    assert rc == 0
    return json.loads(out.read_text(encoding="utf-8"))


# ====== A3/A4/A5/A6：工单实测规模（149/144/13）连跑两次 ======

def test_a3_a4_a5_a6_double_source_migration(tmp_path, monkeypatch):
    real_sha_before = _sha256(REAL_USERS_DB)   # W1：现网库不动（跑迁移测试）
    db = _fresh_users_db(tmp_path, monkeypatch)
    mapping_path, uids = _mk_users_and_mapping(tmp_path, db)
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    backup_root = tmp_path / "trash"
    task_ids, originals = _build_dataset(tasks_dir, review_dir)

    rep1 = _run(tasks_dir, review_dir, db, mapping_path, backup_root, "rep1.json")

    # ---- A4：归一正确（149 行、全 FAILED、degraded 13、摘要列留空不猜值） ----
    rows = _sql(db, "SELECT * FROM project_tasks")
    assert rep1["tasks"]["inserted"] == 149 and len(rows) == 149
    assert rep1["tasks"]["status_final"] == {"FAILED": 149}
    assert {r["status"] for r in rows} == {"FAILED"}
    assert rep1["tasks"]["normalized_failed"] == 149
    assert rep1["tasks"]["degraded_marked"] == 13
    # 抽 5 条与 task JSON 一致（task_id/status/created_at/归属）
    by_id = {r["task_id"]: r for r in rows}
    for tid in sorted(task_ids)[:5]:
        j = json.loads((tasks_dir / f"{tid}.json").read_text(encoding="utf-8"))
        r = by_id[tid]
        assert r["task_id"] == j["task_id"]
        assert r["status"] == j["status"] == "FAILED"
        assert r["created_at"] == j["created_at"]
        assert j["failure"] == NORMALIZE_FAILURE
        assert r["owner_uid"] == uids[j["submitter_id"]]
        assert r["project_id"] is None   # 存量任务无项目信息（方案 4.6：补 project_id:null）
        # 评审 #16：image_count 取 len(image_hashes)（过渡口径）；thumb_ref 占用
        # 派生——fixture 的 image_hashes 为伪 hash，物理文件不存在 → thumb_ref 留空
        assert r["image_count"] == 1
        assert r["thumb_ref"] == ""
    # 归属：tester/ux/test_user 三组各按映射回填
    assert {r["owner_uid"] for r in rows} == {uids["tester"], uids["ux"], uids["test_user"]}
    # 13 份 old-schema 报告带 degraded 标，且仅这 13 份
    degraded = {p.name for p in tasks_dir.glob("*.json")
                if json.loads(p.read_text(encoding="utf-8")).get("degraded") is True}
    old_schema = {p.name for p in tasks_dir.glob("*.json")
                  if "professional_report" in json.loads(p.read_text(encoding="utf-8"))}
    assert len(degraded) == 13 and degraded == old_schema

    # ---- A6：留底快照条数 == 改写条数（149），抽样比对=改写前原文 ----
    snap_dir = Path(rep1["tasks"]["snapshot_dir"])
    assert rep1["tasks"]["rewritten"] == rep1["tasks"]["snapshots"] == 149
    snaps = list(snap_dir.glob("*.json"))
    assert len(snaps) == 149 == len(originals)
    for name in sorted(originals)[:3]:
        assert (snap_dir / name).read_bytes() == originals[name]

    # ---- A5：review 迁移（144 行、round=1、pass 为 0、原文入 comment） ----
    rev = _sql(db, "SELECT * FROM review_records")
    assert rep1["reviews"]["inserted"] == 144 and len(rev) == 144
    assert {r["round"] for r in rev} == {1}
    assert sum(1 for r in rev if r["verdict"] == "pass") == 0   # 防误触「已复核定稿」锁
    assert sum(1 for r in rev if r["verdict"] is None) == 144
    assert {r["reviewer_uid"] for r in rev} == {0}              # expert1 非数字 uid → 0
    for r in rev:
        assert "原 verdict=APPROVED" in (r["comment"] or "")
        assert "expert1" in (r["comment"] or "")
        assert "原 reviewed_by=expert1" in (r["comment"] or "")

    # ---- A3：连跑第二次零变更（行数/状态分布不变、无重复行、无新快照） ----
    rep2 = _run(tasks_dir, review_dir, db, mapping_path, backup_root, "rep2.json")
    assert rep2["tasks"]["inserted"] == 0 and rep2["tasks"]["existing"] == 149
    assert rep2["tasks"]["rewritten"] == 0 and rep2["tasks"]["snapshots"] == 0
    assert rep2["tasks"]["snapshot_dir"] is None
    assert rep2["tasks"]["status_final"] == {"FAILED": 149}
    assert rep2["reviews"]["inserted"] == 0 and rep2["reviews"]["existing"] == 144
    rows2 = _sql(db, "SELECT task_id, status FROM project_tasks")
    assert len(rows2) == len({r["task_id"] for r in rows2}) == 149
    assert {r["status"] for r in rows2} == {"FAILED"}
    rev2 = _sql(db, "SELECT task_id, round FROM review_records")
    assert len(rev2) == len({(r["task_id"], r["round"]) for r in rev2}) == 144
    assert len(list(snap_dir.glob("*.json"))) == 149   # 二次跑不新增快照

    # ---- W1：迁移测试不动现网库 ----
    assert _sha256(REAL_USERS_DB) == real_sha_before


# ====== A3：mapping.json 记录映射与 degraded 标注条数 ======

def test_a3_mapping_json_records_mapping_and_degraded_count():
    raw = json.loads((ROOT / "16_scripts" / "migrate_v2_tasks.mapping.json").read_text(encoding="utf-8"))
    # 评审 #17：body=空 {}（拒绝 uid==0，决策 #14 失败兜底专用值不可作合法映射）
    assert raw == {"_meta": raw["_meta"]} or set(raw) == {"_meta"}   # 仅 _meta 顶层键
    meta = raw.get("_meta") or {}
    assert meta.get("degraded_count") == 13          # 工单实测（方案 4.6 写 12，以实测为准）
    assert "12" in str(meta.get("degraded_count_note", ""))   # 备注留痕 12↔13 差异
    # 评审 #17：_load_mapping 显式拒绝 uid==0，且 mapping body 为空 → 映射表 0 条
    mapping, loaded_meta = _mig._load_mapping(ROOT / "16_scripts" / "migrate_v2_tasks.mapping.json")
    assert mapping == {}
    assert loaded_meta["_meta"]["degraded_count"] == 13


def test_load_mapping_rejects_zero_uid():
    """评审 #17：uid==0 是决策 #14 失败兜底专用值，loader 拒绝作为合法映射。"""
    import pytest
    from pathlib import Path as _P
    p = _P(__file__).resolve().parent / "_w5_tmp_mapping_zero.json"
    p.write_text(json.dumps({"tester": 0}), encoding="utf-8")
    try:
        with pytest.raises(SystemExit):
            _mig._load_mapping(p)
    finally:
        if p.exists():
            p.unlink()


# ====== 决策 #14：映射失败归未归属；JSON 已记录归属原样采信 ======

def test_decision14_unmapped_owner_zero_and_recorded_fact(tmp_path, monkeypatch):
    db = _fresh_users_db(tmp_path, monkeypatch)
    ok, msg = _am.register("w5m_fact_" + uuid.uuid4().hex[:6], "W5-mig-pass#2026")
    assert ok, msg
    real_uid = _am.list_users(search="w5m_fact_")[0]["id"]
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({"tester": 999999}), encoding="utf-8")   # 映射到不存在 uid
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True); review_dir.mkdir(parents=True)
    cases = {
        "ts_w5d14a0000001": {"submitter_id": "nobody"},                      # 映射未命中
        "ts_w5d14b0000001": {"submitter_id": "tester"},                      # 映射到不存在 uid
        "ts_w5d14c0000001": {"submitter_id": "nobody",
                             "owner_uid": real_uid, "project_id": 7},        # JSON 已记录事实
    }
    for tid, extra in cases.items():
        data = {"task_id": tid, "status": "QUEUED", "stage": "uploading",
                "created_at": "2026-08-14T15:27:16+0800",
                "updated_at": "2026-08-14T15:27:16+0800",
                "image_hashes": [], "metadata": {}, "failure": None}
        data.update(extra)
        (tasks_dir / f"{tid}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    rep = _run(tasks_dir, review_dir, db, mapping_path, tmp_path / "trash", "rep.json")
    assert rep["tasks"]["inserted"] == 3
    rows = {r["task_id"]: r for r in _sql(db, "SELECT * FROM project_tasks")}
    assert rows["ts_w5d14a0000001"]["owner_uid"] == 0
    assert rows["ts_w5d14a0000001"]["project_id"] is None
    assert rows["ts_w5d14b0000001"]["owner_uid"] == 0
    assert rows["ts_w5d14b0000001"]["project_id"] is None
    assert rows["ts_w5d14c0000001"]["owner_uid"] == real_uid
    assert rows["ts_w5d14c0000001"]["project_id"] == 7


# ====== 新 schema 摘要列（6.5）与 thumb_ref/image_count 反查 ======

def test_summary_cols_new_schema_and_image_refs_lookup(tmp_path, monkeypatch):
    db = _fresh_users_db(tmp_path, monkeypatch)
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({}), encoding="utf-8")
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True); review_dir.mkdir(parents=True)
    tid = "ts_w5sum00000001"
    h = "a" * 64
    data = {
        "task_id": tid, "status": "COMPLETED", "stage": "uploading",   # 终态原样保留
        "created_at": "2026-08-14T15:27:16+0800",
        "updated_at": "2026-08-14T15:27:16+0800",
        "submitter_id": "someone", "image_hashes": [h], "metadata": {},
        "failure": None,
        "professional_report": {
            "summary": "该段公路内侧岩质陡坡存在危岩落石隐患，需专业核查。",
            "hazard_type": {"primary": "崩塌", "confidence": 0.9},
            "risk_assessment": {"urgency_level": "E2", "overall_risk": "high"},
            "cost_assessment": {"cost_tier": "常规档"},
        },
    }
    (tasks_dir / f"{tid}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
    # 预置一条 image_refs（反查来源）：thumb_ref='<upload_dir>/<stored_as>'、image_count=1
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO image_refs"
            " (image_hash, upload_dir, stored_as, task_id, project_id, owner_uid, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (h, "up_" + "b" * 12, f"{h[:16]}.jpg", tid, None, 0,
             "2026-08-14T15:27:16+0800"))
        conn.commit()
    finally:
        conn.close()
    rep = _run(tasks_dir, review_dir, db, mapping_path, tmp_path / "trash", "rep.json")
    # 终态原样保留（非归一目标），但新 schema 摘要列回填
    assert rep["tasks"]["normalized_failed"] == 0
    row = _sql(db, "SELECT * FROM project_tasks")[0]
    assert row["status"] == "COMPLETED"
    assert row["urgency"] == "E2"
    assert row["hazard"] == "崩塌"
    assert row["confidence"] == "0.9"
    assert row["risk_level"] == "high"
    assert row["summary_text"] == "该段公路内侧岩质陡坡存在危岩落石隐患，需专业核查。"
    assert row["cost_tier"] == "常规档"
    assert row["thumb_ref"] == f"up_{'b' * 12}/{h[:16]}.jpg"
    assert row["image_count"] == 1


# ====== verdict 映射规则：仅原文=='pass' 映射 pass，其余置空 ======

def test_review_verdict_only_pass_maps(tmp_path, monkeypatch):
    db = _fresh_users_db(tmp_path, monkeypatch)
    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps({}), encoding="utf-8")
    tasks_dir = tmp_path / "tasks"
    review_dir = tmp_path / "review"
    tasks_dir.mkdir(parents=True); review_dir.mkdir(parents=True)
    for tag, verdict in (("a", "pass"), ("b", "return"), ("c", "APPROVED")):
        tid = f"ts_w5v{tag}00000001"
        (tasks_dir / f"{tid}.json").write_text(json.dumps({
            "task_id": tid, "status": "FAILED", "created_at": "2026-08-14T15:27:16+0800",
            "image_hashes": [], "metadata": {}, "failure": "x",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        (review_dir / f"{tid}.review.json").write_text(json.dumps({
            "verdict": verdict, "reviewed_by": "expert1", "comments": [],
            "reviewed_at": "2026-08-14T15:27:16+0800",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    _run(tasks_dir, review_dir, db, mapping_path, tmp_path / "trash", "rep.json")
    rows = {r["task_id"]: r for r in _sql(db, "SELECT task_id, verdict, comment FROM review_records")}
    assert rows["ts_w5va00000001"]["verdict"] == "pass"
    assert rows["ts_w5vb00000001"]["verdict"] is None
    assert rows["ts_w5vc00000001"]["verdict"] is None
    assert "原 verdict=return" in rows["ts_w5vb00000001"]["comment"]
    assert "原 verdict=APPROVED" in rows["ts_w5vc00000001"]["comment"]
