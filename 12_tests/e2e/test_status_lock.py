"""
12_tests/e2e/test_status_lock.py - W2 状态写入面锁死（验收 A1/A2/A3/A5/A7/A9）

覆盖工单 W2 ①②③⑤⑥⑦ 的可断言面：
- A1 create 强制服务端写 QUEUED（传 status!=QUEUED → 400，不传恒 QUEUED）
- A2 PATCH status 收窄仅 CANCELLED（白名单其他词 403、非白名单 400）
- A3 四业务端点（intake-split/questions/answer/additional-data/cost-readiness）
  调用前后 task JSON status 不变，且业务字段照常落盘（评审 #14：不写 status ≠
  不写业务数据）
- A5 submit 源态：7 态可发起 200，待审两态/CANCELLED → 409
  【偏离方案 4.7，产出链票落地后收窄】方案 4.7 可发起口径 =
  {GENERATING_REPORT, COMPLETED, RETURNED, FAILED}；W2 废止三业务端点状态写入后、
  产出链票（决策 #41，本期不做）落地前无人能产生 GENERATING_REPORT，按方案口径
  submit 将不可达——故本期放宽 QUEUED/ANALYZING/WAITING_FOR_USER_INPUT 三态，
  产出链票落地后收窄回方案口径（app_v2._SUBMITTABLE 注释同文）。
- A7 pass 锁：pass 后 additional-data 403、再 submit 409；RETURNED 不入锁
- A9 并发写：两线程交叉写 50 次后 JSON 可解析无撕裂、条数精确（无丢写，
  评审 #11：_update_task 锁内读-改-写收口）、project_tasks.status 与
  JSON status 一致（表存在时）

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 统一提供）。完整测试由测试工程师补充，本文件为 W2 验收草稿。
"""
from __future__ import annotations
import json
import sqlite3
import sys
import threading
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"


def _task_file(tid: str) -> Path:
    return TASK_DIR / f"{tid}.json"


def _point_id(client: TestClient, headers, pid: int) -> int:
    """W2① 起「项目内建单必挂点位」：前置夹具建一个点位并返回其 id
    （本文件断言不涉点位数，仅满足建单契约）。"""
    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": 30.0, "lng": 103.0}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]["id"]


def _create_task(client, headers, **extra) -> str:
    payload = {"image_hashes": ["w2hash" + "0" * 59], "submitter_id": "w2tester"}
    payload.update(extra)
    if payload.get("project_id") and not payload.get("point_id"):
        payload["point_id"] = _point_id(client, headers, payload["project_id"])   # W2①
    r = client.post("/api/v2/analysis-tasks", json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _force_status(tid: str, status: str) -> None:
    """测试专用状态预置：A5 需覆盖 API 无法到达的源态（状态写入面已锁死，
    仅 submit/review/PATCH(CANCELLED) 可改），只能直改 task JSON 作为前置条件。"""
    p = _task_file(tid)
    task = json.loads(p.read_text(encoding="utf-8"))
    task["status"] = status
    p.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")


def _add_member(users_db, pid, uid) -> None:
    """本期无邀请接口（W4 邀请票），成员行直插 project_members（隔离库）。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?, 'member', 'active', datetime('now'))", (pid, uid))
        conn.commit()
    finally:
        conn.close()


# ====== A1：create 强制 QUEUED ======

def test_a1_create_forces_queued(auth_headers):
    client = TestClient(_app_mod.app)
    tids = []
    try:
        # 不传 status → 恒 QUEUED
        tid = _create_task(client, auth_headers)
        tids.append(tid)
        assert client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"] == "QUEUED"
        # 显式传 QUEUED → 等价不传
        tid = _create_task(client, auth_headers, status="QUEUED")
        tids.append(tid)
        assert client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"] == "QUEUED"
        # 传 status != QUEUED → 400（拒绝而非忽略）
        for bad in ("COMPLETED", "ANALYZING", "PENDING_REVIEW", "cancelled"):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": ["w2h"], "status": bad}, headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
    finally:
        for tid in tids:
            p = _task_file(tid)
            if p.exists():
                p.unlink()


# ====== A2：PATCH status 收窄仅 CANCELLED ======

def test_a2_patch_status_cancelled_only(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        # 白名单内非 CANCELLED 的合法值 → 403（封死伪造 COMPLETED）
        for word in ("COMPLETED", "ANALYZING", "PENDING_REVIEW", "RETURNED", "APPROVED"):
            r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": word},
                             headers=auth_headers)
            assert r.status_code == 403, (word, r.text)
        # 非白名单词 → 400（参数非法；大小写敏感、缺字段同判）
        for bad in ("FOO", "", "draft", "IMAGE_CHECKING", "cancelled ", None):
            r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": bad},
                             headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={}, headers=auth_headers)
        assert r.status_code == 400
        # CANCELLED → 200
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text
        # 仅非终态可取消：已 CANCELLED 再取消 → 409
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=auth_headers)
        assert r.status_code == 409, r.text
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_a2_cancel_requires_creator_or_owner_admin(v2_user, auth_headers, users_db):
    """CANCELLED 触发者=创建者（write）/owner/admin（manage）：项目内他人 member → 403。

    【W3 有意行为变更】W2 原以他人**个人**任务断言 403；W3 归属三元判定后
    他人个人任务 404（决策 #14/#15），本用例改在项目上下文断言 403 语义面。"""
    am = _app_mod.authm
    other_name = "w2c_" + v2_user.username[-8:]
    ok, msg = am.register(other_name, "W2-cancel-pass#2026")
    assert ok, msg
    other_uid = next(u["id"] for u in am.list_users(search=other_name) if u["username"] == other_name)
    assert am.approve_user(other_uid, 0)
    other_headers = {"Authorization": "Bearer " + am.make_token(other_uid, "user", other_name)}
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/projects",
                    json={"name": "w2s项目" + uuid.uuid4().hex[:8]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    pid = r.json()["project"]["id"]
    _add_member(users_db, pid, other_uid)
    tid = _create_task(client, auth_headers, project_id=pid)
    try:
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=other_headers)
        assert r.status_code == 403, r.text
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()
        am.delete_user(other_uid)


# ====== A3：四业务端点不再写 status ======

@pytest.mark.parametrize("suffix,payload", [
    ("intake-split", {"description": "前天暴雨后掉石头", "location": "四川", "capture_time": "2026-07-25"}),
    ("questions/answer", {"round": "r1", "answers": {"is_occurring": "yes_fast"}}),
    ("additional-data", {"provided_rainfall_mm_24h": 0}),
    ("cost-readiness", {"satisfied_fields": ["scale_reference"]}),
])
def test_a3_business_endpoints_do_not_write_status(auth_headers, suffix, payload):
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        before = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"]
        r = client.post(f"/api/v2/analysis-tasks/{tid}/{suffix}", json=payload, headers=auth_headers)
        assert r.status_code == 200, r.text
        after = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"]
        assert after == before == "QUEUED", (suffix, before, after)
        # 业务数据照常落盘（评审 #14）：逐端点核对 task JSON 业务字段落点
        task = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()
        if suffix == "intake-split":
            assert task.get("intake_split"), sorted(task.keys())
            assert len(task.get("intake_history") or []) == 1
        elif suffix == "questions/answer":
            assert (task.get("answered_questions") or {}).get("r1", {}).get("is_occurring") == "yes_fast"
            assert task.get("emergency_level_after_questions") == "E3"
        elif suffix == "additional-data":
            assert len(task.get("additional_data") or []) == 1
        elif suffix == "cost-readiness":
            assert (task.get("cost_readiness") or {}).get("level") in ("L0", "L1", "L2")
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


# ====== A5：submit 源态（7 态可发起 / 待审两态+CANCELLED 409） ======

_SUBMITTABLE_STATES = [
    "QUEUED", "ANALYZING", "WAITING_FOR_USER_INPUT", "GENERATING_REPORT",
    "COMPLETED", "RETURNED", "FAILED",
]
_BLOCKED_STATES = ["PENDING_REVIEW", "PENDING_PROFESSIONAL_REVIEW", "CANCELLED"]


@pytest.mark.parametrize("src", _SUBMITTABLE_STATES)
def test_a5_submittable_source_states(auth_headers, src):
    """7 态可发起 submit → 200 进 PENDING_REVIEW。

    【偏离方案 4.7，产出链票落地后收窄】方案 4.7 口径 =
    {GENERATING_REPORT, COMPLETED, RETURNED, FAILED}；本期多放
    QUEUED/ANALYZING/WAITING_FOR_USER_INPUT 三态（产出链票落地前
    GENERATING_REPORT 无人可产生，按方案口径 submit 将不可达），详见模块头注释。
    """
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        _force_status(tid, src)
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200, (src, r.text)
        assert r.json()["status"] == "PENDING_REVIEW"
        assert r.json()["review"]["round"] == 1
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


@pytest.mark.parametrize("src", _BLOCKED_STATES)
def test_a5_blocked_source_states(auth_headers, src):
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        _force_status(tid, src)
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 409, (src, r.text)
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


# ====== A7：pass 锁 / RETURNED 不入锁 ======

def test_a7_pass_lock_blocks_additional_data_and_submit(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review", json={"verdict": "pass"},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED", r.text
        # pass 锁（判据=最新一轮 review_records.verdict='pass'，非 status）：
        # 内容冻结 → additional-data 403；再 submit 409
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data", json={"x": 1},
                        headers=auth_headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 409, r.text
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def test_a7_returned_not_locked(auth_headers):
    """RETURNED 记录不入锁：return 后创建者可改（additional-data 200）并再 submit 200。"""
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "return", "reason": "证据不足，补拍坡脚"},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "RETURNED", r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data", json={"x": 2},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "PENDING_REVIEW", r.text
        assert r.json()["review"]["round"] == 2  # 退回再提交 +1（决策 #45）
    finally:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


# ====== A9：并发写不撕裂 ======

def test_a9_concurrent_writes_no_tearing(auth_headers, users_db):
    """两线程交叉写 50 次（additional-data × 25 + intake-split × 25）后：
    task JSON 可解析无撕裂；project_tasks.status 与 JSON status 一致（表存在时）。"""
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    # 预置 project_tasks 索引行的 STALE status（验证 _write_task 钩子同步）。
    # 【W3 调整】create 已随 index_task 建行，这里只 UPDATE status——不得
    # INSERT OR REPLACE 抹掉 owner_uid/project_id，否则 W3 归属三元判定会把
    # 任务当未归属（gate 404）；无行时按 task JSON 补行（含 owner_uid）。
    conn = sqlite3.connect(str(users_db))
    try:
        has = conn.execute(
            "SELECT task_id FROM project_tasks WHERE task_id=?", (tid,)).fetchone()
        if has:
            conn.execute("UPDATE project_tasks SET status='STALE' WHERE task_id=?", (tid,))
        else:
            task0 = json.loads(_task_file(tid).read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO project_tasks(task_id, project_id, owner_uid, status, created_at)"
                " VALUES(?,?,?,?,datetime('now'))",
                (tid, task0.get("project_id"), int(task0.get("owner_uid") or 0), "STALE"))
        conn.commit()
    finally:
        conn.close()

    errors: list = []

    def _writer_a():
        try:
            for i in range(25):
                r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                                json={"seq": ("a", i)}, headers=auth_headers)
                if r.status_code != 200:
                    errors.append(("a", i, r.status_code))
        except Exception as e:  # noqa: BLE001 - 收集后统一断言
            errors.append(("a", "exc", repr(e)))

    def _writer_b():
        try:
            for i in range(25):
                r = client.post(f"/api/v2/analysis-tasks/{tid}/intake-split",
                                json={"description": f"第{i}次并发写", "location": "", "capture_time": ""},
                                headers=auth_headers)
                if r.status_code != 200:
                    errors.append(("b", i, r.status_code))
        except Exception as e:  # noqa: BLE001 - 收集后统一断言
            errors.append(("b", "exc", repr(e)))

    ta = threading.Thread(target=_writer_a)
    tb = threading.Thread(target=_writer_b)
    ta.start(); tb.start()
    ta.join(timeout=120); tb.join(timeout=120)
    assert not ta.is_alive() and not tb.is_alive(), "写线程未在超时内结束"
    assert not errors, errors

    # JSON 可解析无撕裂
    raw = _task_file(tid).read_text(encoding="utf-8")
    task = json.loads(raw)
    assert task["task_id"] == tid
    assert task["status"] == "QUEUED"  # 业务端点不写 status（A3）
    # 无丢写（评审 #11）：_update_task 锁内读-改-写收口后条数精确等于发射数
    assert len(task.get("additional_data") or []) == 25, len(task.get("additional_data") or [])
    assert len(task.get("intake_history") or []) == 25, len(task.get("intake_history") or [])

    # project_tasks.status 与 JSON status 一致（表存在时）
    conn = sqlite3.connect(str(users_db))
    try:
        row = conn.execute("SELECT status FROM project_tasks WHERE task_id=?", (tid,)).fetchone()
    finally:
        conn.close()
    assert row is not None
    assert row[0] == task["status"], (row[0], task["status"])

    p = _task_file(tid)
    if p.exists():
        p.unlink()
