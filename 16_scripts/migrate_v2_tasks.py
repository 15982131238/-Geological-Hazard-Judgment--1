#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V2 存量迁移（工单 W5②③④）：tasks JSON + review JSON 双源入库，幂等可重跑。

- tasks/*.json → project_tasks 索引行（索引非事实存储，事实仍是 task JSON，
  决策 #12）：
  · 非终态一律归一 FAILED + failure 标注（决策 #56；含 APPROVED——「预留不写入」
    枚举词不产出，方案 4.2 白名单）；终态（COMPLETED/FAILED/CANCELLED）原样保留；
  · 旧 schema professional_report（键为 hazard_candidates/emergency_screening/
    cost_estimate 等，非 output_structure.md 结构）打 degraded 标（方案 4.6 第 2 条），
    不做旧→新全量字段映射；
  · 摘要列仅新 schema 报告按 6.5 规则回填，取不到一律留空（禁止猜值）；
    thumb_ref/image_count 从 task JSON image_hashes 经 image_refs 反查回填
    （无引用行则留空/0，方案 4.6 第 3 条）；
  · 归属：映射表 submitter_id→uid；task JSON 自带 owner_uid/project_id 为已记录
    事实优先采信；映射失败（未命中/映射到不存在 uid）一律 owner_uid=0、
    project_id=NULL（决策 #14，未归属/系统归档仅全局 admin 可读）。
- review/*.review.json → review_records（工单 W5③）：round=1（多轮历史不可考，
  按快照唯一取 1）；幂等键 (task_id, round) 已存在即跳过；verdict 仅原文=='pass'
  映射 'pass'，APPROVED 等一律置空（防误触「已复核定稿」锁，决策 #46）；
  reviewed_by 非数字/不存在 uid → reviewer_uid=0，原文保留于 comment。
- 将被改写的 task JSON 先整体快照到 22_backup/trash/migrate-<ts>/（9.7 留底精神），
  快照条数与改写条数一致；第二次跑无改写即无新快照。

两步幂等（方案 4.6）：init_db() 建表 → 本脚本回填；连跑第二次零变更。

用法：
    python 16_scripts/migrate_v2_tasks.py [--dry-run] [--out report.json]
    （--tasks-dir/--review-dir/--users-db/--mapping/--backup-root 可覆盖默认落点）
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "13_backend"))

from importlib import util as _u   # noqa: E402  （与 app_v2/app.py 同款装载口径）

_am_spec = _u.spec_from_file_location("auth_module_migrate", str(ROOT / "13_backend" / "auth_module.py"))
am = _u.module_from_spec(_am_spec)
sys.modules["auth_module_migrate"] = am
_am_spec.loader.exec_module(am)

# 终态集合（方案 4.2 状态表）：终态原样保留，非终态一律归一
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}
# 归一 failure 标注（方案 4.6 第 1 条原文）
NORMALIZE_FAILURE = "历史数据未完成（迁移归一）"
REVIEW_SUFFIX = ".review.json"


# ====== 映射表（16_scripts/migrate_v2_tasks.mapping.json） ======

def _load_mapping(path: Path) -> Tuple[Dict[str, int], Dict[str, Any]]:
    """载入 submitter_id→uid 映射；以下划线开头的键为元数据（_meta 记录 degraded
    标注条数等），不参与映射。

    评审 #17：uid==0 视为「失败兜底语义」而非合法映射值——与决策 #14「映射失败一律
    owner_uid=0」对齐，防止后续运维把「0」误读为「合法 uid」。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    mapping: Dict[str, int] = {}
    meta: Dict[str, Any] = {}
    for k, v in raw.items():
        if k.startswith("_"):
            meta[k] = v
            continue
        if isinstance(v, bool) or not isinstance(v, int):
            raise SystemExit(f"mapping 值必须是整数 uid：{k!r}={v!r}")
        if int(v) == 0:
            raise SystemExit(
                f"mapping[{k!r}] 值不可为 0——0 是决策 #14「映射失败兜底」专用值，"
                "未命中映射的 submitter 一律归 0（脚本按 submitter 查不到条目时返回 0，"
                "不需预填 0）；如确认该 submitter 真实归属 uid=0 的用户，请改用单独说明 + 评审授权")
        mapping[str(k)] = int(v)
    return mapping, meta


# ====== task JSON 解析（方案 4.6 三块细则） ======

def _is_old_schema_report(pr: Any) -> bool:
    """旧 schema 判定（方案 4.6 第 2 条）：professional_report 为非空 dict 且不含
    output_structure.md 新结构关键键（hazard_type/risk_assessment/cost_assessment）
    → 旧 schema（hazard_candidates/emergency_screening/cost_estimate 等）→ degraded。"""
    if not isinstance(pr, dict) or not pr:
        return False
    return not ({"hazard_type", "risk_assessment", "cost_assessment"} & set(pr))


def _summary_cols(pr: Any) -> Dict[str, str]:
    """新 schema 摘要列取值（方案 6.5 逐行；取不到一律留空，禁止猜值）：
    urgency ← risk_assessment.urgency_level；hazard ← hazard_type.primary；
    confidence ← hazard_type.confidence；risk_level ← risk_assessment.overall_risk
    （「综合风险」）；summary_text ← summary（截断 24 字在读侧）；cost_tier ← 报告
    显式档位字段（6.5 档位词四选一，output_structure.md 的 cost_assessment 无
    档位列，无显式字段即留空）。"""
    ra = pr.get("risk_assessment") if isinstance(pr.get("risk_assessment"), dict) else {}
    ht = pr.get("hazard_type") if isinstance(pr.get("hazard_type"), dict) else {}
    conf = ht.get("confidence")
    if conf is None:
        conf = pr.get("confidence")
    cost = pr.get("cost_assessment") if isinstance(pr.get("cost_assessment"), dict) else {}
    tier = cost.get("cost_tier") or cost.get("tier") or pr.get("cost_tier") or ""
    return {
        "urgency": str(ra.get("urgency_level") or ""),
        "hazard": str(ht.get("primary") or ""),
        "confidence": str(conf or ""),
        "risk_level": str(ra.get("overall_risk") or ""),
        "summary_text": str(pr.get("summary") or ""),
        "cost_tier": str(tier) if isinstance(tier, str) else "",
    }


def _resolve_owner_project(data: Dict[str, Any], mapping: Dict[str, int],
                           uid_set: set) -> Tuple[int, Optional[int]]:
    """归属解析（决策 #14；禁止猜值）：
    1) task JSON 自带 owner_uid（int，且为 0 或存在于 users）= 已记录事实，原样
       采信（含 project_id）；
    2) 否则 mapping[submitter_id] 且 uid 存在于 users → owner_uid=映射值、
       project_id=NULL（存量任务无项目信息）；
    3) 未命中/映射到不存在 uid → owner_uid=0、project_id=NULL（未归属/系统归档）。"""
    raw_owner = data.get("owner_uid")
    if isinstance(raw_owner, int) and not isinstance(raw_owner, bool):
        if raw_owner == 0 or raw_owner in uid_set:
            return raw_owner, data.get("project_id")
    uid = mapping.get(str(data.get("submitter_id") or ""))
    if isinstance(uid, int) and not isinstance(uid, bool) and uid in uid_set:
        return uid, None
    return 0, None


def _plan_rewrite(data: Dict[str, Any]) -> Dict[str, Any]:
    """改写计划（工单 W5②，决策 #56）：非终态归一 FAILED + failure 标注；旧 schema
    报告打 degraded 标（True）。终态状态原样保留。返回需改写字段集（空=不改写）。"""
    changes: Dict[str, Any] = {}
    status = str(data.get("status") or "")
    if status not in TERMINAL:
        changes["status"] = "FAILED"
        if not data.get("failure"):
            changes["failure"] = NORMALIZE_FAILURE
    if _is_old_schema_report(data.get("professional_report")) and data.get("degraded") is not True:
        changes["degraded"] = True
    return changes


def _atomic_write_json(p: Path, data: Dict[str, Any]) -> None:
    """tmp+os.replace 原子写（评审 #5：与 _write_task 一致加 Windows 短退避重试，
    防并发读句柄持有导致 PermissionError；非 PermissionError 的 OSError 一律清残留
    并抛出，进入迁移报告 errors[]）。"""
    tmp = p.with_name(p.name + ".tmp-" + uuid.uuid4().hex[:8])
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        last_err: Optional[OSError] = None
        for _ in range(50):
            try:
                os.replace(str(tmp), str(p))
                last_err = None
                break
            except PermissionError as e:   # Windows 共享冲突，短退避重试
                last_err = e
                time.sleep(0.02)
        if last_err is not None:
            raise last_err
    finally:
        if tmp.exists():   # replace 成功后 tmp 已不存在；失败路径一律清残留
            try:
                tmp.unlink()
            except OSError:
                pass


# 评审 #9：review JSON schema 演进安全——已知主字段写入独立列，
# 其余键按「原 k=v」拼接进 comment，确保新增字段不静默丢失
KNOWN_REVIEW_KEYS = {"verdict", "reviewed_by", "reviewed_at"}


def _thumb_ref_for_hash(h: str, uploads_dir: Path) -> str:
    """评审 #16：thumb_ref 占位派生（迁移期 过渡口径）——image_count=len(image_hashes)
    一致性与避免「0 张 / 无缩略图」坏体验；按 upload_dir 派生规则同 POST /uploads，
    文件存在且 ext 唯一才返回。方案 4.6 第 3 条「无引用行则留空/0」仍适用于纯空经
    image_refs 路径；本函数仅在 image_hashes 非空且文件可达时填占位（避免歧义）。"""
    if not isinstance(h, str) or not h:
        return ""
    up = "up_" + uuid.uuid5(uuid.NAMESPACE_DNS, h).hex[:12]
    d = uploads_dir / up
    if not d.is_dir():
        return ""
    cands = sorted([p.name for p in d.glob(f"{h[:16]}.*") if p.is_file()])
    return f"{up}/{cands[0]}" if len(cands) == 1 else ""


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


# ====== 主流程 ======

def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks-dir", default=str(ROOT / "17_运行数据" / "tasks"))
    parser.add_argument("--review-dir", default=str(ROOT / "17_运行数据" / "review"))
    parser.add_argument("--users-db", default=str(ROOT / "11_runtime" / "users.db"))
    parser.add_argument("--mapping",
                        default=str(ROOT / "16_scripts" / "migrate_v2_tasks.mapping.json"))
    parser.add_argument("--backup-root", default=str(ROOT / "22_backup" / "trash"))
    parser.add_argument("--uploads-dir", default=None,
                        help="迁移期 thumb_ref 占位派生的上传目录（评审 #16：默认按 --tasks-dir 父级下的 uploads/ 推导，可覆盖）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只统计：不建表、不落库、不改写 JSON、不留底")
    parser.add_argument("--out", help="可选：写出 JSON 结果")
    args = parser.parse_args(argv)
    if args.uploads_dir is None:
        args.uploads_dir = str((Path(args.tasks_dir).parent / "uploads"))

    mapping, mapping_meta = _load_mapping(Path(args.mapping))
    tasks_dir = Path(args.tasks_dir)
    review_dir = Path(args.review_dir)
    users_db = Path(args.users_db)
    backup_root = Path(args.backup_root)
    uploads_dir = Path(args.uploads_dir)
    dry = bool(args.dry_run)
    errors: list = []

    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        if not dry:
            # 建表顺序（方案 4.6）：init_db() 建表 → 迁移回填；此处自确保同样幂等。
            # DDL 与运行期同源（auth_module 单一 DDL 常量，评审 #8）——image_refs
            # 经 DDL 常量直执行，绕开 _ensure_image_ref_tables 的进程内门闩
            # （门闩键按 auth_module.USERS_DB 派生，脚本 --users-db 可指向任意库）。
            conn.executescript(am._IMAGE_REFS_DDL)
            am._ensure_project_tables(conn)
            am._ensure_review_records(conn)
        uid_set = {int(r[0]) for r in conn.execute("SELECT id FROM users")}
        has_refs = _table_exists(conn, "image_refs")
        has_reviews = _table_exists(conn, "review_records")

        snap_dir: Optional[Path] = None
        tasks_scanned = rows_inserted = rows_existing = 0
        rewritten = snapshots = normalized = degraded_marked = 0
        status_after: Counter = Counter()
        owner_dist: Counter = Counter()

        for p in sorted(tasks_dir.glob("*.json")):
            tasks_scanned += 1
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                errors.append({"file": p.name, "stage": "tasks", "detail": f"unreadable: {e}"})
                continue
            if not isinstance(data, dict):
                errors.append({"file": p.name, "stage": "tasks", "detail": "not a JSON object"})
                continue
            task_id = str(data.get("task_id") or p.stem)
            changes = _plan_rewrite(data)
            owner_uid, project_id = _resolve_owner_project(data, mapping, uid_set)
            final_status = str(changes.get("status") or data.get("status") or "")
            pr = data.get("professional_report")
            cols = _summary_cols(pr) if (isinstance(pr, dict) and pr
                                         and not _is_old_schema_report(pr)) else {}
            # thumb_ref/image_count（评审 #16 迁移期过渡口径）：image_count 取
            # len(image_hashes)（与运行期 index_task 的 len(image_hashes) 对齐，避免
            # 列表卡显示「0 张 / 无缩略图」坏体验）；thumb_ref 优先取 ref 行，否则按
            # upload_dir 派生规则占位（文件可达 + ext 唯一）。方案 4.6 第 3 条「无引用
            # 行则留空/0」在本函数表现为「既无 ref 行又无物理文件占位时」才留空/0。
            hashes = [h for h in (data.get("image_hashes") or [])
                      if isinstance(h, str) and h]
            image_count = len(hashes)
            thumb_ref = ""
            ref_first: Optional[Tuple[str, str]] = None
            if has_refs and hashes:
                row = conn.execute(
                    "SELECT upload_dir, stored_as FROM image_refs WHERE task_id=? LIMIT 1",
                    (task_id,)).fetchone()
                if row:
                    ref_first = (row[0], row[1])
            if ref_first:
                thumb_ref = f"{ref_first[0]}/{ref_first[1]}"
            elif hashes:
                for h in hashes:
                    cand = _thumb_ref_for_hash(h, uploads_dir)
                    if cand:
                        thumb_ref = cand
                        break

            if dry:
                if changes:
                    rewritten += 1
                    snapshots += 1
                    if "status" in changes:
                        normalized += 1
                    if changes.get("degraded"):
                        degraded_marked += 1
                status_after[final_status] += 1
                owner_dist[owner_uid] += 1
                continue

            if changes:
                if snap_dir is None:
                    snap_dir = backup_root / f"migrate-{time.strftime('%Y%m%d-%H%M%S')}"
                snap_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(p), str(snap_dir / p.name))   # 9.7 留底：改写前整体快照
                snapshots += 1
                for k, v in changes.items():
                    data[k] = v
                _atomic_write_json(p, data)
                rewritten += 1
                if "status" in changes:
                    normalized += 1
                if changes.get("degraded"):
                    degraded_marked += 1

            cur = conn.execute(
                "INSERT OR IGNORE INTO project_tasks"
                " (task_id, project_id, owner_uid, status, created_at,"
                "  urgency, hazard, confidence, risk_level, summary_text, cost_tier,"
                "  thumb_ref, image_count)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, project_id, owner_uid, final_status,
                 str(data.get("created_at") or ""),
                 cols.get("urgency", ""), cols.get("hazard", ""), cols.get("confidence", ""),
                 cols.get("risk_level", ""), cols.get("summary_text", ""), cols.get("cost_tier", ""),
                 thumb_ref, image_count))
            if cur.rowcount == 1:
                rows_inserted += 1
            else:
                rows_existing += 1
            status_after[final_status] += 1
            owner_dist[owner_uid] += 1
        conn.commit()

        # ====== review JSON 迁移（工单 W5③） ======
        rev_scanned = rev_inserted = rev_existing = 0
        verdict_pass = reviewer_zero = 0
        for p in sorted(review_dir.glob("*" + REVIEW_SUFFIX)):
            rev_scanned += 1
            task_id = p.name[: -len(REVIEW_SUFFIX)]
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                errors.append({"file": p.name, "stage": "review", "detail": f"unreadable: {e}"})
                continue
            if not isinstance(data, dict):
                errors.append({"file": p.name, "stage": "review", "detail": "not a JSON object"})
                continue
            exists = conn.execute(
                "SELECT 1 FROM review_records WHERE task_id=? LIMIT 1",
                (task_id,)).fetchone() if has_reviews else None   # 评审 #10：ANY round 幂等（任务已有任一轮留痕即跳过）
            if exists:
                rev_existing += 1   # 幂等键 (task_id, round) 已存在即跳过
                continue
            raw_v = data.get("verdict")
            raw_by = data.get("reviewed_by")
            # verdict 仅原文=='pass' 映射 pass；APPROVED 等置空（决策 #46：迁移行
            # 不得误触「已复核定稿」锁），原文写入 comment
            verdict = "pass" if raw_v == "pass" else None
            if verdict == "pass":
                verdict_pass += 1
            reviewer_uid = 0
            try:
                rv = int(str(raw_by).strip())
                if rv in uid_set:
                    reviewer_uid = rv
            except (TypeError, ValueError):
                reviewer_uid = 0
            if reviewer_uid == 0:
                reviewer_zero += 1
            comment = f"迁移行，原 verdict={raw_v}；原 reviewed_by={raw_by}"
            # 评审 #9：主字段（verdict/reviewed_by/reviewed_at）入独立列，其余键
            # 全量拼接进 comment，review JSON schema 演进不再静默丢失审计证据。
            for key, val in data.items():
                if key in KNOWN_REVIEW_KEYS:
                    continue
                if val is None or val == "" or val == [] or val == {}:
                    continue
                comment += f"；原 {key}=" + json.dumps(val, ensure_ascii=False)
            now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            if not dry:
                conn.execute(
                    "INSERT INTO review_records"
                    " (task_id, round, submitted_by, submitted_at, verdict, reason,"
                    "  comment, reviewer_uid, reviewed_at, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (task_id, 1, 0, "", verdict, "", comment, reviewer_uid,
                     str(data.get("reviewed_at") or ""), now))
            rev_inserted += 1
        conn.commit()

        report = {
            "mapping": mapping,
            "mapping_meta": mapping_meta,
            "dry_run": dry,
            "tasks": {
                "dir": str(tasks_dir),
                "scanned": tasks_scanned,
                "inserted": rows_inserted,
                "existing": rows_existing,
                "rewritten": rewritten,
                "snapshots": snapshots,
                "snapshot_dir": str(snap_dir) if snap_dir else None,
                "normalized_failed": normalized,
                "degraded_marked": degraded_marked,
                "status_final": dict(status_after),
                "owner_uid_dist": {str(k): v for k, v in sorted(owner_dist.items())},
            },
            "reviews": {
                "dir": str(review_dir),
                "scanned": rev_scanned,
                "inserted": rev_inserted,
                "existing": rev_existing,
                "verdict_pass_rows": verdict_pass,
                "reviewer_uid_zero_rows": reviewer_zero,
            },
            "errors": errors,
        }
        if args.out:
            Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))
        return 1 if errors else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
