# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_record_edit.py - W2 记录强制挂点位 + 标签 + 仅判别人可改 + 静默留档

覆盖工单 W2 十条验收（定稿 D1/D2/D4/D12/D13/D14/D15/D18、§一.5/§一.6、§四⑤⑥⑦；
目标澄清 L22、§三.5/8、§七.3/4）：

1. 建单挂点位：项目内缺 point_id → 400；带 point_id → 200 且 GET /points/{id} 查得到；
   点位不存在/跨项目 → 404；已废弃 → 409；缺 project_id 却传 point_id → 400；
   个人空间（project_id 缺省）仍可建（兼容口径）
2. 权限（D1/权限矩阵 L27/§七.1）：他成员改 A 的记录 → 403；**项目 owner** 改成员
   记录 → 403；**全局 admin** → 403；A 自己改 → 200、改完可见、再改 200；
   已复核定稿（pass）→ 403
3. 「改完直接生效、成员都能看见」（D2/§四⑥）：A PATCH 后 GET 任务 record.urgency/
   hazard 变更，GET /points/{id} 的 urgency 与 project_tasks 摘要列逐字一致
   （单点函数 project_auth.effective_record）。**本项为「部分满足」（W2 评审 #12）**：
   工单验收原文要求的 GET /records 与导出单元格一致性在 W3 落地前无端点可测，本期以
   「⑦ 写入口 → 单点函数 → 摘要列 → ②/④ 读侧」四处逐字一致的同源断言代替；W3 落地
   时必须新增「GET /records 与导出单元格 == effective_record/摘要列」断言。
4. 静默留档（D13/§一.5/§七.2）：修改接口与点位详情响应全文无「修改次数/修改历史/
   revision」；直读 record_revisions 可见 editor_uid/edited_at/字段前后值；
   professional_report 对象 PATCH 前后逐字节不变（人工修改不污染报告）
5. 固有属性（§一.6）：payload 传 owner_uid / created_at → 400
6. D14/D18 端到端（**经⑦路径，不直插索引行**）：PATCH urgency='E3' → GET /points
   该点 last_urgency == 'E3'；'E9'/非字符串 → 400
7. 标签（D4）：11 条或单条 21 字 → 400；写入后 record_tags 行与 task JSON
   record.tags 完全一致、重复标签去重；同内容重复 PATCH（diff 空）→ 200 且不新增
   revision 行（幂等）
8. 双写一致性（写序：表先写、JSON 后写）：monkeypatch 令 JSON 写失败 → 接口 5xx，
   record_tags/record_revisions/摘要列全部回到修改前
9. 摘要列口径（真相源）：新 schema 报告（hazard_type.primary /
   risk_assessment.urgency_level）→ 报告端点调用后摘要列与之逐字一致（并与
   16_scripts/migrate_v2_tasks.py 的 _summary_cols/_is_old_schema_report 等价性对
   照）；旧 schema 骨架报告（hazard_candidates/emergency_screening/cost_estimate）
   → 一律不派生、列保持 ''（禁止拿占位 E1 当真实等级）
10. 未知字段 → 400；空 payload → 200 无副作用

零出网：TestClient + 隔离 users 库（conftest users_db autouse），无模型调用、无外网；
所有 /api/v2 调用带 Authorization: Bearer 头。

**并发前提（W2 评审 #10）**：12_tests 与现网共用 17_运行数据/{tasks,uploads}，
conftest._clean_runtime_products 会删除「非本进程快照」的新增文件——同一工作树并发跑
两个 pytest（或有服务在同一目录写产物）会出现「任务 404」假失败。跑本文件/全量时须
独占工作区；进程级隔离（GEA_TASKS_DIR）已登记后续票（project_auth W2 登记段）。

**前端/ W3 约定（W2 评审 #12/#23/#24）**：三种空语义（tags:[] 清空 / 文本 '' 清覆盖层 /
不提交 urgency 键）；⑥ 对 finalized==true 隐藏修改入口并显示只读文案（后端 403
code='frozen' 兜底）；④/⑥ 空态提供「补充判定」入口直达⑦；⑥ 渲染键位集合须 ==
project_auth.RECORD_EDIT_SLOTS.ui_slots（本文件有静态断言用例）。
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

from fastapi import HTTPException
from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w2rec", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w2rec"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

_mig_spec = _u.spec_from_file_location(
    "migrate_w2rec", str(ROOT / "16_scripts" / "migrate_v2_tasks.py"))
_mig = _u.module_from_spec(_mig_spec); sys.modules["migrate_w2rec"] = _mig; _mig_spec.loader.exec_module(_mig)

TASK_DIR = ROOT / "17_运行数据" / "tasks"
_RECORD_FIELDS = ("tags", "urgency", "hazard", "description", "cause_summary",
                  "plan_summary", "cost_digest")
_SUMMARY_COLS = ("urgency", "hazard", "confidence", "risk_level", "summary_text",
                 "cost_tier", "desc_digest", "cause_digest", "plan_digest", "cost_digest")


# ====== 夹具 ======

def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W2-rec-pass#2026")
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
                    json={"name": name or ("w2rec项目" + uuid.uuid4().hex[:8])},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _mk_point(client, headers, pid, lat=30.1234, lng=103.5678, note=None) -> dict:
    body = {"lat": lat, "lng": lng}
    if note is not None:
        body["note_name"] = note
    r = client.post(f"/api/v2/projects/{pid}/points", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]


def _mk_task(client, headers, pid=None, point_id=None, **extra) -> dict:
    body = {"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47]}
    if pid is not None:
        body["project_id"] = pid
    if point_id is not None:
        body["point_id"] = point_id
    body.update(extra)
    r = client.post("/api/v2/analysis-tasks", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _add_member(users_db, pid, uid, role: str = "member") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?, 'active', datetime('now'))", (pid, uid, role))
        conn.commit()
    finally:
        conn.close()


def _sql(users_db, sql, args=()):
    conn = sqlite3.connect(str(users_db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _summary_row(users_db, tid) -> dict:
    return _sql(users_db, "SELECT " + ", ".join(_SUMMARY_COLS)
                + " FROM project_tasks WHERE task_id=?", (tid,))[0]


def _tags_in_table(users_db, tid) -> list:
    return [r["tag"] for r in _sql(users_db,
                                   "SELECT tag FROM record_tags WHERE task_id=? ORDER BY id",
                                   (tid,))]


def _revisions(users_db, tid) -> list:
    return _sql(users_db, "SELECT * FROM record_revisions WHERE task_id=? ORDER BY id", (tid,))


def _task_json(tid) -> dict:
    return json.loads((TASK_DIR / f"{tid}.json").read_text(encoding="utf-8"))


def _write_task_json(tid, mutate) -> None:
    p = TASK_DIR / f"{tid}.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    mutate(data)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _cleanup(*tids) -> None:
    for tid in tids:
        p = TASK_DIR / f"{tid}.json"
        if p.exists():
            p.unlink()


# ====== 1/10：建单挂点位（目标澄清 L22 / §七.3 / 定稿§四⑤ L128） ======

def test_w2_create_requires_point_and_validates_point(auth_headers, users_db):
    """项目内（project_id 非空）缺 point_id → 400；带 point_id → 200 且
    GET /points/{id} 能查到；点位不存在/跨项目 → 404；已废弃 → 409；
    缺 project_id 却传 point_id → 400；个人空间仍可建（兼容口径）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pid_b = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tids = []
    try:
        # 缺 point_id → 400（判别记录必须挂点位）
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                              "project_id": pid}, headers=auth_headers)
        assert r.status_code == 400, r.text
        assert "point_id" in r.text, r.text
        # 带 point_id → 200；task JSON 与索引行都落了 point_id；点位详情查得到
        task = _mk_task(client, auth_headers, pid, point["id"])
        tid = task["task_id"]
        tids.append(tid)
        assert task["point_id"] == point["id"], task
        assert _task_json(tid)["point_id"] == point["id"]
        assert _sql(users_db, "SELECT point_id FROM project_tasks WHERE task_id=?",
                    (tid,))[0]["point_id"] == point["id"]
        detail = client.get(f"/api/v2/projects/{pid}/points/{point['id']}",
                            headers=auth_headers).json()
        assert [r2["task_id"] for r2 in detail["records"]] == [tid], detail
        assert detail["point"]["task_count"] == 1, detail
        # 点位不存在 / 跨项目 → 404
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                              "project_id": pid, "point_id": 99999999}, headers=auth_headers)
        assert r.status_code == 404, r.text
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                              "project_id": pid_b, "point_id": point["id"]}, headers=auth_headers)
        assert r.status_code == 404, r.text
        # 已废弃点位 → 409
        assert client.post(f"/api/v2/projects/{pid}/points/{point['id']}/abandon",
                           headers=auth_headers).status_code == 200
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                              "project_id": pid, "point_id": point["id"]}, headers=auth_headers)
        assert r.status_code == 409, r.text
        # 缺 project_id 却传 point_id → 400；个人空间（无 point_id）仍可建
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                              "point_id": point["id"]}, headers=auth_headers)
        assert r.status_code == 400, r.text
        personal = _mk_task(client, auth_headers)
        tids.append(personal["task_id"])
        assert personal["project_id"] is None and personal["point_id"] is None, personal
        # 非成员对他人项目建单：404（身份先于 point_id 必填判定，既有用例口径不变）
        outsider = _mk_user("w2ro_")
        try:
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                                  "project_id": pid}, headers=outsider.headers)
            assert r.status_code == 404, r.text
        finally:
            _app_mod.authm.delete_user(outsider.id)
    finally:
        _cleanup(*tids)


# ====== 2：权限——仅判别人本人（D1/§七.1；owner/admin 亦 403） ======

def test_w2_record_edit_only_author(auth_headers, users_db):
    """他成员/项目 owner/全局 admin 改 A 的记录一律 403；A 自己改 200、改完可见、
    再改 200；已复核定稿（pass）→ 403。"""
    member_a = _mk_user("w2ra_")
    member_b = _mk_user("w2rb_")
    admin = _mk_user("w2radm_", role="admin")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)          # auth_headers = 项目 owner
        _add_member(users_db, pid, member_a.id)
        _add_member(users_db, pid, member_b.id)
        point = _mk_point(client, member_a.headers, pid)  # A 建点（W1 口径：各建自己的点）
        task = _mk_task(client, member_a.headers, pid, point["id"])
        tid = task["task_id"]
        url = f"/api/v2/analysis-tasks/{tid}/record"
        # 项目 owner（非判别人）→ 403；他成员 → 403；全局 admin → 403
        for hdrs in (auth_headers, member_b.headers, admin.headers):
            r = client.patch(url, json={"urgency": "E2"}, headers=hdrs)
            assert r.status_code == 403, (r.status_code, r.text)
        assert _revisions(users_db, tid) == [], "被拒的修改不得留痕"
        # A 本人 → 200；改完直接可见（GET 任务 record + 点位记录 urgency）
        r = client.patch(url, json={"urgency": "E3", "hazard": "危岩"},
                         headers=member_a.headers)
        assert r.status_code == 200, r.text
        assert r.json()["changed"] is True, r.json()
        assert set(r.json()) == {"task_id", "record", "changed"}, sorted(r.json())
        assert len(_revisions(users_db, tid)) == 1, _revisions(users_db, tid)
        got = client.get(f"/api/v2/analysis-tasks/{tid}", headers=member_a.headers).json()
        assert got["record"]["urgency"] == "E3" and got["record"]["hazard"] == "危岩", got["record"]
        # 项目成员（含 owner/admin）都能看见最新版（D2/§四⑥）
        for hdrs in (auth_headers, member_b.headers, admin.headers):
            seen = client.get(f"/api/v2/analysis-tasks/{tid}", headers=hdrs).json()
            assert seen["record"]["urgency"] == "E3", seen["record"]
        # 再改仍 200（可二次修改，D2）
        r = client.patch(url, json={"urgency": "E2"}, headers=member_a.headers)
        assert r.status_code == 200, r.text
        assert len(_revisions(users_db, tid)) == 2, _revisions(users_db, tid)
        # 已复核定稿（submit→review pass）→ 403（_ensure_not_frozen）
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/v2/analysis-tasks/{tid}/review",
                           json={"verdict": "pass"}, headers=auth_headers).status_code == 200
        r = client.patch(url, json={"urgency": "E4"}, headers=member_a.headers)
        assert r.status_code == 403, r.text
        _cleanup(tid)
    finally:
        for u in (member_a, member_b, admin):
            _app_mod.authm.delete_user(u.id)


# ====== 3/6：生效同源 + D14/D18 端到端（经⑦路径，不直插索引行） ======

def test_w2_edit_takes_effect_across_surfaces(auth_headers, users_db):
    """A 经 PATCH 改 urgency/hazard/description 后：GET 任务 record、GET /points 的
    last_urgency、project_tasks 摘要列、effective_record 单点函数四处逐字一致
    （⑦/④/⑧ 同源）；urgency 'E9'/非字符串 → 400（D14）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    task = _mk_task(client, auth_headers, pid, point["id"])
    tid = task["task_id"]
    try:
        # 编辑前：未判别 → 列表 last_urgency ''（灰）
        body = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        assert body["points"][0]["last_urgency"] == "", body
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                         json={"urgency": "E3", "hazard": "危岩",
                               "description": "坡脚岩体破碎，节理发育"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        # ① GET 任务 record（⑥ 取数面）
        rec = client.get(f"/api/v2/analysis-tasks/{tid}",
                         headers=auth_headers).json()["record"]
        assert set(rec) == set(_RECORD_FIELDS), sorted(rec)
        assert rec["urgency"] == "E3" and rec["hazard"] == "危岩", rec
        # ② GET /points 列表 + 详情（②/④ 取数面，D18 着色链路：不直插索引行）
        listing = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        assert listing["points"][0]["last_urgency"] == "E3", listing
        detail = client.get(f"/api/v2/projects/{pid}/points/{point['id']}",
                            headers=auth_headers).json()
        assert detail["records"][0]["urgency"] == "E3", detail
        assert detail["records"][0]["hazard"] == "危岩", detail
        # ③ project_tasks 摘要列（W3 筛选/导出取数面）
        cols = _summary_row(users_db, tid)
        assert cols["urgency"] == "E3" and cols["hazard"] == "危岩", cols
        assert cols["desc_digest"] == "坡脚岩体破碎，节理发育", cols
        # ④ 单点函数 = 上述各面（同源；W3 的 GET /records 与导出按工单同经此函数）
        pa = sys.modules.get("project_auth")
        assert pa is not None
        eff = pa.effective_record(_task_json(tid))
        assert (eff["urgency"], eff["hazard"], eff["description"]) == \
            ("E3", "危岩", "坡脚岩体破碎，节理发育"), eff
        assert eff["urgency"] == rec["urgency"] == cols["urgency"] == "E3"
        # D14：非白名单/非字符串 → 400，且不留痕
        for bad in ("E9", "e3", "", 3, None, ["E3"]):
            r = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                             json={"urgency": bad}, headers=auth_headers)
            assert r.status_code == 400, (bad, r.status_code, r.text)
        assert len(_revisions(users_db, tid)) == 1, _revisions(users_db, tid)
    finally:
        _cleanup(tid)


# ====== 4：静默留档 + 界面无痕（D13/§一.5/§七.2） ======

def test_w2_silent_audit_and_no_trace_in_responses(auth_headers, users_db):
    """修改接口与点位详情响应全文搜不到「修改次数/修改历史/revision」；直读
    record_revisions 可见 editor_uid/edited_at/字段前后值；professional_report
    对象 PATCH 前后逐字节不变。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    task = _mk_task(client, auth_headers, pid, point["id"])
    tid = task["task_id"]
    try:
        # 先落一份报告缓存（占位骨架），验证人工修改不污染报告
        client.get(f"/api/v2/analysis-tasks/{tid}/professional-report", headers=auth_headers)
        before = json.dumps(_task_json(tid).get("professional_report"), ensure_ascii=False,
                            sort_keys=True)
        assert before != "null", "报告缓存应已落盘"
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                         json={"urgency": "E1", "cause_summary": "坡面掉块",
                               "tags": ["坡脚"]}, headers=auth_headers)
        assert r.status_code == 200, r.text
        after = json.dumps(_task_json(tid).get("professional_report"), ensure_ascii=False,
                           sort_keys=True)
        assert after == before, "人工修改不得污染 professional_report"
        # 响应全文无修改痕迹字样（界面不显示，D13）
        # 评审 #15：四个响应先断 200 再搜词（500 短响应不得空过）+ 键面无 revision 痕迹
        resp_task = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers)
        resp_detail = client.get(f"/api/v2/projects/{pid}/points/{point['id']}",
                                 headers=auth_headers)
        resp_list = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers)
        for resp in (r, resp_task, resp_detail, resp_list):
            assert resp.status_code == 200, resp.text
        for resp in (resp_task,):
            assert "revision" not in resp.json(), sorted(resp.json())
            assert "record_revisions" not in resp.json(), sorted(resp.json())
        texts = [r.text, resp_task.text, resp_detail.text, resp_list.text]
        for text in texts:
            for word in ("修改次数", "修改历史", "revision", "changes_json", "edited_at"):
                assert word not in text, word
        # 后台留档可见（谁/何时/字段前后值）
        rev = _revisions(users_db, tid)
        assert len(rev) == 1, rev
        uid = int(_app_mod.authm.verify_token(auth_headers["Authorization"][7:])["uid"])
        assert int(rev[0]["editor_uid"]) == uid and rev[0]["edited_at"], rev
        changes = json.loads(rev[0]["changes_json"])
        assert changes["fields"]["urgency"] == {"before": "", "after": "E1"}, changes
        assert changes["fields"]["cause_summary"]["after"] == "坡面掉块", changes
        assert changes["tags_added"] == ["坡脚"] and changes["tags_removed"] == [], changes
    finally:
        _cleanup(tid)


# ====== 5/10：固有属性与 payload 边界（§一.6） ======

def test_w2_locked_fields_and_payload_boundaries(auth_headers, users_db):
    """owner_uid / created_at 传入 → 400（时间与判别人不可修改）；未知字段 → 400；
    空 payload → 200 无副作用（不落 revision/不改 JSON updated_at）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"])["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        for body in ({"owner_uid": 1}, {"created_at": "2026-01-01T00:00:00+0800"},
                     {"owner_uid": 1, "urgency": "E2"}):
            r = client.patch(url, json=body, headers=auth_headers)
            assert r.status_code == 400, (body, r.status_code, r.text)
        for body in ({"submitter_id": "x"}, {"point_id": 1}, {"nope": 1},
                     {"urgency": "E2", "unknown": 1}):
            r = client.patch(url, json=body, headers=auth_headers)
            assert r.status_code == 400, (body, r.status_code, r.text)
        # 空 payload：200、无副作用（幂等口径）
        before = _task_json(tid)
        r = client.patch(url, json={}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["changed"] is False, r.text
        assert r.json()["record"] == {f: ([] if f == "tags" else "") for f in _RECORD_FIELDS}
        assert _task_json(tid) == before
        assert _revisions(users_db, tid) == []
    finally:
        _cleanup(tid)


# ====== 7：标签（D4）+ 幂等 ======

def test_w2_tags_validation_consistency_and_idempotency(auth_headers, users_db):
    """tags 传 11 条或单条 21 字 → 400；写入后 record_tags 行与 task JSON
    record.tags 完全一致、重复标签去重；同内容重复 PATCH → 200 且不新增 revision。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"])["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        for bad in (["长" * 21], ["ok"] * 11, [1], [""], "坡脚", {"a": 1}):
            r = client.patch(url, json={"tags": bad}, headers=auth_headers)
            assert r.status_code == 400, (bad, r.status_code, r.text)
        r = client.patch(url, json={"tags": [" 坡脚 ", "危岩", "坡脚", "坡脚"]},
                         headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["record"]["tags"] == ["坡脚", "危岩"], r.json()
        assert _tags_in_table(users_db, tid) == ["坡脚", "危岩"]        # 去重 + 去空白
        assert _task_json(tid)["record"]["tags"] == ["坡脚", "危岩"]    # JSON 事实源一致
        detail = client.get(f"/api/v2/projects/{pid}/points/{point['id']}",
                            headers=auth_headers).json()
        assert detail["records"][0]["tags"] == ["坡脚", "危岩"], detail   # ④标签行取数面
        # 同内容重复 PATCH（含仅顺序不同，及「清空本就为空的字段」）→ 200、不新增
        # revision、表不变
        n_rev = len(_revisions(users_db, tid))
        for body in ({"tags": ["坡脚", "危岩"]}, {"tags": ["危岩", "坡脚"]},
                     {"description": ""}):
            r = client.patch(url, json=body, headers=auth_headers)
            assert r.status_code == 200, r.text
            assert r.json()["changed"] is False, (body, r.json())
        assert len(_revisions(users_db, tid)) == n_rev, _revisions(users_db, tid)
        # 删标签：差异行落库（记录保留可查语义由 record_tags 精确删实现）
        r = client.patch(url, json={"tags": ["坡脚"]}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert _tags_in_table(users_db, tid) == ["坡脚"], _tags_in_table(users_db, tid)
        assert _task_json(tid)["record"]["tags"] == ["坡脚"]
    finally:
        _cleanup(tid)


# ====== 8：双写一致性（表先写、JSON 后写；JSON 失败补偿） ======

def test_w2_dual_write_compensation_on_json_failure(auth_headers, users_db, monkeypatch):
    """monkeypatch 令 task JSON 写失败 → 接口 5xx，且 record_tags / record_revisions /
    摘要列全部回到修改前（不存在「内容已生效但无留档」，也不存在「留档有而内容未改」）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"],
                   tags=["原有标签"])["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        assert client.patch(url, json={"urgency": "E2"}, headers=auth_headers).status_code == 200
        tags_before = _tags_in_table(users_db, tid)
        rev_before = len(_revisions(users_db, tid))
        cols_before = _summary_row(users_db, tid)
        json_before = _task_json(tid)

        def _boom(_task):
            raise OSError("disk full (injected)")

        # 打桩点必须是被测 app 实例自己装载的 app_v2（其它测试模块会重新 exec
        # app.py 并覆盖 sys.modules["app_v2"]，故取 app.py 持有的 _app_v2）
        v2 = getattr(_app_mod, "_app_v2", None)
        assert v2 is not None and hasattr(v2, "_write_task"), "app_v2 应已装载"
        monkeypatch.setattr(v2, "_write_task", _boom, raising=True)
        r = client.patch(url, json={"urgency": "E4", "tags": ["新标签"],
                                    "description": "改动内容"},
                         headers=auth_headers)
        assert 500 <= r.status_code < 600, (r.status_code, r.text)
        monkeypatch.undo()
        # 表侧回到修改前
        assert _tags_in_table(users_db, tid) == tags_before, _tags_in_table(users_db, tid)
        assert len(_revisions(users_db, tid)) == rev_before, _revisions(users_db, tid)
        assert _summary_row(users_db, tid) == cols_before, _summary_row(users_db, tid)
        # JSON 未被写（内容未生效）
        assert _task_json(tid) == json_before
        # 恢复后可正常修改（补偿不留残障）
        r = client.patch(url, json={"urgency": "E4"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["changed"] is True, r.text
    finally:
        _cleanup(tid)


# ====== 9：摘要列口径（真相源 = 迁移侧） ======

_NEW_SCHEMA_REPORT = {
    "schema_version": "2.1.0",
    "summary": "该段公路内侧岩质陡坡存在危岩落石隐患，需专业核查。",
    "hazard_type": {"primary": "危岩", "confidence": 0.82},
    "risk_assessment": {"urgency_level": "E3", "overall_risk": "high"},
    "cost_assessment": {"cost_tier": "常规档",
                        "preliminary_estimate": {"low": 5, "high": 8}},
    "geological_narrative": "坡脚岩体破碎，节理发育。",
    "observations_summary": "坡面见掉块痕迹",
    "treatment_options": {"immediate_safety": ["设置警戒", "被动防护网"]},
}
_OLD_SCHEMA_REPORT = {
    "schema_version": "2.0.0",
    "hazard_candidates": [{"candidate_id": "HC-1", "name": "evidence_insufficient"}],
    "emergency_screening": {"level": "E1"},
    "cost_estimate": {"mode": "no_price"},
}


def test_w2_summary_cols_report_schema_rules_and_migration_equivalence(auth_headers,
                                                                      users_db):
    """新 schema 报告 → 报告端点调用后摘要列与之逐字一致，并与迁移侧
    _summary_cols 等价；旧 schema 骨架（占位）→ 一律不派生、列保持 ''（禁拿占位
    E1 当真实等级）。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"])["task_id"]
    try:
        # 口径等价性锁定（防与迁移侧漂移）：摘要列 + 旧 schema 判定逐字一致
        assert pa.report_summary_cols(_NEW_SCHEMA_REPORT) == \
            _mig._summary_cols(_NEW_SCHEMA_REPORT)
        for pr in (_NEW_SCHEMA_REPORT, _OLD_SCHEMA_REPORT, {}, None,
                   {"hazard_type": {"primary": "滑坡"}}):
            assert pa.is_placeholder_report(pr) == _mig._is_old_schema_report(pr), pr
        expect = dict(_mig._summary_cols(_NEW_SCHEMA_REPORT))
        # 新 schema 报告（模拟真实识别报告生产者落盘）→ 调报告端点后摘要列逐字一致
        _write_task_json(tid, lambda d: d.update({"professional_report": _NEW_SCHEMA_REPORT}))
        r = client.get(f"/api/v2/analysis-tasks/{tid}/professional-report",
                       headers=auth_headers)
        assert r.status_code == 200, r.text
        cols = _summary_row(users_db, tid)
        for k, v in expect.items():
            assert cols[k] == v, (k, cols[k], v, cols)
        assert cols["desc_digest"] == "坡脚岩体破碎，节理发育。", cols
        assert cols["cause_digest"] == "坡面见掉块痕迹", cols
        assert cols["plan_digest"] == "设置警戒；被动防护网", cols
        assert cols["cost_digest"] == "5~8", cols
        # 有真实报告时 D18 链路生效：未人工填写也能着色
        listing = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        assert listing["points"][0]["last_urgency"] == "E3", listing
        # 旧 schema 骨架 → 不派生（列回空；占位 E1 不得当真实等级）
        _write_task_json(tid, lambda d: d.update({"professional_report": _OLD_SCHEMA_REPORT}))
        r = client.get(f"/api/v2/analysis-tasks/{tid}/professional-report",
                       headers=auth_headers)
        assert r.status_code == 200, r.text
        cols = _summary_row(users_db, tid)
        assert {k: cols[k] for k in expect} == {k: "" for k in expect}, cols
        assert cols["desc_digest"] == "" and cols["cost_digest"] == "", cols
        listing = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        assert listing["points"][0]["last_urgency"] == "", listing
        # 占位骨架（端点自身生成）同样不派生：删掉报告再取一次
        _write_task_json(tid, lambda d: d.update({"professional_report": None}))
        client.get(f"/api/v2/analysis-tasks/{tid}/professional-report", headers=auth_headers)
        assert _task_json(tid)["professional_report"]["emergency_screening"]["level"] == "E1"
        assert _summary_row(users_db, tid)["urgency"] == "", _summary_row(users_db, tid)
    finally:
        _cleanup(tid)


# ====== 个人空间兼容口径 ======

def test_w2_personal_task_record_editable_by_author(auth_headers, users_db):
    """个人空间任务（project_id IS NULL）：建单免 point_id；标签/记录修改仅本人可改；
    其记录不进任何项目点位列表（W3 筛选/导出只覆盖点位记录）。"""
    other = _mk_user("w2rp_")
    client = TestClient(_app_mod.app)
    task = _mk_task(client, auth_headers, tags=["个人"])
    tid = task["task_id"]
    try:
        assert task["point_id"] is None and task["project_id"] is None
        assert _tags_in_table(users_db, tid) == ["个人"]
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                         json={"urgency": "E0"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["record"]["urgency"] == "E0", r.text
        r = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                         json={"urgency": "E1"}, headers=other.headers)
        assert r.status_code == 404, r.text   # 个人任务对他人不可见（决策 #15）
        assert _summary_row(users_db, tid)["urgency"] == "E0", _summary_row(users_db, tid)
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(other.id)


# ====== 评审补充（W2 评审 #1/#2/#3/#5/#6/#11/#13/#16/#19/#20/#21） ======

def test_w2_record_slot_mapping_matches_result_page_keys():
    """映射表可断言化（评审 #1/#18）：project_auth.RECORD_EDIT_SLOTS 的 ⑥ 槽名必须
    与 result.js `_buildVm` 真实键位一致——评审实测此前的 causeText/planText/costText
    三名为臆造，真实键位是 observations / treatmentImmediate / costLow+costHigh。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None
    js = (ROOT / "minipapp" / "pages" / "result" / "result.js").read_text(encoding="utf-8")
    body = js.split("_buildVm(rep) {", 1)[1].split("\n  _isDegraded", 1)[0]
    assert tuple(pa.RECORD_EDIT_SLOTS) == tuple(pa._RECORD_EDIT_FIELDS), \
        (tuple(pa.RECORD_EDIT_SLOTS), pa._RECORD_EDIT_FIELDS)   # 单一来源
    for field, spec in pa.RECORD_EDIT_SLOTS.items():
        assert spec["json_path"].startswith("record."), (field, spec)
        for slot in spec["ui_slots"]:
            if slot.startswith("vm."):
                key = slot.split(".", 1)[1]
                assert f"{key}:" in body, (field, key)   # _buildVm 返回对象的键
    assert pa.RECORD_EDIT_SLOTS["cause_summary"]["ui_slots"] ==         ("vm.causeText", "vm.observations")
    assert pa.RECORD_EDIT_SLOTS["plan_summary"]["ui_slots"] ==         ("vm.planText", "vm.treatmentImmediate")
    assert pa.RECORD_EDIT_SLOTS["cost_digest"]["ui_slots"] ==         ("vm.costText", "vm.costLow", "vm.costHigh")
    assert pa.RECORD_EDIT_SLOTS["tags"]["planned_slots"], "⑥底部标签行属前端票新增槽，须显式登记"
    # W5 改因登记：W2 收口时 causeText/planText/costText 是注释里的臆造名（当时断言不存在）；
    # 工单 W5（第六屏改造）明确要求 ⑥ 新增 record 覆盖层专用槽 vm.causeText/planText/costText
    # ——本断言随 W5 落地的真实槽位转为正向断言（假名风险仍由「槽名必须出现在 _buildVm」
    # 这条逐槽断言兜住：_buildVm 给默认空串，_loadRecord 用 effective record 覆盖）。
    for slot in ("causeText", "planText", "costText"):
        assert slot in js, slot


def test_w2_tags_null_ordering_and_accept_side_boundaries(auth_headers, users_db):
    """评审 #3：PATCH `tags: null` → 400（code=tags_invalid）且标签不变——不得当清空；
    建单 `tags: null` 仍按缺省（兼容）。评审 #5/#22：重排 + 另一字段变更后，JSON
    record.tags 顺序 == record_tags 表 id 序 == ④ 读出顺序。评审 #13：恰 10 条、
    单条恰 20 字（含首尾空白）→ 200；11 条 / 21 字 → 400；文本槽 2000 → 200、2001 → 400。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    task = _mk_task(client, auth_headers, pid, point["id"], tags=None)   # 建单 null → 无标签
    tid = task["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        assert task["record"]["tags"] == [], task["record"]
        assert _tags_in_table(users_db, tid) == []
        # 恰 10 条 / 单条恰 20 字（去空白后）→ 200
        ten = [f"标签{i}" for i in range(10)]
        r = client.patch(url, json={"tags": ten}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["record"]["tags"] == ten, r.text
        r = client.patch(url, json={"tags": ten + ["多一个"]}, headers=auth_headers)
        assert r.status_code == 400 and r.json().get("code") == "tags_limit", r.text
        exactly20 = " " + "长" * 20 + " "
        r = client.patch(url, json={"tags": [exactly20]}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["record"]["tags"] == ["长" * 20], r.text
        r = client.patch(url, json={"tags": ["长" * 21]}, headers=auth_headers)
        assert r.status_code == 400 and r.json().get("code") == "tag_too_long", r.text
        # PATCH null → 400（不得清空）；标签保持上一状态
        r = client.patch(url, json={"tags": None}, headers=auth_headers)
        assert r.status_code == 400 and r.json().get("code") == "tags_invalid", r.text
        assert _tags_in_table(users_db, tid) == ["长" * 20]
        # 文本槽：2000 字 200、2001 字 400
        r = client.patch(url, json={"description": "描" * 2000}, headers=auth_headers)
        assert r.status_code == 200, r.text
        r = client.patch(url, json={"description": "描" * 2001}, headers=auth_headers)
        assert r.status_code == 400 and r.json().get("code") == "field_too_long", r.text
        # 重排 + 另一字段变更：JSON/表/④ 三处同序（保留标签保持表序，新标签追加）
        r = client.patch(url, json={"tags": ["长" * 20, "坡脚", "危岩"], "urgency": "E0"},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["changed"] is True, r.text
        expect = ["长" * 20, "坡脚", "危岩"]
        assert r.json()["record"]["tags"] == expect, r.json()
        assert _tags_in_table(users_db, tid) == expect, _tags_in_table(users_db, tid)
        assert _task_json(tid)["record"]["tags"] == expect
        detail = client.get(f"/api/v2/projects/{pid}/points/{point['id']}",
                            headers=auth_headers).json()
        assert detail["records"][0]["tags"] == expect, detail
    finally:
        _cleanup(tid)


def test_w2_point_id_shape_strictness(auth_headers, users_db):
    """评审 #6：point_id 传 bool（true）或非整数数值（1.9）→ 400（int() 静默截断会把
    记录挂到错误点位上，口径同 point_routes._coord 的 bool 拒绝）；整数值浮点 1.0 与
    数字串（前端序列化兼容）→ 200 且落在同一点位。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tids = []
    try:
        for bad in (True, False, 1.9, [point["id"]], {"id": point["id"]}, "abc"):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                                  "project_id": pid, "point_id": bad}, headers=auth_headers)
            assert r.status_code == 400, (bad, r.status_code, r.text)
        for ok in (float(point["id"]), str(point["id"])):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": ["w2re" + uuid.uuid4().hex[:12] + "0" * 47],
                                  "project_id": pid, "point_id": ok}, headers=auth_headers)
            assert r.status_code == 200, (ok, r.status_code, r.text)
            tids.append(r.json()["task_id"])
            assert r.json()["point_id"] == point["id"], r.json()
    finally:
        _cleanup(*tids)


def test_w2_task_read_model_owner_point_and_create_record(auth_headers, users_db, v2_user):
    """评审 #19：GET 任务出参补 owner_name（判别人显示名，与④ _member_display 同源）
    与 point 精简摘要 {id, code, note_name, status}；无点位任务 point=None。
    评审 #21：建单出参恒附 record（effective 7 字段，与 GET 同形状）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid, note="坡脚")
    task = _mk_task(client, auth_headers, pid, point["id"], tags=["坡脚"])
    tid = task["task_id"]
    personal = _mk_task(client, auth_headers)
    try:
        assert set(task["record"]) == set(_RECORD_FIELDS), task["record"]
        assert task["record"]["tags"] == ["坡脚"], task["record"]
        body = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()
        assert body["owner_name"] == "W1测试用户", body["owner_name"]   # v2_user 展示名
        assert body["point"] == {"id": point["id"], "code": point["code"],
                                 "note_name": "坡脚", "status": "active"}, body["point"]
        # 废弃点位：记录仍可查，point 摘要带 status（前端标灰），不得丢信息
        assert client.post(f"/api/v2/projects/{pid}/points/{point['id']}/abandon",
                           headers=auth_headers).status_code == 200
        body = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()
        assert body["point"]["status"] == "abandoned", body["point"]
        # 无点位（个人空间）：point=None，owner_name 仍在
        pbody = client.get(f"/api/v2/analysis-tasks/{personal['task_id']}",
                           headers=auth_headers).json()
        assert pbody["point"] is None and pbody["owner_name"] == "W1测试用户", pbody
    finally:
        _cleanup(tid, personal["task_id"])


def test_w2_machine_readable_failure_codes(auth_headers, users_db):
    """评审 #20：⑦ 前端 code→文案映射所需的机器码——not_author / frozen /
    locked_field / unknown_fields / urgency_invalid。"""
    member = _mk_user("w2code_")
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    _add_member(users_db, pid, member.id)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"])["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        cases = ((member.headers, {"urgency": "E2"}, 403, "not_author"),
                 (auth_headers, {"owner_uid": 1}, 400, "locked_field"),
                 (auth_headers, {"nope": 1}, 400, "unknown_fields"),
                 (auth_headers, {"urgency": "E9"}, 400, "urgency_invalid"),
                 (auth_headers, {"description": 3}, 400, "field_invalid"))
        for hdrs, body, status, code in cases:
            r = client.patch(url, json=body, headers=hdrs)
            assert r.status_code == status, (body, r.status_code, r.text)
            assert r.json().get("code") == code, (body, r.json())
        # 定稿后：frozen（⑦ 据此显示只读文案，后端仍 403 兜底）
        assert client.post(f"/api/v2/analysis-tasks/{tid}/submit",
                           headers=auth_headers).status_code == 200
        assert client.post(f"/api/v2/analysis-tasks/{tid}/review",
                           json={"verdict": "pass"}, headers=auth_headers).status_code == 200
        r = client.patch(url, json={"urgency": "E2"}, headers=auth_headers)
        assert r.status_code == 403 and r.json().get("code") == "frozen", r.text
    finally:
        _cleanup(tid)
        _app_mod.authm.delete_user(member.id)


def test_w2_json_commit_point_survives_status_sync_failure(auth_headers, users_db,
                                                           monkeypatch):
    """评审 #2：_write_task 的提交点 = JSON 已 os.replace；其后的 status 冗余列同步
    失败**不得**冒泡成写失败（否则 PATCH 会把已生效内容按 5xx 回滚留档，制造验收#8
    禁止的「内容已生效但无留档」）。打桩 sync_task_status 抛 SQLITE_BUSY：PATCH 仍
    200、revision/摘要列/JSON 三处都在。"""
    am = sys.modules.get("auth_module")
    assert am is not None
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"])["task_id"]

    def _boom(*_a, **_k):
        raise sqlite3.OperationalError("database is locked (injected)")

    monkeypatch.setattr(am, "sync_task_status", _boom)
    r = client.patch(f"/api/v2/analysis-tasks/{tid}/record",
                     json={"urgency": "E3"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["changed"] is True, r.text
    monkeypatch.undo()
    try:
        assert _task_json(tid)["record"]["urgency"] == "E3"
        assert _summary_row(users_db, tid)["urgency"] == "E3"
        assert len(_revisions(users_db, tid)) == 1, _revisions(users_db, tid)
    finally:
        _cleanup(tid)


def test_w2_compensation_on_http_exception_after_table_write(auth_headers, users_db,
                                                             monkeypatch):
    """评审 #16：表已写后若再抛 HTTPException（后续加校验时的防御面），同样按回执
    回滚表侧（注入点：_mut 里 apply_record_edit 之后唯一的 time.strftime）。"""
    import time as _time_mod
    v2 = getattr(_app_mod, "_app_v2", None)
    assert v2 is not None
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"], tags=["原标签"])["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        assert client.patch(url, json={"urgency": "E2"},
                            headers=auth_headers).status_code == 200
        tags_before, cols_before = _tags_in_table(users_db, tid), _summary_row(users_db, tid)
        rev_before = len(_revisions(users_db, tid))

        class _BoomTime:
            def __getattr__(self, name):
                return getattr(_time_mod, name)

            def strftime(self, *_a, **_k):
                raise HTTPException(status_code=409, detail="injected after table write")

        monkeypatch.setattr(v2, "time", _BoomTime())
        r = client.patch(url, json={"urgency": "E4", "tags": ["新标签"]}, headers=auth_headers)
        assert r.status_code == 409, (r.status_code, r.text)
        monkeypatch.undo()
        assert _tags_in_table(users_db, tid) == tags_before, _tags_in_table(users_db, tid)
        assert len(_revisions(users_db, tid)) == rev_before, _revisions(users_db, tid)
        assert _summary_row(users_db, tid) == cols_before, _summary_row(users_db, tid)
        assert _task_json(tid)["record"].get("urgency") == "E2"
    finally:
        _cleanup(tid)


def test_w2_summary_cols_migration_equivalence_fixture_matrix():
    """评审 #11：等价性断言扩为 fixture 矩阵，且按迁移侧**真实调用点**语义比对
    （migrate_v2_tasks.py:270-271：仅「非空 dict 且非旧 schema」才派生），覆盖
    confidence 顶层回退 / cost_assessment 缺失 / tier="" / tier 别名 / 旧 schema 带
    summary / 空 dict / None——旧 schema 与空输入的派生结果为全空（禁止拿占位 E1）。"""
    pa = sys.modules.get("project_auth")
    assert pa is not None
    fixtures = (
        _NEW_SCHEMA_REPORT,
        {k: v for k, v in _NEW_SCHEMA_REPORT.items() if k != "cost_assessment"},
        {**_NEW_SCHEMA_REPORT, "hazard_type": {"primary": "滑坡"}, "confidence": 0.5},
        {**_NEW_SCHEMA_REPORT, "cost_assessment": {"cost_tier": ""}},
        {**_NEW_SCHEMA_REPORT, "cost_assessment": {"tier": "加强档"}},
        {**_NEW_SCHEMA_REPORT, "risk_assessment": {}},
        {"summary": "旧式报告也带 summary", "emergency_screening": {"level": "E1"}},
        _OLD_SCHEMA_REPORT, {}, None,
    )
    keys = ("urgency", "hazard", "confidence", "risk_level", "summary_text", "cost_tier")
    for pr in fixtures:
        mig = (_mig._summary_cols(pr)
               if (isinstance(pr, dict) and pr and not _mig._is_old_schema_report(pr))
               else {})
        mine = pa.report_summary_cols(pr)
        for k in keys:
            assert mine[k] == mig.get(k, ""), (pr, k, mine[k], mig.get(k, ""))
        assert pa.is_placeholder_report(pr) == _mig._is_old_schema_report(pr), pr
    # 旧 schema 带 summary 键：两实现「函数级」本就不同（本模块多一层守卫），
    # 等价性只在迁移调用点语义下成立——显式固化该域，防后人误读
    legacy_with_summary = {"summary": "x", "emergency_screening": {"level": "E1"}}
    assert pa.report_summary_cols(legacy_with_summary)["summary_text"] == ""
    assert _mig._summary_cols(legacy_with_summary)["summary_text"] == "x"
