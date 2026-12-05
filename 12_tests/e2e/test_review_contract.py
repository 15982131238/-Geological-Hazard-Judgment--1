"""
12_tests/e2e/test_review_contract.py - W2 submit/review 拆分与复核契约（验收 A4/A6）

覆盖工单 W2 ④⑤⑦ 的复核契约面：
- A4 五步可复现推进路径：create→QUEUED；cost-readiness（6 字段满足）→level=L2
  且 status 仍 QUEUED；submit→PENDING_PROFESSIONAL_REVIEW；review verdict=pass
  →COMPLETED 且 review_records 恰落 1 行（含 task_id/round/verdict/reason/reviewer_uid）
- A6 review 契约：非待审态→409；pass→COMPLETED；return+reason→RETURNED；
  return 缺 reason→400；verdict 非 pass/return（如 APPROVED，预留枚举位不写入）→400；
  未知字段→400；member 写 verdict→403（W2 无项目层，member 指非 owner_uid 的普通
  用户；决策 #26「member 含自己创建的记录→403」的项目语境随 W3 项目层收严）；
  owner/admin→200；review_records 行含 task_id/round/verdict/reason/reviewer_uid。

submit=write（创建者可提交自己记录）、review=manage（仅 owner/全局 admin），
verdict 映射唯一（决策 #42）：pass→COMPLETED、return→RETURNED。

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 统一提供）。完整测试由测试工程师补充，本文件为 W2 验收草稿。
"""
from __future__ import annotations
import json
import sqlite3
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"
_L2_FIELDS = ["region", "price_base_date", "quantity_basis",
              "treatment_options", "scale_reference", "parameters_confirmed"]


def _task_file(tid: str) -> Path:
    return TASK_DIR / f"{tid}.json"


def _create_task(client, headers) -> str:
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": ["w2rhash" + "0" * 58], "submitter_id": "w2tester"},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _point_id(client, headers, pid: int) -> int:
    """W2① 起「项目内建单必挂点位」：前置夹具建一个点位并返回其 id。"""
    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": 30.0, "lng": 103.0}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]["id"]


def _create_task_project(client, headers, pid: int) -> str:
    r = client.post("/api/v2/analysis-tasks",
                    json={"image_hashes": ["w2rphash" + "0" * 56], "submitter_id": "w2tester",
                          "project_id": pid, "point_id": _point_id(client, headers, pid)},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def _cleanup(*tids) -> None:
    for tid in tids:
        p = _task_file(tid)
        if p.exists():
            p.unlink()


def _mk_user(am, prefix: str, role: str = "user"):
    """隔离库内建已审批用户并签发令牌（admin 经 admin_update_user 提权）。"""
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W2-review-pass#2026", display_name="W2测试用户")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    if role == "admin":
        ok, msg = am.admin_update_user(uid, {"role": "admin"})
        assert ok, msg
    token = am.make_token(uid, am.normalize_role(role), name)
    return SimpleNamespace(id=uid, username=name, token=token,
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


def _mk_project(client, headers) -> int:
    """建项目（W3 起越权 403 语义面在项目上下文断言，见各用例 docstring）。"""
    r = client.post("/api/v2/projects",
                    json={"name": "w2r项目" + uuid.uuid4().hex[:8]}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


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


# ====== A4：五步可复现推进路径 ======

def test_a4_five_step_path_to_completed(auth_headers, users_db):
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        # 1) create → 恒 QUEUED
        assert client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()["status"] == "QUEUED"

        # 2) cost-readiness 6 字段满足 → level=L2，status 仍 QUEUED（业务端点不写状态）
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
                        json={"verdict": "pass", "comment": "复核通过"},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "COMPLETED"
        assert body["review"] == {"round": 1, "verdict": "pass", "reason": "", "comment": "复核通过"}

        # 5) review_records 恰落 1 行（submit 建行 + review 决断同轮更新，决策 #46）
        rows = _review_rows(users_db, tid)
        assert len(rows) == 1, rows
        row = rows[0]
        for col in ("task_id", "round", "verdict", "reason", "reviewer_uid"):
            assert col in row, (col, row)
        assert row["task_id"] == tid
        assert row["round"] == 1
        assert row["verdict"] == "pass"
        assert row["reason"] == ""
        # reviewer_uid 用令牌身份核对（auth_headers 对应用户）
        tok_uid = _app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"]
        assert row["reviewer_uid"] == int(tok_uid)
    finally:
        _cleanup(tid)


# ====== A6：review 契约 ======

def test_a6_non_pending_state_is_409(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        # QUEUED 非待审态 → 409（payload 合法、权限合法）
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review", json={"verdict": "pass"},
                        headers=auth_headers)
        assert r.status_code == 409, r.text
        # 走完一轮后 COMPLETED 亦非待审态 → 409
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review", json={"verdict": "pass"},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED"
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review", json={"verdict": "pass"},
                        headers=auth_headers)
        assert r.status_code == 409, r.text
    finally:
        _cleanup(tid)


def test_a6_pass_maps_to_completed_return_maps_to_returned(auth_headers):
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        # return + reason → RETURNED（reason 原样留痕）
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "return", "reason": "证据不足，补拍坡脚", "comment": "见图 3"},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "RETURNED"
        assert body["review"]["verdict"] == "return"
        assert body["review"]["reason"] == "证据不足，补拍坡脚"
        assert body["review"]["comment"] == "见图 3"

        # return 后可再 submit（RETURNED 不入锁），第二轮 pass → COMPLETED
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=auth_headers)
        assert r.status_code == 200 and r.json()["review"]["round"] == 2
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED"
    finally:
        _cleanup(tid)


def test_a6_review_payload_strict(auth_headers):
    """入参严格校验：verdict 仅 pass|return（APPROVED 系预留枚举位不写入）→ 400；
    verdict='return' 缺 reason → 400（决策 #45）；未知字段 → 400。"""
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        for bad in (
            {"verdict": "APPROVED"},                      # 预留词，不写入（决策 #42）
            {"verdict": "COMPLETED"},
            {"verdict": "Return"},                        # 大小写敏感
            {"verdict": "return"},                        # return 缺 reason
            {"verdict": "return", "reason": "   "},       # 空白 reason 等同缺失
            {"verdict": "pass", "extra": 1},              # 未知字段
            {"decision": "approve"},                      # 旧调用面：未知字段 + 缺 verdict
            {},
        ):
            r = client.post(f"/api/v2/analysis-tasks/{tid}/review", json=bad, headers=auth_headers)
            assert r.status_code == 400, (bad, r.text)
    finally:
        _cleanup(tid)


def test_a6_member_cannot_write_verdict_or_submit(auth_headers, users_db):
    """review=manage：member（项目内普通成员）写 verdict → 403；
    submit=write：member 提交他人记录 → 403。

    【W3 有意行为变更】W2 原以他人**个人**记录断言 403；W3 归属三元判定
    （决策 #14/#15）后他人个人记录一律 404（含 admin），本用例改在项目上下文
    断言（项目 active 成员可见→gate 放行，write/manage 细分在 handler）。"""
    am = _app_mod.authm
    member = _mk_user(am, "w2mem_")
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    _add_member(users_db, pid, member.id)
    tid = _create_task_project(client, auth_headers, pid)   # 创建者=项目 owner
    try:
        r = client.post(f"/api/v2/analysis-tasks/{tid}/submit", headers=member.headers)
        assert r.status_code == 403, r.text
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "pass"}, headers=member.headers)
        assert r.status_code == 403, r.text
    finally:
        _cleanup(tid)
        am.delete_user(member.id)


def test_a6_owner_and_admin_can_review(auth_headers, users_db):
    """个人任务创建者（=owner_uid）自记录 review → 200（W2 口径保留）；
    全局 admin 对**项目任务**（他人创建）→ 200。

    【W3 有意行为变更】W2 原断言「admin → 200（他人个人记录）」；W3 决策 #15
    后 admin 不可访问他人**个人**记录（404），故 admin 档改在项目上下文断言
    （项目任务 manage=项目 owner/全局 admin，决策 #26——member 含自己创建的
    记录写 verdict 仍 403，见 test_a6_member_cannot_write_verdict_or_submit）。
    个人任务自审自批残余风险随记录编辑/删除票与项目层使用逐步收窄。
    """
    am = _app_mod.authm
    admin = _mk_user(am, "w2adm_", role="admin")
    other = _mk_user(am, "w2own_")
    client = TestClient(_app_mod.app)
    tid_owner = _create_task(client, auth_headers)   # owner = auth_headers 用户（个人任务）
    pid = _mk_project(client, other.headers)
    tid_other = _create_task_project(client, other.headers, pid)  # other 的项目任务
    try:
        # owner → 200
        assert client.post(f"/api/v2/analysis-tasks/{tid_owner}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid_owner}/review",
                        json={"verdict": "pass"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED", r.text

        # admin → 200（他人项目记录，全局 admin 旁路）
        assert client.post(f"/api/v2/analysis-tasks/{tid_other}/submit",
                           headers=other.headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid_other}/review",
                        json={"verdict": "return", "reason": "需补证据"},
                        headers=admin.headers)
        assert r.status_code == 200 and r.json()["status"] == "RETURNED", r.text
    finally:
        _cleanup(tid_owner, tid_other)
        am.delete_user(admin.id)
        am.delete_user(other.id)


def test_a6_review_records_row_fields(auth_headers, users_db):
    """A6 复核留痕字段：review_records 行含 task_id/round/verdict/reason/reviewer_uid。"""
    am = _app_mod.authm
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        r = client.post(f"/api/v2/analysis-tasks/{tid}/review",
                        json={"verdict": "return", "reason": "坡脚裂缝未覆盖"},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        rows = _review_rows(users_db, tid)
        assert len(rows) == 1, rows
        row = rows[0]
        for col in ("task_id", "round", "verdict", "reason", "reviewer_uid", "created_at"):
            assert col in row, (col, row)
        assert row["task_id"] == tid and row["round"] == 1
        assert row["verdict"] == "return" and row["reason"] == "坡脚裂缝未覆盖"
        tok_uid = am.verify_token(auth_headers["Authorization"][7:])["uid"]
        assert row["reviewer_uid"] == int(tok_uid)
    finally:
        _cleanup(tid)


# ====== review-history（方案 5.5，评审 #20） ======

def test_review_history_rounds_desc_and_finalized(auth_headers):
    """GET …/review-history：round 倒序返回各轮 8 字段（round/submitted_by/
    submitted_at/verdict/reason/comment/reviewer_uid/reviewed_at），finalized
    =最新一轮 verdict='pass'（方案 5.4 绿标判据，禁用 status 代指）。"""
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        # 第 1 轮 return → 第 2 轮 pass
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/v2/analysis-tasks/{tid}/review",
                           json={"verdict": "return", "reason": "补坡脚照片"},
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/v2/analysis-tasks/{tid}/review",
                           json={"verdict": "pass", "comment": "定稿"},
                           headers=auth_headers).status_code == 200
        r = client.get(f"/api/v2/analysis-tasks/{tid}/review-history", headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["task_id"] == tid
        assert body["finalized"] is True
        reviews = body["reviews"]
        assert [x["round"] for x in reviews] == [2, 1], reviews   # round 倒序（方案 5.5）
        for x in reviews:
            for col in ("round", "submitted_by", "submitted_at", "verdict",
                        "reason", "comment", "reviewer_uid", "reviewed_at"):
                assert col in x, (col, x)
        assert reviews[0]["verdict"] == "pass" and reviews[0]["comment"] == "定稿"
        assert reviews[1]["verdict"] == "return" and reviews[1]["reason"] == "补坡脚照片"
        tok_uid = _app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"]
        assert reviews[0]["submitted_by"] == int(tok_uid)
        assert reviews[0]["reviewer_uid"] == int(tok_uid)
    finally:
        _cleanup(tid)


def test_review_history_finalized_false_and_missing_404(auth_headers):
    """RETURNED（最新一轮非 pass）→ finalized=False；任务不存在 → 404。"""
    client = TestClient(_app_mod.app)
    tid = _create_task(client, auth_headers)
    try:
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/v2/analysis-tasks/{tid}/review",
                           json={"verdict": "return", "reason": "补证据"},
                           headers=auth_headers).status_code == 200
        body = client.get(f"/api/v2/analysis-tasks/{tid}/review-history",
                          headers=auth_headers).json()
        assert body["finalized"] is False
        assert len(body["reviews"]) == 1
        r = client.get("/api/v2/analysis-tasks/w2rh_no_such/review-history", headers=auth_headers)
        assert r.status_code == 404, r.text
    finally:
        _cleanup(tid)


# ====== 专业核查标记（决策 #44 两条件，评审 #24） ======

def test_submit_professional_marker_targets_pending_professional(auth_headers):
    """无需 L2：创建者标记「需专业核查」（create 顶层字段或 metadata 承载，
    或 submit 入参 {needs_professional_review: true}）即进
    PENDING_PROFESSIONAL_REVIEW；无标记 → PENDING_REVIEW。"""
    client = TestClient(_app_mod.app)
    tids = []
    try:
        for body in (
            {"image_hashes": ["w2pm1" + "0" * 59], "submitter_id": "w2tester",
             "needs_professional_review": True},                        # create 顶层
            {"image_hashes": ["w2pm2" + "0" * 59], "submitter_id": "w2tester",
             "metadata": {"needs_professional_review": True}},          # create metadata
            {"image_hashes": ["w2pm3" + "0" * 59], "submitter_id": "w2tester"},
        ):
            r = client.post("/api/v2/analysis-tasks", json=body, headers=auth_headers)
            assert r.status_code == 200, r.text
            tids.append(r.json()["task_id"])
        r = client.post(f"/api/v2/analysis-tasks/{tids[0]}/submit", headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "PENDING_PROFESSIONAL_REVIEW", r.text
        r = client.post(f"/api/v2/analysis-tasks/{tids[1]}/submit", headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "PENDING_PROFESSIONAL_REVIEW", r.text
        # submit 入参标记
        r = client.post(f"/api/v2/analysis-tasks/{tids[2]}/submit",
                        json={"needs_professional_review": True}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "PENDING_PROFESSIONAL_REVIEW", r.text
        # 无标记反例 → PENDING_REVIEW
        tid_plain = _create_task(client, auth_headers)
        tids.append(tid_plain)
        r = client.post(f"/api/v2/analysis-tasks/{tid_plain}/submit", headers=auth_headers)
        assert r.status_code == 200 and r.json()["status"] == "PENDING_REVIEW", r.text
    finally:
        _cleanup(*tids)
