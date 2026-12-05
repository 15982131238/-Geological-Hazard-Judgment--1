# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_records_batch_delete.py - G2 记录批量删除（硬删，决策 #18）

契约（前端仅按此契约调用）：
    DELETE /api/v2/projects/{pid}/records?task_ids=ts_a,ts_b
    → {ok:true, deleted:N, skipped:[{task_id, reason}]}
    错误：参数非法/超限 400；非成员/跨项目 404；他人记录 403；含定稿记录 409。

覆盖：
1. 正常批量删 2 条：返回 deleted=2/skipped=[]；task JSON、project_tasks 行、
   record_tags、record_revisions 全部消失；GET /records 不再含这两条；
   同批未选的第三条记录原样保留（不误删）。
2. 定稿闸门：含任一 review_records 最新一轮 verdict='pass' 的记录 → 整批 409，
   detail 中文原因 + 列出不可删的 task_id（code='frozen'、task_ids 数组）；
   同批未定稿记录**不删**（整批拒绝）；JSON/表行均未动。
3. 权限：member 删他人记录 → 403（记录与 JSON 均在）；全局 admin 删他人记录
   → 200（与既有 remove_member 的「admin 可治理」口径一致，登记见端点 docstring）；
   非成员 → 404；跨项目 task_id → 404（不区分成因）。
4. 参数：缺 task_ids / 空串 → 400；>500 项 → 400；元素形态非法 → 400。
5. 留痕：删除前写 audit_event（action='record_delete'，actor='uid:{uid}'，
   payload 含 uid/task_ids/export_row(13 列)/review_records/record_revisions），
   删除后补写 action='record_delete_result'（同 batch_id，含 deleted/skipped/
   warnings/json_removed/final_records/rows_rolled_back/error），跳过与回滚可与
   意图核对；
   审计写在隔离审计库（conftest GEA_AUDIT_DB），零写现网库。
6. 图片引用：真实上传 → 建单登记 image_refs → 删除后行消失、物理文件被 unlink
   （引用计数归零，走 app_v2.release_task_image_refs，不直连 image_refs DELETE）。
7. 硬删留底（9.7）：unlink 前 task JSON 快照 + .meta.json（task_id/project_id/
   删除前 status/时间/操作人/表行）落 22_backup/trash/records-*，可复制找回；
   留底写失败 → fail-closed（该条 skipped，JSON 与行都不动）。
8. 锁内复检存储异常 → 503（不裸 500），detail 列出已 unlink 的 task_id，
   表行未动、结果审计带 error/aborted；表删事务失败回滚同样 503 + 结果审计。
9. 隔离：GEA_TRASH_DIR 指向 pytest tmp_path，测试零写仓库 22_backup。
10. 竞态（第 2 轮打回③）：意图审计生成后、删除持锁前并发 PATCH urgency +
    submit + review return 均 200 → 删除前在同一把任务锁内重读最终快照，
    写入 record_delete_result.final_records 与 trash .meta.json（复核 reason、
    changes_json、RETURNED/E2 均不丢）。

零出网：TestClient + 隔离 users 库（conftest users_db autouse）+ 隔离审计库；
无模型调用；所有 /api/v2 请求带 Authorization: Bearer 头。
"""
from __future__ import annotations
import io
import json
import os
import shutil
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_g2del", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_g2del"] = _app_mod
_app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"
UPLOAD_DIR = ROOT / "17_运行数据" / "uploads"
_RECORD_ROUTES = sys.modules["record_routes"]   # app.py 装载后注册（见 app.py:207-216）


@pytest.fixture(autouse=True)
def _isolated_trash(tmp_path, monkeypatch):
    """G2 硬删留底根隔离：每条用例的 22_backup/trash 快照落临时目录，
    测试绝不写仓库 22_backup（生产默认落点由端点 `_trash_root` 决定）。"""
    monkeypatch.setenv("GEA_TRASH_DIR", str(tmp_path / "trash"))


# ====== 夹具（与 test_records_filter_export.py 同款：隔离库 + Bearer） ======

def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "G2-del-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers, name=None) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": name or ("g2del项目" + uuid.uuid4().hex[:8])},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _add_member(users_db, pid, uid, role: str = "member") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?, 'active', datetime('now'))", (pid, uid, role))
        conn.commit()
    finally:
        conn.close()


def _mk_point(client, headers, pid, lat=30.2, lng=103.2, note=None) -> dict:
    body = {"lat": lat, "lng": lng}
    if note is not None:
        body["note_name"] = note
    r = client.post(f"/api/v2/projects/{pid}/points", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]


def _mk_task(client, headers, pid, point_id, tags=None, image_hashes=None) -> str:
    body = {"image_hashes": image_hashes or
            ["g2dl" + uuid.uuid4().hex[:12] + "0" * 48],
            "project_id": pid, "point_id": point_id}
    if tags:
        body["tags"] = tags
    r = client.post("/api/v2/analysis-tasks", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _sql(users_db, sql, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _task_file(tid: str) -> Path:
    return TASK_DIR / f"{tid}.json"


def _del_url(pid: int) -> str:
    return f"/api/v2/projects/{pid}/records"


def _uid(headers) -> int:
    return int(_app_mod.authm.verify_token(headers["Authorization"][7:])["uid"])


def _audit_rows(action: str = "record_delete"):
    """读隔离审计库（conftest 模块级设置 GEA_AUDIT_DB；零写现网库）。"""
    db = Path(os.environ["GEA_AUDIT_DB"])
    if not db.exists():
        return []
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM audit_event WHERE action=? ORDER BY id", (action,)).fetchall()]
    finally:
        conn.close()


def _given_pass(client, owner_headers, tid: str, reason: str = "") -> None:
    """把记录推到「已复核定稿」：submit（PENDING_REVIEW）→ review verdict=pass。"""
    r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", json={}, headers=owner_headers)
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                    json={"verdict": "pass", "comment": reason} if reason
                    else {"verdict": "pass"}, headers=owner_headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED", r.text


# ====== 1：正常批量删 2 条 ======

def test_g2_delete_two_records_success(auth_headers, users_db):
    """两条记录批量硬删：返回 deleted=2；JSON/表行/标签/修改留档全清；
    /records 不再含；同批未选的第三条记录保留。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    t1 = _mk_task(client, auth_headers, pid, pt["id"], tags=["坡脚", "危岩"])
    t2 = _mk_task(client, auth_headers, pid, pt["id"], tags=["裂缝"])
    t3 = _mk_task(client, auth_headers, pid, pt["id"], tags=["保留"])
    # 给 t1 造一条 record_revisions 留档（PATCH record 是唯一写入口）
    r = client.patch(f"/api/v2/analysis-tasks/{t1}/record",
                     json={"urgency": "E2"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert _sql(users_db, "SELECT id FROM record_revisions WHERE task_id=?", (t1,))
    try:
        r = client.delete(_del_url(pid), params={"task_ids": f"{t1},{t2}"},
                          headers=auth_headers)
        assert r.status_code == 200, (r.status_code, r.text)
        body = r.json()
        assert set(body) == {"ok", "deleted", "skipped"}, body   # 契约键面（无多余字段）
        assert body["ok"] is True and body["deleted"] == 2, body
        assert body["skipped"] == [], body
        # task JSON 物理消失
        assert not _task_file(t1).exists() and not _task_file(t2).exists()
        assert _task_file(t3).exists()
        # users.db 三表全清（含 record_tags / record_revisions）
        for tid in (t1, t2):
            assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?",
                        (tid,)) == [], tid
            assert _sql(users_db, "SELECT tag FROM record_tags WHERE task_id=?",
                        (tid,)) == [], tid
            assert _sql(users_db, "SELECT id FROM record_revisions WHERE task_id=?",
                        (tid,)) == [], tid
        assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?",
                    (t3,)), "未选中的记录不得被删"
        assert _sql(users_db, "SELECT tag FROM record_tags WHERE task_id=?",
                    (t3,)), "未选中记录的标签不得被删"
        # /records 不再含这两条
        r = client.get(_del_url(pid), headers=auth_headers)
        assert r.status_code == 200, r.text
        ids = {rec["task_id"] for rec in r.json()["records"]}
        assert ids == {t3}, ids
        assert r.json()["total"] == 1
        # 逐条详情也 404（JSON 已删 + 索引行已删）
        assert client.get(f"/api/v2/analysis-tasks/{t1}",
                          headers=auth_headers).status_code == 404
    finally:
        for tid in (t3,):
            p = _task_file(tid)
            if p.exists():
                p.unlink()


def test_g2_delete_is_idempotent_by_404(auth_headers, users_db):
    """重复删同一条：第二次 404（行已不存在，不可见即 404）——不静默成功。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    t1 = _mk_task(client, auth_headers, pid, pt["id"])
    try:
        r = client.delete(_del_url(pid), params={"task_ids": t1}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, r.text
        r2 = client.delete(_del_url(pid), params={"task_ids": t1}, headers=auth_headers)
        assert r2.status_code == 404, (r2.status_code, r2.text)
    finally:
        p = _task_file(t1)
        if p.exists():
            p.unlink()


# ====== 2：定稿闸门 ======

def test_g2_finalized_record_rejected_409_and_batch_not_applied(auth_headers, users_db):
    """含定稿记录的批次整批 409：detail=中文原因 + 列出不可删 task_id；
    code='frozen' + task_ids 数组；同批未定稿记录不删、JSON 未动。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    t_pass = _mk_task(client, auth_headers, pid, pt["id"])
    t_open = _mk_task(client, auth_headers, pid, pt["id"])
    _given_pass(client, auth_headers, t_pass, reason="复核通过")
    try:
        r = client.delete(_del_url(pid), params={"task_ids": f"{t_open},{t_pass}"},
                          headers=auth_headers)
        assert r.status_code == 409, (r.status_code, r.text)
        body = r.json()
        assert body.get("code") == "frozen", body
        assert body.get("task_ids") == [t_pass], body
        assert "定稿" in body["detail"] and t_pass in body["detail"], body["detail"]
        assert t_open not in body["detail"], "只列不可删的 task_id"
        # 整批拒绝：未定稿的那条也不能被删
        assert _task_file(t_open).exists() and _task_file(t_pass).exists()
        assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id IN (?,?)",
                    (t_open, t_pass)), "409 时不得删任何行"
    finally:
        for tid in (t_open, t_pass):
            p = _task_file(tid)
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("DELETE FROM project_tasks WHERE task_id IN (?,?)", (t_open, t_pass))
            conn.execute("DELETE FROM review_records WHERE task_id IN (?,?)", (t_open, t_pass))
            conn.commit()
        finally:
            conn.close()


def test_g2_returned_record_is_deletable(auth_headers, users_db):
    """verdict='return' 的 RETURNED 记录不入锁（20_docs/…:425）：创建者可删。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    assert client.post(f"/api/v2/analysis-tasks/{tid}/submit", json={},
                       headers=auth_headers).status_code == 200
    r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                    json={"verdict": "return", "reason": "图不清"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        assert not _task_file(tid).exists()
        # review_records 先快照进审计、随后随任务同删（20_docs/…:510）
        assert _sql(users_db, "SELECT id FROM review_records WHERE task_id=?", (tid,)) == []
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_g2_finalized_gate_survives_latest_round_null(auth_headers, users_db):
    """边界（盘点 gap #2）：直插一条更晚的 NULL verdict 轮次后，「最新一轮」不再是
    pass——`has_pass_review` 会返回 False，但删除闸门取严（任一轮 pass 即定稿），
    仍必须 409（绝不把已定稿记录变回可删）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    _given_pass(client, auth_headers, tid)
    # 直插第 2 轮（verdict NULL）：模拟「解冻重提/直插库」把最新一轮变回未决
    am = _app_mod.authm
    rec = am.add_review_record(tid, submitted_by=_uid(auth_headers))
    assert rec["round"] == 2
    assert am.latest_review_record(tid)["verdict"] is None
    assert am.has_pass_review(tid) is False, "构造前提：最新一轮已非 pass"
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 409, (r.status_code, r.text)
        assert r.json().get("task_ids") == [tid], r.text
        assert _task_file(tid).exists()
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("DELETE FROM review_records WHERE task_id=?", (tid,))
            conn.execute("DELETE FROM project_tasks WHERE task_id=?", (tid,))
            conn.commit()
        finally:
            conn.close()


# ====== 3：权限 ======

def test_g2_member_cannot_delete_others_record_403(auth_headers, users_db):
    """member 删他人记录 → 403（记录与 JSON 均在）；本人删自己的 → 200；
    项目 owner 删 member 的记录 → 200（remove_member 同款 owner/admin 治理口径，
    端点 docstring 已登记）。"""
    client = TestClient(_app_mod.app)
    author = _mk_user("g2author_")
    other = _mk_user("g2other_")
    pid = _mk_project(client, auth_headers)          # auth_headers = project owner
    _add_member(users_db, pid, author.id)
    _add_member(users_db, pid, other.id)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, author.headers, pid, pt["id"], tags=["他人记录"])
    tid_owner = _mk_task(client, author.headers, pid, pt["id"], tags=["owner治理"])
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=other.headers)
        assert r.status_code == 403, (r.status_code, r.text)
        assert "author" in r.json()["detail"] or "owner" in r.json()["detail"], r.text
        assert _task_file(tid).exists(), "403 不得删 JSON"
        assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?",
                    (tid,)), "403 不得删索引行"
        # owner 删 member 的记录 → 200（治理口径）
        r = client.delete(_del_url(pid), params={"task_ids": tid_owner},
                          headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        # 作者本人可删
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=author.headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
    finally:
        for t in (tid, tid_owner):
            p = _task_file(t)
            if p.exists():
                p.unlink()


def test_g2_admin_can_delete_others_record(auth_headers, users_db):
    """全局 admin 可删他人记录（与既有 remove_member「admin 可治理」口径一致，
    端点 docstring 登记；admin 不是项目成员也放行）。"""
    client = TestClient(_app_mod.app)
    author = _mk_user("g2adm_auth_")
    admin = _mk_user("g2adm_root_", role="admin")
    pid = _mk_project(client, auth_headers)
    _add_member(users_db, pid, author.id)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, author.headers, pid, pt["id"])
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=admin.headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        assert not _task_file(tid).exists()
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_g2_non_member_and_cross_project_404(auth_headers, users_db):
    """非成员 → 404（不泄漏存在性）；跨项目 task_id → 404（不区分成因）。"""
    client = TestClient(_app_mod.app)
    outsider = _mk_user("g2outsider_")
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    pid2 = _mk_project(client, auth_headers)
    pt2 = _mk_point(client, auth_headers, pid2)
    tid2 = _mk_task(client, auth_headers, pid2, pt2["id"])
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=outsider.headers)
        assert r.status_code == 404, (r.status_code, r.text)
        assert _task_file(tid).exists()
        # 跨项目：用 pid 的项目删别的项目的 task_id
        r = client.delete(_del_url(pid), params={"task_ids": tid2}, headers=auth_headers)
        assert r.status_code == 404, (r.status_code, r.text)
        assert _task_file(tid2).exists()
    finally:
        for tid_ in (tid, tid2):
            p = _task_file(tid_)
            if p.exists():
                p.unlink()


def test_g2_soft_deleted_project_404_and_archived_403(auth_headers, users_db):
    """软删项目 404（require_project 口径）；archived 项目 403（只读）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    pid2 = _mk_project(client, auth_headers)
    pt2 = _mk_point(client, auth_headers, pid2)
    tid2 = _mk_task(client, auth_headers, pid2, pt2["id"])
    try:
        r = client.patch(f"/api/v2/projects/{pid2}", json={"status": "archived"},
                         headers=auth_headers)
        assert r.status_code == 200, r.text
        r = client.delete(_del_url(pid2), params={"task_ids": tid2}, headers=auth_headers)
        assert r.status_code == 403, (r.status_code, r.text)
        r = client.delete(f"/api/v2/projects/{pid}", headers=auth_headers)  # 软删
        assert r.status_code == 200, r.text
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 404, (r.status_code, r.text)
        assert _task_file(tid).exists(), "软删项目下不得删记录"
    finally:
        for tid_ in (tid, tid2):
            p = _task_file(tid_)
            if p.exists():
                p.unlink()


# ====== 4：参数非法 / 超限 400 ======

def test_g2_invalid_params_400(auth_headers, users_db):
    """缺 task_ids / 空串 / 纯逗号 → 400；>500 项 → 400；元素形态非法 → 400。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    url = _del_url(pid)
    # 缺参
    r = client.delete(url, headers=auth_headers)
    assert r.status_code == 400, (r.status_code, r.text)
    # 空串 / 纯逗号
    for raw in ("", ",", " , "):
        r = client.delete(url, params={"task_ids": raw}, headers=auth_headers)
        assert r.status_code == 400, (raw, r.status_code, r.text)
    # 超限 501 项
    many = ",".join(f"ts_g2dl{i}" for i in range(501))
    r = client.delete(url, params={"task_ids": many}, headers=auth_headers)
    assert r.status_code == 400 and "too many" in r.json()["detail"], (r.status_code, r.text)
    # 元素形态非法（含 '.' / 空格 / 超 64 字符）
    for bad in ("ts_ok.ts", "ts ok", "ts_" + "a" * 70):
        r = client.delete(url, params={"task_ids": f"ts_ok1,{bad}"}, headers=auth_headers)
        assert r.status_code == 400, (bad, r.status_code, r.text)
    # 500 项合法但不存在 → 404（上限本身放行）
    ids500 = ",".join(f"ts_g2dl{i}" for i in range(500))
    r = client.delete(url, params={"task_ids": ids500}, headers=auth_headers)
    assert r.status_code == 404, (r.status_code, r.text)


def test_g2_duplicate_ids_dedup_preserve_order(auth_headers, users_db):
    """重复 id 去重保序：`ts_a,ts_a,ts_b` → 只删两次请求里的两条，deleted=2。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    t1 = _mk_task(client, auth_headers, pid, pt["id"])
    t2 = _mk_task(client, auth_headers, pid, pt["id"])
    try:
        r = client.delete(_del_url(pid), params={"task_ids": f"{t1},{t1},{t2}"},
                          headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 2, (r.status_code, r.text)
        assert not _task_file(t1).exists() and not _task_file(t2).exists()
    finally:
        for tid in (t1, t2):
            p = _task_file(tid)
            if p.exists():
                p.unlink()


# ====== 5：留痕（audit_event） ======

def test_g2_audit_event_written_before_delete(auth_headers, users_db):
    """删除落 audit_event：actor='uid:{uid}'、target=pid、payload 含 uid/task_ids/
    13 列导出快照/复核留痕/修改留档（硬删后仍可查「谁删的、删了什么」）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid, note="坡脚")
    tid = _mk_task(client, auth_headers, pid, pt["id"], tags=["坡脚", "危岩"])
    r = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                     json={"urgency": "E3", "hazard": "危岩"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    before = len(_audit_rows())
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        rows = _audit_rows()
        assert len(rows) == before + 1, rows
        row = rows[-1]
        uid = int(_app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"])
        assert row["actor"] == f"uid:{uid}", row
        assert row["action"] == "record_delete"
        assert row["target"] == str(pid)
        payload = json.loads(row["payload"])
        assert payload["uid"] == uid and payload["project_id"] == pid, payload
        assert payload["task_ids"] == [tid], payload
        rec = payload["records"][0]
        assert rec["task_id"] == tid and rec["owner_uid"] == uid, rec
        assert rec["point_id"] == pt["id"] and rec["status"], rec
        # 13 列导出快照（列名逐字 = 常量）
        assert list(rec["export_row"]) == [
            "点位编号", "备注名", "经纬度", "点位状态", "判别人", "判别时间",
            "标签", "紧急等级", "灾种", "专业描述", "成因要点", "治理方案要点",
            "造价暂估"], list(rec["export_row"])
        assert rec["export_row"]["紧急等级"] == "E3", rec["export_row"]
        assert rec["export_row"]["灾种"] == "危岩", rec["export_row"]
        # 标签与修改留档（record_revisions 全仓无读面 → 唯一留档在此）
        assert [t["tag"] for t in rec["record_tags"]] == ["坡脚", "危岩"], rec["record_tags"]
        assert len(rec["record_revisions"]) == 1, rec["record_revisions"]
        assert "urgency" in rec["record_revisions"][0]["changes_json"]
        # 复核留痕快照字段（未定稿 → 空数组）
        assert rec["review_records"] == [], rec["review_records"]
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_g2_audit_payload_snapshots_review_records(auth_headers, users_db):
    """定稿记录被 409 拒绝时不写删除审计（fail-closed 面之外）；未定稿记录带
    review 轮次时快照含 round/verdict/submitted_by（删后仍可查复核结论）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    # submit 建一轮未决（verdict NULL），随后 create 新记录并删除以观察快照
    tid2 = _mk_task(client, auth_headers, pid, pt["id"])
    assert client.post(f"/api/v2/analysis-tasks/{tid}/submit", json={},
                       headers=auth_headers).status_code == 200
    try:
        before = len(_audit_rows())
        r = client.delete(_del_url(pid), params={"task_ids": tid2}, headers=auth_headers)
        assert r.status_code == 200, (r.status_code, r.text)
        assert len(_audit_rows()) == before + 1
        payload = json.loads(_audit_rows()[-1]["payload"])
        assert payload["records"][0]["review_records"] == []
        # 有未决轮次的记录：快照含 round=1、verdict=None
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200, (r.status_code, r.text)
        payload = json.loads(_audit_rows()[-1]["payload"])
        revs = payload["records"][0]["review_records"]
        assert len(revs) == 1 and revs[0]["round"] == 1 and revs[0]["verdict"] is None, revs
    finally:
        for t in (tid, tid2):
            p = _task_file(t)
            if p.exists():
                p.unlink()
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("DELETE FROM review_records WHERE task_id IN (?,?)", (tid, tid2))
            conn.commit()
        finally:
            conn.close()


# ====== 6：图片引用与物理文件 ======

def test_g2_image_refs_released_and_file_unlinked(auth_headers, users_db):
    """删除记录同步释放 image_refs 并 unlink 物理文件（引用计数归零）：
    真实 POST /uploads → 建单登记 → DELETE 记录 → 行消失、文件消失。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    blob = b"\xff\xd8\xff\xe0g2del" + uuid.uuid4().bytes
    r = client.post("/api/v2/uploads", headers=auth_headers,
                    files=[("files", ("g2del.jpg", io.BytesIO(blob), "image/jpeg"))])
    assert r.status_code == 200, r.text
    saved = r.json()["saved"][0]
    up_dir, stored_as, image_hash = (saved["task_id"], saved["stored_as"],
                                     saved["image_hash"])
    path = UPLOAD_DIR / up_dir / stored_as
    assert path.is_file()
    tid = _mk_task(client, auth_headers, pid, pt["id"], image_hashes=[image_hash])
    try:
        assert _sql(users_db, "SELECT id FROM image_refs WHERE task_id=?", (tid,)), \
            "建单应登记 image_refs"
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        assert _sql(users_db, "SELECT id FROM image_refs WHERE task_id=?", (tid,)) == []
        assert not path.exists(), "引用计数归零后物理文件应被 unlink"
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()
        if path.exists():
            path.unlink()
        if path.parent.is_dir() and not any(path.parent.iterdir()):
            path.parent.rmdir()


# ====== 7：硬删留底（22_backup/trash，9.7） ======

def test_g2_hard_delete_writes_restorable_trash_snapshot(auth_headers, users_db):
    """unlink 前把 task JSON 原文 + 元数据落 22_backup/trash/records-*：
    含 task_id/project_id/删除前 status/删除时间/操作人/原表行；快照可复制找回。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    before_raw = _task_file(tid).read_bytes()
    before_status = json.loads(before_raw.decode("utf-8"))["status"]
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        assert not _task_file(tid).exists(), "硬删后原 JSON 应消失"
        root = Path(os.environ["GEA_TRASH_DIR"])
        dirs = [d for d in root.glob("records-*") if d.is_dir()]
        assert len(dirs) == 1, f"应有且仅有一个留底批次目录: {dirs}"
        snap = dirs[0] / f"{tid}.json"
        assert snap.is_file(), "留底必须包含 task JSON"
        assert snap.read_bytes() == before_raw, "留底必须是 unlink 前的原文"
        meta = json.loads((dirs[0] / f"{tid}.meta.json").read_text(encoding="utf-8"))
        assert meta["task_id"] == tid and meta["project_id"] == pid, meta
        assert meta["status_before_delete"] == before_status, meta
        assert meta["deleted_at"], meta
        assert meta["deleted_by_uid"] == _uid(auth_headers), meta
        assert meta["project_task_row"]["task_id"] == tid, meta
        assert meta["retention_days"] == 7, meta
        # 可找回：复制回任务目录即恢复原文件（9.7 第 3 条）
        shutil.copy2(snap, _task_file(tid))
        assert json.loads(_task_file(tid).read_text(encoding="utf-8"))["task_id"] == tid
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_g2_trash_retention_prunes_only_expired_records_dirs(auth_headers, users_db):
    """留底保留 7 天（9.7）：只清过期的 records-* 目录；未过期目录与 migrate-*
    等其他留底不动。"""
    root = Path(os.environ["GEA_TRASH_DIR"])
    root.mkdir(parents=True, exist_ok=True)
    old = root / "records-20200101-000000-deadbeef"
    fresh = root / "records-20990101-000000-cafebabe"
    other = root / "migrate-older-than-7d"
    for d in (old, fresh, other):
        d.mkdir()
        (d / "keep.json").write_text("{}", encoding="utf-8")
    past = time.time() - 8 * 86400
    os.utime(old, (past, past))
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        assert not old.exists(), "超过 7 天的 records-* 留底应被清理"
        assert fresh.exists() and (fresh / "keep.json").exists(), "未到期留底不得删"
        assert other.exists() and (other / "keep.json").exists(), "非本端点留底不得删"
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_g2_trash_write_failure_is_fail_closed(auth_headers, users_db, monkeypatch):
    """留底写失败 → fail-closed：该条 skipped（含原因），JSON 与表行均不动；
    意图审计已写、结果审计如实记 skipped（不把「没删」记成「删了」）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    raw = _task_file(tid).read_bytes()

    def _boom(*a, **k):
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(_RECORD_ROUTES, "_trash_task_json", _boom)
    before_result = len(_audit_rows("record_delete_result"))
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200, (r.status_code, r.text)
        body = r.json()
        assert body["deleted"] == 0, body
        assert [s["task_id"] for s in body["skipped"]] == [tid], body
        assert "留底" in body["skipped"][0]["reason"], body
        # fail-closed：JSON 原文与索引行都还在
        assert _task_file(tid).read_bytes() == raw
        assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?", (tid,)), \
            "留底失败不得删表行"
        results = _audit_rows("record_delete_result")
        assert len(results) == before_result + 1, results
        payload = json.loads(results[-1]["payload"])
        assert payload["deleted"] == [] and payload["skipped"][0]["task_id"] == tid, payload
        assert payload["json_removed"] == [], payload
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


# ====== 8：锁内复检/表删异常的 503 与结果审计 ======

def test_g2_inlock_recheck_store_error_returns_503_with_unlinked_ids(
        auth_headers, users_db, monkeypatch):
    """锁内逐条复检抛 sqlite 异常 → 503（不裸 500），detail 列出已 unlink 的
    task_id；未 unlink 的 JSON 与两条表行都还在；结果审计带 error/aborted。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    t1 = _mk_task(client, auth_headers, pid, pt["id"])
    t2 = _mk_task(client, auth_headers, pid, pt["id"])
    orig = _RECORD_ROUTES._pa.finalized_task_ids
    calls = {"n": 0}

    def _flaky(task_ids):
        calls["n"] += 1
        # 第 1 次=批量预检；第 2 次=t1 锁内；第 3 次=t2 锁内 → 模拟探针的存储抖动
        if calls["n"] == 3:
            raise sqlite3.OperationalError("database is locked")
        return orig(task_ids)

    monkeypatch.setattr(_RECORD_ROUTES._pa, "finalized_task_ids", _flaky)
    before_result = len(_audit_rows("record_delete_result"))
    try:
        r = client.delete(_del_url(pid), params={"task_ids": f"{t1},{t2}"},
                          headers=auth_headers)
        assert r.status_code == 503, (r.status_code, r.text)
        detail = r.json()["detail"]
        assert t1 in detail and t2 not in detail, detail
        assert "database is locked" in detail, detail
        # t1 的 JSON 已 unlink；t2 未动；两条索引行都还在（表删未开始）
        assert not _task_file(t1).exists()
        assert _task_file(t2).exists()
        for tid in (t1, t2):
            assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?",
                        (tid,)), tid
        # 结果审计：deleted=[]、json_removed=[t1]、error/aborted 如实
        results = _audit_rows("record_delete_result")
        assert len(results) == before_result + 1, results
        payload = json.loads(results[-1]["payload"])
        assert payload["ok"] is False, payload
        assert payload["aborted"] == "finalized_recheck_store_error", payload
        assert payload["deleted"] == [] and payload["json_removed"] == [t1], payload
        assert "database is locked" in payload["error"], payload
    finally:
        p = _task_file(t2)
        if p.exists():
            p.unlink()
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("DELETE FROM project_tasks WHERE task_id IN (?,?)", (t1, t2))
            conn.commit()
        finally:
            conn.close()


def test_g2_row_delete_failure_rolls_back_and_reports_503(
        auth_headers, users_db, monkeypatch):
    """表删事务抛错 → 回滚后 503（JSON 已删、行仍在，detail 列出已 unlink 的 id），
    结果审计 rows_rolled_back=true、deleted=[]、json_removed 如实。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])

    def _boom(c, task_id):
        raise sqlite3.OperationalError("disk I/O error (simulated)")

    monkeypatch.setattr(_RECORD_ROUTES._pa, "delete_record_rows", _boom)
    before_result = len(_audit_rows("record_delete_result"))
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 503, (r.status_code, r.text)
        assert tid in r.json()["detail"], r.text
        assert not _task_file(tid).exists(), "unlink 在事务之前，已发生"
        assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?", (tid,)), \
            "事务回滚后行必须仍在"
        results = _audit_rows("record_delete_result")
        assert len(results) == before_result + 1, results
        payload = json.loads(results[-1]["payload"])
        assert payload["ok"] is False and payload["rows_rolled_back"] is True, payload
        assert payload["aborted"] == "record_rows_delete_failed", payload
        assert payload["deleted"] == [] and payload["json_removed"] == [tid], payload
        assert "disk I/O error" in payload["error"], payload
    finally:
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("DELETE FROM project_tasks WHERE task_id=?", (tid,))
            conn.commit()
        finally:
            conn.close()


# ====== 9：结果审计与意图审计成对（同 batch_id） ======

def test_g2_result_audit_pairs_with_intent(auth_headers, users_db):
    """成功删除写两条审计：record_delete（意图，删除前）+ record_delete_result
    （结果，同 batch_id），结果事件含实际 deleted/skipped/json_removed。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    before_intent = len(_audit_rows("record_delete"))
    before_result = len(_audit_rows("record_delete_result"))
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        intents = _audit_rows("record_delete")
        results = _audit_rows("record_delete_result")
        assert len(intents) == before_intent + 1, intents
        assert len(results) == before_result + 1, results
        i = json.loads(intents[-1]["payload"])
        o = json.loads(results[-1]["payload"])
        assert i["phase"] == "intent" and o["phase"] == "result", (i, o)
        assert i["batch_id"] == o["batch_id"] and i["batch_id"], (i, o)
        assert o["ok"] is True, o
        assert o["deleted"] == [tid] and o["json_removed"] == [tid], o
        assert o["skipped"] == [] and o["rows_rolled_back"] is False, o
        assert "error" in o and o["error"] is None, o
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_g2_result_audit_records_skip_when_inlock_recheck_finalizes(
        auth_headers, users_db, monkeypatch):
    """复现验收打回③a：预检后 review 在锁内把 B 判 pass → 200 deleted=1
    skipped=[B]；意图审计仍记请求面 [A,B]，结果审计记真实 deleted=[A]/
    skipped=[B]（同 batch_id），事后可区分「真删」与「跳过」。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    t1 = _mk_task(client, auth_headers, pid, pt["id"])
    t2 = _mk_task(client, auth_headers, pid, pt["id"])
    orig = _RECORD_ROUTES._pa.finalized_task_ids
    calls = {"n": 0}

    def _race(task_ids):
        calls["n"] += 1
        # 第 1 次=批量预检（均未定稿）；第 3 次=t2 锁内复检 → 模拟刚被 review pass
        if calls["n"] == 3 and list(task_ids) == [t2]:
            return [t2]
        return orig(task_ids)

    monkeypatch.setattr(_RECORD_ROUTES._pa, "finalized_task_ids", _race)
    try:
        r = client.delete(_del_url(pid), params={"task_ids": f"{t1},{t2}"},
                          headers=auth_headers)
        assert r.status_code == 200, (r.status_code, r.text)
        body = r.json()
        assert body["deleted"] == 1, body
        assert [s["task_id"] for s in body["skipped"]] == [t2], body
        assert "定稿" in body["skipped"][0]["reason"], body
        # A 真删；B 的 JSON 与表行都保留
        assert not _task_file(t1).exists()
        assert _task_file(t2).exists()
        assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?", (t1,)) == []
        assert _sql(users_db, "SELECT task_id FROM project_tasks WHERE task_id=?", (t2,))
        # 意图审计（请求面）vs 结果审计（真实结果）
        intent = json.loads(_audit_rows("record_delete")[-1]["payload"])
        result = json.loads(_audit_rows("record_delete_result")[-1]["payload"])
        assert intent["task_ids"] == [t1, t2], intent
        assert result["batch_id"] == intent["batch_id"], (intent, result)
        assert result["deleted"] == [t1] and result["json_removed"] == [t1], result
        assert [s["task_id"] for s in result["skipped"]] == [t2], result
        assert result["ok"] is True, result
    finally:
        p = _task_file(t2)
        if p.exists():
            p.unlink()
        conn = sqlite3.connect(str(users_db))
        try:
            conn.execute("DELETE FROM project_tasks WHERE task_id IN (?,?)", (t1, t2))
            conn.commit()
        finally:
            conn.close()


# ====== 10：意图审计与删除锁之间的并发写（第 2 轮打回③） ======

def test_g2_inlock_final_snapshot_captures_concurrent_edit_and_return(
        auth_headers, users_db, monkeypatch):
    """竞态回归（同款 hook）：意图审计生成后、删除持锁前，PATCH urgency=E2 +
    submit + review return 三个请求均 200；DELETE 必须在同一把任务锁内重读
    delete_records_snapshot/_review_records_for_tasks，把并发留痕写入
    record_delete_result.final_records 与该批 trash .meta.json——绝不无审计销毁
    复核退回结论与修改留档（20_docs/…:510/:553）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, pt["id"])
    orig = _RECORD_ROUTES._record_delete_audit_payload
    seen = {}

    def _hook(pid_, caller, ids, snap=None, batch_id=""):
        payload = orig(pid_, caller, ids, snap, batch_id)
        seen["intent"] = payload
        # 意图快照已生成、删除尚未持锁：此刻的并发写必须全部成功
        r1 = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                          json={"urgency": "E2"}, headers=auth_headers)
        r2 = client.post(f"/api/v2/analysis-tasks/{tid}/submit", json={},
                         headers=auth_headers)
        r3 = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                         json={"verdict": "return", "reason": "窗口内退回"},
                         headers=auth_headers)
        assert (r1.status_code, r2.status_code, r3.status_code) == (200, 200, 200), (
            r1.status_code, r1.text, r2.status_code, r2.text,
            r3.status_code, r3.text)
        return payload

    monkeypatch.setattr(_RECORD_ROUTES, "_record_delete_audit_payload", _hook)
    try:
        r = client.delete(_del_url(pid), params={"task_ids": tid}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["deleted"] == 1, (r.status_code, r.text)
        # 意图快照早于并发写（stale）：打回③的证据面
        intent_rec = seen["intent"]["records"][0]
        assert intent_rec["record_revisions"] == [], intent_rec
        assert intent_rec["review_records"] == [], intent_rec
        assert intent_rec["export_row"]["紧急等级"] == "—", intent_rec["export_row"]
        # 结果审计的锁内最终快照必须包含并发写留下的全部留痕
        result = json.loads(_audit_rows("record_delete_result")[-1]["payload"])
        assert result["deleted"] == [tid], result
        finals = result["final_records"]
        assert len(finals) == 1, finals
        fin = finals[0]
        assert fin["snapshot_phase"] == "in_lock", fin
        assert fin["status"] == "RETURNED", fin
        assert fin["export_row"]["紧急等级"] == "E2", fin["export_row"]
        revs = fin["review_records"]
        assert len(revs) == 1 and revs[0]["verdict"] == "return", revs
        assert revs[0]["reason"] == "窗口内退回", revs
        changes = fin["record_revisions"]
        assert len(changes) == 1 and "urgency" in changes[0]["changes_json"], changes
        # trash .meta.json 同源留底（删除前持久化）；原文 JSON 为最新状态
        root = Path(os.environ["GEA_TRASH_DIR"])
        dirs = [d for d in root.glob("records-*") if d.is_dir()]
        assert len(dirs) == 1, dirs
        meta = json.loads((dirs[0] / f"{tid}.meta.json").read_text(encoding="utf-8"))
        fs = meta["final_snapshot"]
        assert fs["export_row"]["紧急等级"] == "E2", fs["export_row"]
        assert fs["review_records"][0]["reason"] == "窗口内退回", fs
        raw = json.loads((dirs[0] / f"{tid}.json").read_text(encoding="utf-8"))
        assert raw["status"] == "RETURNED", raw
        assert raw["record"]["urgency"] == "E2", raw["record"]
        # 表行随硬删清空（预期），但复核与修改留痕已在审计/trash 中留底
        assert _sql(users_db, "SELECT id FROM review_records WHERE task_id=?", (tid,)) == []
        assert _sql(users_db, "SELECT id FROM record_revisions WHERE task_id=?", (tid,)) == []
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()
