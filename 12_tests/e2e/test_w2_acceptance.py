"""
12_tests/e2e/test_w2_acceptance.py - W2 验收 A1-A9 独立判定

对「任务状态写入面锁死 + submit/review 拆分与复核契约」逐条给出可独立判定的
断言（不依赖 test_status_lock.py / test_review_contract.py 两份草稿）：
- A1 create 服务端强制 QUEUED（传 status!=QUEUED → 400，含大小写/空白/None 边界）
- A2 PATCH status 仅 CANCELLED（白名单词 403、非白名单 400、CANCELLED 200）
- A3 四业务端点调用前后 status 不变（QUEUED 与 RETURNED 两种基线），且业务数据落盘
- A4 五步可复现推进路径（create→cost-readiness L2→submit→pass→review_records 1 行）
- A5 submit 源态：7 态可发起 200、待审两态/CANCELLED → 409
  【偏离方案 4.7，产出链票落地后收窄】方案 4.7 口径={GENERATING_REPORT, COMPLETED,
  RETURNED, FAILED}；W2 废止三业务端点状态写入后、产出链票（决策 #41）落地前
  无人能产生 GENERATING_REPORT，按方案口径 submit 将不可达，故本期多放
  QUEUED/ANALYZING/WAITING_FOR_USER_INPUT 三态，产出链票落地后收窄
  （app_v2._SUBMITTABLE 注释同文）。
- A6 review 契约：verdict 映射唯一（pass→COMPLETED、return→RETURNED）、
  严格入参、非待审 409、member 403、owner/admin 200、review_records 多轮留痕
- A7 pass 锁：判据=最新一轮 review_records.verdict='pass'（禁用 status 代指）
- A8 契约破坏点四处已随实现改造（存量测试静态判定）
- A9 并发交叉写无撕裂、project_tasks.status 一致（表存在时）

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 统一提供）；全程规则化端点 + 合成 image_hashes，不触真实模型。
"""
from __future__ import annotations
import json
import sqlite3
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w2acc", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w2acc"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"
_L2_FIELDS = ["region", "price_base_date", "quantity_basis",
              "treatment_options", "scale_reference", "parameters_confirmed"]
_WHITELIST_NON_CANCELLED = ["QUEUED", "ANALYZING", "WAITING_FOR_USER_INPUT",
                            "GENERATING_REPORT", "PENDING_REVIEW",
                            "PENDING_PROFESSIONAL_REVIEW", "RETURNED",
                            "APPROVED", "COMPLETED", "FAILED"]


def _task_file(tid: str) -> Path:
    return TASK_DIR / f"{tid}.json"


def _point_id(client: TestClient, headers, pid: int) -> int:
    """W2① 起「项目内建单必挂点位」：前置夹具建一个点位并返回其 id
    （本文件断言不涉点位数，仅满足建单契约）。"""
    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": 30.0, "lng": 103.0}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]["id"]


def _create(client, headers, **extra) -> str:
    payload = {"image_hashes": ["w2ah" + uuid.uuid4().hex[:12] + "0" * 47],
               "submitter_id": "w2acc"}
    payload.update(extra)
    if payload.get("project_id") and not payload.get("point_id"):
        payload["point_id"] = _point_id(client, headers, payload["project_id"])   # W2①
    r = client.post("/api/v2/analysis-tasks", json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _cleanup(*tids) -> None:
    for tid in tids:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def _force_status(tid: str, status: str) -> None:
    """测试专用状态预置（API 已锁死写入面，仅 submit/review/PATCH(CANCELLED) 可改，
    A5 源态等前置只能直改 task JSON）。"""
    p = _task_file(tid)
    task = json.loads(p.read_text(encoding="utf-8"))
    task["status"] = status
    p.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")


def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W2-acc-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name,
                           headers={"Authorization": "Bearer " + token})


def _review_rows(users_db, tid: str) -> list:
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM review_records WHERE task_id=? ORDER BY round", (tid,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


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


# ====== A1：create 状态由服务端锁定 ======

def test_a1_create_status_server_controlled(auth_headers, v2_user):
    client = TestClient(_app_mod.app)
    tids = []
    try:
        # 不传 status → 恒 QUEUED；owner_uid 由令牌派生
        tid = _create(client, auth_headers)
        tids.append(tid)
        task = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()
        assert task["status"] == "QUEUED"
        assert task["owner_uid"] == v2_user.id
        # 显式 QUEUED 等价不传
        tid2 = _create(client, auth_headers, status="QUEUED")
        tids.append(tid2)
        assert client.get(f"/api/v2/analysis-tasks/{tid2}",
                          headers=auth_headers).json()["status"] == "QUEUED"
        # 任何非精确 QUEUED 的 status 注入 → 400（拒绝而非忽略）
        for bad in ("COMPLETED", "ANALYZING", "queued", "QUEUED ", "", None):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": ["w2inj"], "status": bad},
                            headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
    finally:
        _cleanup(*tids)


# ====== A2：PATCH status 仅 CANCELLED ======

def test_a2_patch_status_cancelled_only(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        # 白名单词伪造 COMPLETED 等 → 403
        for word in _WHITELIST_NON_CANCELLED:
            r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": word},
                             headers=auth_headers)
            assert r.status_code == 403, (word, r.text)
        # 非白名单 → 400
        for bad in ("FOO", "draft", "cancelled", "", "COMPLETED ", None):
            r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": bad},
                             headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={}, headers=auth_headers)
        assert r.status_code == 400
        # CANCELLED → 200；终态再取消 → 409
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=auth_headers)
        assert r.status_code == 409, r.text
    finally:
        _cleanup(tid)


# ====== A3：四业务端点零 status 写入 ======

@pytest.mark.parametrize("src", ["QUEUED", "RETURNED"])
def test_a3_business_endpoints_do_not_write_status(auth_headers, src):
    """四端点（intake-split/questions/answer/additional-data/cost-readiness）
    在 QUEUED 与非 QUEUED（RETURNED）两种基线下调用前后 status 均不变，
    且业务数据照常落盘（只写业务数据）。"""
    client = TestClient(_app_mod.app)
    cases = [
        ("intake-split", {"description": "前天暴雨后掉石头", "location": "四川",
                          "capture_time": "2026-07-25"}),
        ("questions/answer", {"round": "r1", "answers": {"is_occurring": "yes_fast"}}),
        ("additional-data", {"provided_rainfall_mm_24h": 0}),
        ("cost-readiness", {"satisfied_fields": ["scale_reference"]}),
    ]
    for suffix, payload in cases:
        tid = _create(client, auth_headers)
        try:
            if src != "QUEUED":
                _force_status(tid, src)
            before = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"]
            assert before == src
            r = client.post(f"/api/v2/analysis-tasks/{tid}/{suffix}", json=payload,
                            headers=auth_headers)
            assert r.status_code == 200, (suffix, r.text)
            after = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"]
            assert after == before == src, (suffix, src, before, after)
            # 业务数据有落点（评审 #14：不写 status ≠ 不写业务字段，四端点逐一核对）
            task = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()
            if suffix == "intake-split":
                assert task.get("intake_split"), sorted(task.keys())
                assert len(task.get("intake_history") or []) == 1
            elif suffix == "questions/answer":
                assert (task.get("answered_questions") or {}).get("r1", {}).get("is_occurring") == "yes_fast"
                assert task.get("emergency_level_after_questions") == "E3"
            elif suffix == "additional-data":
                assert r.json()["additional_count"] >= 1
                assert len(task.get("additional_data") or []) == 1
            elif suffix == "cost-readiness":
                assert r.json()["level"] in ("L0", "L1", "L2")
                assert (task.get("cost_readiness") or {}).get("level") == r.json()["level"]
        finally:
            _cleanup(tid)


# ====== A4：五步可复现推进路径 ======

def test_a4_five_step_path_to_completed(auth_headers, users_db):
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        # 1) create → QUEUED
        assert client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"] == "QUEUED"
        # 2) cost-readiness 6 字段 → L2，status 不变
        r = client.post(f"/api/v2/analysis-tasks/{tid}/cost-readiness",
                        json={"satisfied_fields": _L2_FIELDS}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["level"] == "L2" and r.json()["ready"] is True
        assert client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"] == "QUEUED"
        # 3) submit → L2 命中专业项规则进 PENDING_PROFESSIONAL_REVIEW（决策 #44）
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "PENDING_PROFESSIONAL_REVIEW"
        assert body["review"]["round"] == 1 and body["review"]["submitted_at"]
        # 4) review verdict=pass → COMPLETED
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED", r.text
        # 5) review_records 恰落 1 行（submit 建行 + review 同轮回填，决策 #46）
        rows = _review_rows(users_db, tid)
        assert len(rows) == 1, rows
        row = rows[0]
        for col in ("task_id", "round", "verdict", "reason", "reviewer_uid"):
            assert col in row, (col, row)
        assert row["task_id"] == tid and row["round"] == 1 and row["verdict"] == "pass"
    finally:
        _cleanup(tid)


# ====== A5：submit 源态两分支 ======

_SUBMITTABLE_STATES = ["QUEUED", "ANALYZING", "WAITING_FOR_USER_INPUT",
                       "GENERATING_REPORT", "COMPLETED", "RETURNED", "FAILED"]
_BLOCKED_STATES = ["PENDING_REVIEW", "PENDING_PROFESSIONAL_REVIEW", "CANCELLED"]


@pytest.mark.parametrize("src", _SUBMITTABLE_STATES)
def test_a5_submittable_source_states(auth_headers, src):
    """7 态可发起 → 200 进 PENDING_REVIEW、round=1（偏离方案 4.7 的放宽见模块头）。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        _force_status(tid, src)
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200, (src, r.text)
        body = r.json()
        assert body["status"] == "PENDING_REVIEW"
        assert body["review"]["round"] == 1
    finally:
        _cleanup(tid)


@pytest.mark.parametrize("src", _BLOCKED_STATES)
def test_a5_blocked_source_states(auth_headers, src):
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        _force_status(tid, src)
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 409, (src, r.text)
    finally:
        _cleanup(tid)


# ====== A6：review 契约 ======

def test_a6_verdict_mapping_and_multiround_records(auth_headers, users_db):
    """verdict 映射唯一：pass→COMPLETED、return→RETURNED；退回再提交 round+1；
    review_records 多轮留痕互不覆盖。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "return", "reason": "证据不足"},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "RETURNED", r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200 and r.json()["review"]["round"] == 2
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED", r.text
        rows = _review_rows(users_db, tid)
        assert [row["round"] for row in rows] == [1, 2], rows
        assert [row["verdict"] for row in rows] == ["return", "pass"]
        assert rows[0]["reason"] == "证据不足"
    finally:
        _cleanup(tid)


def test_a6_review_strict_input_and_state_gate(auth_headers):
    """严格入参（决策 #45）：非法 verdict/未知字段/return 缺 reason → 400；
    非待审态 → 409。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        for bad in (
            {"verdict": "APPROVED"},                 # 预留枚举位，不写入（决策 #42）
            {"verdict": "COMPLETED"},
            {"verdict": "Pass"},                     # 大小写敏感
            {"verdict": "return"},                   # 缺 reason
            {"verdict": "return", "reason": "  "},   # 空白 reason 等同缺失
            {"verdict": "pass", "extra": 1},         # 未知字段
            {"decision": "approve"},                 # 旧调用面
            {},
        ):
            r = client.post(f"/api/v2/analysis-tasks/{tid}/review", json=bad, headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
        # 走完一轮后非待审态 → 409
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 409, r.text
    finally:
        _cleanup(tid)


def test_a6_member_403_owner_admin_200(auth_headers, users_db):
    """review=manage：项目内 member（非 owner/admin）→ 403；owner 与全局 admin → 200。

    【W3 有意行为变更】W2 原以他人**个人**记录断言「member 403、admin 200」；
    W3 归属三元判定（决策 #14/#15）后他人个人记录一律 404（含 admin），本用例
    改在项目上下文断言原语义面（项目任务 manage=项目 owner/全局 admin，决策 #26）。"""
    member = _mk_user("w2amem_")
    admin = _mk_user("w2aadm_", role="admin")
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/projects",
                    json={"name": "w2a项目" + uuid.uuid4().hex[:8]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    pid = r.json()["project"]["id"]
    _add_member(users_db, pid, member.id)
    tid = _create(client, auth_headers, project_id=pid)   # 创建者=项目 owner
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=member.headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "return", "reason": "补证据"},
                        headers=admin.headers)
        assert r.status_code == 200 and r.json()["status"] == "RETURNED", r.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)
        _app_mod.authm.delete_user(admin.id)


# ====== A7：pass 锁 ======

def test_a7_lock_criterion_is_verdict_not_status(auth_headers):
    """判据=最新一轮 review_records.verdict='pass'，禁用 status 代指：
    无留痕的 COMPLETED（伪造终态）仍可 submit。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        _force_status(tid, "COMPLETED")
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "PENDING_REVIEW"
    finally:
        _cleanup(tid)


def test_a7_pass_lock_blocks_content_and_resubmit(auth_headers):
    """pass 后：additional-data → 403、再 submit → 409、PATCH CANCELLED → 409（终态）。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED"
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data", json={"x": 1},
                        headers=auth_headers)
        assert r.status_code == 403, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 409, r.text
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/status", json={"status": "CANCELLED"},
                         headers=auth_headers)
        assert r.status_code == 409, r.text
    finally:
        _cleanup(tid)


def test_a7_returned_not_locked(auth_headers):
    """RETURNED 不入锁：return 后可改（additional-data 200）并再 submit 200（round+1）。"""
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "return", "reason": "补拍坡脚"},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "RETURNED"
        r = client.post(f"/api/v2/analysis-tasks/{tid}/additional-data", json={"x": 2},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200 and r.json()["review"]["round"] == 2
    finally:
        _cleanup(tid)


# ====== A8：契约破坏点四处已随实现改造（存量测试静态判定） ======

def test_a8_contract_breakers_updated_in_legacy_tests():
    """A8 定性口径（评审 #15）：本用例只是存量测试的静态文本匹配（防旧断言
    搬回来的防回潮探针），不是验收闭环本身——契约的运行时行为由 A3/A4/A6/A7
    实测覆盖，不得以本文件文本匹配代替行为验证。"""
    t_mini = (ROOT / "12_tests" / "e2e" / "test_miniapp_pipeline.py").read_text(encoding="utf-8")
    t_v21 = (ROOT / "12_tests" / "e2e" / "test_v2_1_pipeline.py").read_text(encoding="utf-8")
    # 站点①②：additional-data 后断言停留 QUEUED；review 走 submit+{verdict: pass}
    seg = t_mini.split("/additional-data", 1)[1].split("/submit", 1)[0]
    assert '== "QUEUED"' in seg, "additional-data 后应断言停留 QUEUED"
    assert '== "PENDING_REVIEW"' not in seg, "additional-data 后不得再断言 PENDING_REVIEW"
    assert '"verdict": "APPROVED"' not in t_mini, "旧 verdict=APPROVED 调用面应废止"
    assert '"verdict": "pass"' in t_mini
    # 站点③：questions/answer 不再断言 GENERATING_REPORT，用例已更名
    assert "def test_questions_answer_updates_level_only(" in t_v21
    assert not any("assert" in ln and "GENERATING_REPORT" in ln for ln in t_v21.splitlines()), \
        "questions/answer 后不得再断言 GENERATING_REPORT"
    # 站点④：test_status_machine 改写为 cancelled_only
    assert "def test_status_machine_cancelled_only(" in t_v21
    assert "def test_status_machine(" not in t_v21


# ====== A9：并发交叉写无撕裂 ======

def test_a9_concurrent_cross_writes_no_tearing(auth_headers, users_db):
    """2 线程 × 25 次交叉写（additional-data + intake-split）：请求全部 200、
    JSON 可解析无撕裂、条数精确无丢写（评审 #11：_update_task 锁内读-改-写
    收口后 25 发 25 存）、status 保持 QUEUED、project_tasks.status 一致（表存在时）。
    """
    client = TestClient(_app_mod.app)
    tid = _create(client, auth_headers)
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

    def _writer(kind: str):
        try:
            tc = TestClient(_app_mod.app)
            for i in range(25):
                if kind == "a":
                    r = tc.post(f"/api/v2/analysis-tasks/{tid}/additional-data",
                                json={"seq": (kind, i)}, headers=auth_headers)
                else:
                    r = tc.post(f"/api/v2/analysis-tasks/{tid}/intake-split",
                                json={"description": f"并发{i}", "location": "", "capture_time": ""},
                                headers=auth_headers)
                if r.status_code != 200:
                    errors.append((kind, i, r.status_code))
        except Exception as e:  # noqa: BLE001 - 收集后统一断言
            errors.append((kind, "exc", repr(e)))

    threads = [threading.Thread(target=_writer, args=(k,)) for k in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert not errors, errors

    raw = _task_file(tid).read_text(encoding="utf-8")
    task = json.loads(raw)   # 无撕裂：可解析
    assert task["task_id"] == tid
    assert task["status"] == "QUEUED"
    entries = task.get("additional_data") or []
    assert len(entries) == 25, len(entries)   # 无丢写（评审 #11）：a 线程 25 发 25 存
    assert len(task.get("intake_history") or []) == 25, len(task.get("intake_history") or [])

    conn = sqlite3.connect(str(users_db))
    try:
        row = conn.execute("SELECT status FROM project_tasks WHERE task_id=?", (tid,)).fetchone()
    finally:
        conn.close()
    assert row is not None and row[0] == task["status"], (row, task["status"])
    _cleanup(tid)
