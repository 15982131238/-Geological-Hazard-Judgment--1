# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w2_record_boundaries.py - W2 记录层边界与异常补充

在 test_record_edit.py（9 条正面用例）之外，把验收标准中尚未覆盖的边界/异常面
补齐；已覆盖项不重复（建单挂点位正例、owner/admin/他成员 403 正例、D14/D18 正例、
留档基线、双写补偿 add 方向、摘要列新旧 schema、个人空间兼容均在 test_record_edit.py）。

本文件覆盖：
- 建单错误序与 point_id 形状（AC1）：非成员缺 point_id → 404、archived 缺 point_id
  → 403（身份/状态先于值，测试内实测）；非数值字符串/0/负数/list/dict → 400；
  被拒请求零落盘（任务 JSON 目录无新文件）
- 建单 tags 校验与索引行（AC7 建单面）：11 条/21 字/非 list/空串/非串 → 400 且零写；
  正例去空白去重、record_tags.project_id=项目 id（个人空间为 NULL）、JSON record.tags
  与 GET 任务 record.tags、④点位记录 tags 行逐字一致
- PATCH record 越权/状态边界（AC2 补充）：非成员 → 404；archived 作者写 → 403 而读
  → 200，恢复 active 后可写；软删项目 → 404（写与读）；payload 非对象 → 422
  （FastAPI body 层，与 W1 建点同口径，非 400）
- 7 字段映射（工单标题「字段映射」/AC3/AC9）：一次 PATCH 全 7 字段 → GET record /
  task JSON record.tags / project_tasks 摘要列（urgency/hazard/四摘要）三面逐字一致，
  confidence/risk_level/summary_text/cost_tier 保持 ''（无生产者禁猜值）；文本槽去空白；
  清空（''）→ JSON 覆盖层键移除、读侧回落 ''（无报告时）
- 真实报告下的覆盖层优先与清空回落（AC3/AC9 边界）：写入新 schema 报告并经报告端点
  回填摘要列后，GET record = 报告派生值；覆盖 hazard 生效、清空 hazard 回落报告值
  （读侧与摘要列同源）；覆盖 urgency 同步 last_urgency（D18）
- 留痕链（AC4 补充）：连续 3 次修改逐条 before/after 链、tags_added/removed、editor_uid
  = 判别人；幂等（含去空白后同值）不新增 revision、不改 JSON
- 双写补偿的删除方向（AC8 补充）：JSON 写失败时本次「删除的标签」行重建、revision 不
  新增、摘要列回旧值、JSON 不变；失败后再次修改的 before 值 = 失败前值（链未被污染）。
  口径说明：tags 为集合语义，补偿重建行会换新 id，故表内行序可能变化（JSON 与 ④ 读侧
  以集合口径核对；本用例不断言行序）。

零出网：TestClient + 隔离 users 库（conftest users_db autouse），无模型调用/外网；
所有 /api/v2 调用带 Authorization: Bearer 头；任务 JSON 由 conftest 逐测清理 +
本文件 finally 显式清理。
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
_app_spec = _u.spec_from_file_location("appmod_w2rb", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w2rb"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TASK_DIR = ROOT / "17_运行数据" / "tasks"
_RECORD_FIELDS = ("tags", "urgency", "hazard", "description", "cause_summary",
                  "plan_summary", "cost_digest")
_SUMMARY_COLS = ("urgency", "hazard", "confidence", "risk_level", "summary_text",
                 "cost_tier", "desc_digest", "cause_digest", "plan_digest", "cost_digest")
_NEW_SCHEMA_REPORT = {
    "schema_version": "2.1.0",
    "summary": "该段公路内侧岩质陡坡存在危岩落石隐患，需专业核查。",
    "hazard_type": {"primary": "危岩", "confidence": 0.8},
    "risk_assessment": {"urgency_level": "E3", "overall_risk": "high"},
    "cost_assessment": {"cost_tier": "常规档",
                        "preliminary_estimate": {"low": 5, "high": 8}},
    "geological_narrative": "报告描述",
    "observations_summary": "报告成因",
    "treatment_options": {"immediate_safety": ["设置警戒"]},
}


# ====== 夹具与助手（与 test_record_edit.py 同口径） ======

def _mk_user(prefix: str, role: str = "user"):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W2-rb-pass#2026")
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
                    json={"name": name or ("w2rb项目" + uuid.uuid4().hex[:8])},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _mk_point(client, headers, pid, lat=30.1234, lng=103.5678) -> dict:
    r = client.post(f"/api/v2/projects/{pid}/points",
                    json={"lat": lat, "lng": lng}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]


def _img() -> list:
    return ["w2rb" + uuid.uuid4().hex[:12] + "0" * 47]


def _mk_task(client, headers, pid=None, point_id=None, **extra) -> dict:
    body = {"image_hashes": _img()}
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
    return _sql(users_db, "SELECT * FROM record_revisions WHERE task_id=? ORDER BY id",
                (tid,))


def _task_json(tid) -> dict:
    return json.loads((TASK_DIR / f"{tid}.json").read_text(encoding="utf-8"))


def _json_file_names() -> set:
    return {p.name for p in TASK_DIR.glob("*.json")} if TASK_DIR.exists() else set()


def _write_report(tid, report) -> None:
    p = TASK_DIR / f"{tid}.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data["professional_report"] = report
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _cleanup(*tids) -> None:
    for tid in tids:
        p = TASK_DIR / f"{tid}.json"
        if p.exists():
            p.unlink()


# ====== 建单错误序与 point_id 形状（AC1 边界） ======

def test_w2_create_point_id_error_order_and_shape(auth_headers, users_db):
    """非成员/archived 的「身份/状态先于值」：非成员缺 point_id → 404、archived 缺
    point_id → 403（不先抛 400）；point_id 非数值字符串/0/负数/list/dict → 400；
    被拒请求零落盘（任务 JSON 无新文件）；缺 project_id 传 point_id → 400。"""
    outsider = _mk_user("w2rbo_")
    client = TestClient(_app_mod.app)
    try:
        pid = _mk_project(client, auth_headers)
        point = _mk_point(client, auth_headers, pid)
        files_before = _json_file_names()

        # 非成员：缺 point_id 与非法形状一律 404（不可见优先，不泄漏必填规则）
        for body in ({"image_hashes": _img(), "project_id": pid},
                     {"image_hashes": _img(), "project_id": pid, "point_id": "xx"}):
            r = client.post("/api/v2/analysis-tasks", json=body, headers=outsider.headers)
            assert r.status_code == 404, (body, r.status_code, r.text)

        # archived 项目：同样 403 先于 400
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=auth_headers).status_code == 200
        for body in ({"image_hashes": _img(), "project_id": pid},
                     {"image_hashes": _img(), "project_id": pid, "point_id": "xx"}):
            r = client.post("/api/v2/analysis-tasks", json=body, headers=auth_headers)
            assert r.status_code == 403, (body, r.status_code, r.text)
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "active"},
                            headers=auth_headers).status_code == 200

        # 项目可见成员：缺 point_id → 400；形状非法 → 400（含项目内必填提示）
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": _img(), "project_id": pid},
                        headers=auth_headers)
        assert r.status_code == 400 and "point_id" in r.text, r.text
        for bad in ("abc", 0, -1, [], {}):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": _img(), "project_id": pid,
                                  "point_id": bad}, headers=auth_headers)
            assert r.status_code == 400, (bad, r.status_code, r.text)
        # 缺 project_id 却传 point_id → 400
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": _img(), "point_id": point["id"]},
                        headers=auth_headers)
        assert r.status_code == 400, r.text
        # 被拒请求零落盘
        assert _json_file_names() == files_before
    finally:
        _app_mod.authm.delete_user(outsider.id)


# ====== 建单 tags：校验 / 索引行 / JSON 一致（AC7 建单面） ======

def test_w2_create_tags_validation_and_index_rows(auth_headers, users_db):
    """建单 tags 与 PATCH 同一套规则：11 条 / 单条 21 字 / 非 list / 空串 / 非串
    → 400 且零落盘；正例去空白去重，record_tags.project_id=项目 id、JSON
    record.tags、GET 任务 record.tags、④点位记录 tags 四处一致；个人空间
    project_id IS NULL。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tids = []
    try:
        files_before = _json_file_names()
        for bad in (["长" * 21], ["a"] * 11, "坡脚", [""], [1]):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": _img(), "project_id": pid,
                                  "point_id": point["id"], "tags": bad},
                            headers=auth_headers)
            assert r.status_code == 400, (bad, r.status_code, r.text)
        assert _json_file_names() == files_before, "被拒建单不得留下任务 JSON"

        task = _mk_task(client, auth_headers, pid, point["id"],
                        tags=[" 坡脚 ", "危岩", "坡脚"])
        tid = task["task_id"]
        tids.append(tid)
        assert _tags_in_table(users_db, tid) == ["坡脚", "危岩"]
        rows = _sql(users_db, "SELECT tag, project_id FROM record_tags"
                              " WHERE task_id=? ORDER BY id", (tid,))
        assert [r["project_id"] for r in rows] == [pid, pid], rows   # 筛选索引归属
        assert _task_json(tid)["record"]["tags"] == ["坡脚", "危岩"]
        got = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()
        assert got["record"]["tags"] == ["坡脚", "危岩"], got["record"]
        detail = client.get(f"/api/v2/projects/{pid}/points/{point['id']}",
                            headers=auth_headers).json()
        assert detail["records"][0]["tags"] == ["坡脚", "危岩"], detail

        # 个人空间：tags 落表但 project_id NULL（不进任何项目筛选面）
        personal = _mk_task(client, auth_headers, tags=["个人"])
        tids.append(personal["task_id"])
        rows = _sql(users_db, "SELECT project_id FROM record_tags WHERE task_id=?",
                    (personal["task_id"],))
        assert rows and all(r["project_id"] is None for r in rows), rows
    finally:
        _cleanup(*tids)


# ====== PATCH record 越权/状态边界（AC2 补充） ======

def test_w2_record_edit_access_boundaries(auth_headers, users_db):
    """非成员 PATCH → 404；archived 作者写 → 403 而读 → 200（恢复 active 后可写）；
    软删项目写/读均 404；payload 非对象 → 422（FastAPI body 层，非 400）。"""
    outsider = _mk_user("w2rbx_")
    client = TestClient(_app_mod.app)
    tid = None
    try:
        pid = _mk_project(client, auth_headers)
        point = _mk_point(client, auth_headers, pid)
        tid = _mk_task(client, auth_headers, pid, point["id"])["task_id"]
        url = f"/api/v2/analysis-tasks/{tid}/record"

        r = client.patch(url, json={"urgency": "E2"}, headers=outsider.headers)
        assert r.status_code == 404, r.text          # 非成员不可见（决策 #15）
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=outsider.headers).status_code == 404
        assert _revisions(users_db, tid) == []

        # archived：写 403（guard），读 200；恢复后写 200（越权拒不留痕）
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "archived"},
                            headers=auth_headers).status_code == 200
        assert client.patch(url, json={"urgency": "E2"},
                            headers=auth_headers).status_code == 403
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=auth_headers).status_code == 200
        assert _revisions(users_db, tid) == []
        assert client.patch(f"/api/v2/projects/{pid}", json={"status": "active"},
                            headers=auth_headers).status_code == 200
        assert client.patch(url, json={"urgency": "E2"},
                            headers=auth_headers).status_code == 200

        # payload 非对象 → 422（body 校验层；与 W1 建点 list payload 同口径）
        for bad in ([1, 2], "x"):
            r = client.patch(url, json=bad, headers=auth_headers)
            assert r.status_code == 422, (bad, r.status_code, r.text)

        # 软删项目：读/写均 404（不可见优先）
        assert client.delete(f"/api/v2/projects/{pid}",
                             headers=auth_headers).status_code == 200
        assert client.patch(url, json={"urgency": "E2"},
                            headers=auth_headers).status_code == 404
        assert client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=auth_headers).status_code == 404
    finally:
        if tid:
            _cleanup(tid)
        _app_mod.authm.delete_user(outsider.id)


# ====== 7 字段映射与清空回落（AC3/AC9；无报告基线） ======

def test_w2_record_field_mapping_and_clear_without_report(auth_headers, users_db):
    """一次 PATCH 全 7 字段后：GET record / task JSON record / 摘要列（urgency、
    hazard、四摘要）三面逐字一致，confidence/risk_level/summary_text/cost_tier
    保持 ''；④点位记录 tags/urgency/hazard 同步；清空文本槽 → JSON 覆盖层键移除、
    读侧回落 ''；同值重复 PATCH（含去空白）幂等。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    task = _mk_task(client, auth_headers, pid, point["id"])
    tid = task["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    values = {"tags": ["坡脚", "危岩"], "urgency": "E1", "hazard": " 危岩 ",
              "description": " 坡脚岩体破碎 ", "cause_summary": "节理发育",
              "plan_summary": "设置警戒", "cost_digest": "5~8万"}
    expect = {"tags": ["坡脚", "危岩"], "urgency": "E1", "hazard": "危岩",
              "description": "坡脚岩体破碎", "cause_summary": "节理发育",
              "plan_summary": "设置警戒", "cost_digest": "5~8万"}
    try:
        r = client.patch(url, json=values, headers=auth_headers)
        assert r.status_code == 200 and r.json()["changed"] is True, r.text
        assert set(r.json()["record"]) == set(_RECORD_FIELDS), sorted(r.json()["record"])
        # ① 读侧 record（⑥ 取数面）
        rec = client.get(f"/api/v2/analysis-tasks/{tid}",
                         headers=auth_headers).json()["record"]
        assert rec == expect, rec
        # ② task JSON 覆盖层（事实源）：去空白后的字面值
        assert _task_json(tid)["record"] == expect, _task_json(tid)["record"]
        # ③ project_tasks 摘要列（W3 筛选/导出取数面）：覆盖层优先；无生产者列留空
        cols = _summary_row(users_db, tid)
        assert {k: cols[k] for k in ("urgency", "hazard", "desc_digest", "cause_digest",
                                     "plan_digest", "cost_digest")} == \
            {"urgency": "E1", "hazard": "危岩", "desc_digest": "坡脚岩体破碎",
             "cause_digest": "节理发育", "plan_digest": "设置警戒", "cost_digest": "5~8万"}, cols
        assert {k: cols[k] for k in ("confidence", "risk_level", "summary_text",
                                     "cost_tier")} == {k: "" for k in
                                                       ("confidence", "risk_level",
                                                        "summary_text", "cost_tier")}, cols
        # ④ 点位记录（读 record_tags + 摘要列）
        detail = client.get(f"/api/v2/projects/{pid}/points/{point['id']}",
                            headers=auth_headers).json()
        assert (detail["records"][0]["tags"], detail["records"][0]["urgency"],
                detail["records"][0]["hazard"]) == (["坡脚", "危岩"], "E1", "危岩"), detail
        # 单点函数 = 上述各面（W3 必须同经此函数）
        pa = sys.modules.get("project_auth")
        assert pa is not None, "app 装载后 project_auth 应在 sys.modules"
        assert pa.effective_record(_task_json(tid)) == expect

        # 清空文本槽：JSON 键移除、读侧回落 ''（无报告）、摘要列回 ''
        r = client.patch(url, json={"description": "", "cause_summary": "  "},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["changed"] is True, r.text
        jrec = _task_json(tid)["record"]
        assert "description" not in jrec and "cause_summary" not in jrec, jrec
        rec2 = client.get(f"/api/v2/analysis-tasks/{tid}",
                          headers=auth_headers).json()["record"]
        assert rec2["description"] == "" and rec2["cause_summary"] == "", rec2
        cols2 = _summary_row(users_db, tid)
        assert cols2["desc_digest"] == "" and cols2["cause_digest"] == "", cols2

        # 幂等：同值重复（含去空白同值）→ changed False、无新 revision
        n_rev = len(_revisions(users_db, tid))
        r = client.patch(url, json={"urgency": "E1", "hazard": " 危岩 "},
                         headers=auth_headers)
        assert r.status_code == 200 and r.json()["changed"] is False, r.text
        assert len(_revisions(users_db, tid)) == n_rev
    finally:
        _cleanup(tid)


# ====== 真实报告：覆盖层优先 + 清空回落报告值（AC3/AC9 边界） ======

def test_w2_report_overlay_precedence_and_clear_fallback(auth_headers, users_db):
    """有新 schema 报告并回填摘要列后：GET record = 报告派生值；覆盖 hazard 生效、
    清空 hazard 回落报告值（读侧与摘要列同源）；覆盖 urgency 同步 last_urgency
    （D18 着色链路）；JSON 覆盖层只保留被覆盖的键。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    task = _mk_task(client, auth_headers, pid, point["id"])
    tid = task["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        _write_report(tid, _NEW_SCHEMA_REPORT)
        assert client.get(f"/api/v2/analysis-tasks/{tid}/professional-report",
                          headers=auth_headers).status_code == 200
        # 报告派生 record（无覆盖层）
        rec = client.get(f"/api/v2/analysis-tasks/{tid}",
                         headers=auth_headers).json()["record"]
        assert rec == {"tags": [], "urgency": "E3", "hazard": "危岩",
                       "description": "报告描述", "cause_summary": "报告成因",
                       "plan_summary": "设置警戒", "cost_digest": "5~8"}, rec
        cols = _summary_row(users_db, tid)
        assert (cols["hazard"], cols["urgency"], cols["desc_digest"], cols["cause_digest"],
                cols["plan_digest"], cols["cost_digest"]) == \
            ("危岩", "E3", "报告描述", "报告成因", "设置警戒", "5~8"), cols

        # 人工覆盖 hazard → 读侧与摘要列同源变更
        r = client.patch(url, json={"hazard": "人工危岩"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["record"]["hazard"] == "人工危岩", r.text
        assert _summary_row(users_db, tid)["hazard"] == "人工危岩"
        # 清空覆盖 → 回落报告值（D15「清空覆盖层」口径）
        r = client.patch(url, json={"hazard": ""}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["record"]["hazard"] == "危岩", r.text
        got = client.get(f"/api/v2/analysis-tasks/{tid}", headers=auth_headers).json()
        assert got["record"]["hazard"] == "危岩", got["record"]
        assert _summary_row(users_db, tid)["hazard"] == "危岩"
        assert "hazard" not in (_task_json(tid).get("record") or {}), _task_json(tid)["record"]

        # 覆盖 urgency → ④列表 last_urgency 同步（D18 经⑦链路）
        r = client.patch(url, json={"urgency": "E0"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        listing = client.get(f"/api/v2/projects/{pid}/points", headers=auth_headers).json()
        assert listing["points"][0]["last_urgency"] == "E0", listing
        assert _summary_row(users_db, tid)["urgency"] == "E0"
        assert _task_json(tid)["record"] == {"urgency": "E0"}, _task_json(tid)["record"]
    finally:
        _cleanup(tid)


# ====== 留痕链（AC4 补充） ======

def test_w2_revision_chain_and_tag_diffs(auth_headers, users_db):
    """连续修改逐条留痕：before/after 成链、tags_added/removed 精确、editor_uid=
    判别人、edited_at 非空；幂等（含去空白同值）不新增、不改 JSON。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    task = _mk_task(client, auth_headers, pid, point["id"], tags=["A"])
    tid = task["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        uid = int(_app_mod.authm.verify_token(
            auth_headers["Authorization"][7:])["uid"])
        steps = (
            ({"urgency": "E1", "tags": ["A", "B"]},
             {"urgency": {"before": "", "after": "E1"},
              "tags": {"before": ["A"], "after": ["A", "B"]}},
             ["B"], []),
            ({"urgency": "E2", "tags": ["B"]},
             {"urgency": {"before": "E1", "after": "E2"},
              "tags": {"before": ["A", "B"], "after": ["B"]}},
             [], ["A"]),
            ({"hazard": "X"},
             {"hazard": {"before": "", "after": "X"}}, [], []),
        )
        for body, fields, added, removed in steps:
            r = client.patch(url, json=body, headers=auth_headers)
            assert r.status_code == 200 and r.json()["changed"] is True, r.text
        revs = _revisions(users_db, tid)
        assert len(revs) == 3, revs
        for rev, (_, fields, added, removed) in zip(revs, steps):
            changes = json.loads(rev["changes_json"])
            assert set(changes) == {"fields", "tags_added", "tags_removed"}, changes
            assert changes["fields"] == fields, changes
            assert changes["tags_added"] == added and changes["tags_removed"] == removed, changes
            assert int(rev["editor_uid"]) == uid and rev["edited_at"], rev
        assert _tags_in_table(users_db, tid) == ["B"]
        assert _task_json(tid)["record"] == {"tags": ["B"], "urgency": "E2",
                                             "hazard": "X"}, _task_json(tid)["record"]

        # 幂等：去空白同值 / 重复同 body → changed False、无新留痕
        n_rev = len(revs)
        before_json = _task_json(tid)
        for body in ({"hazard": " X ", "urgency": "E2"}, {"tags": ["B"], "hazard": "X"}):
            r = client.patch(url, json=body, headers=auth_headers)
            assert r.status_code == 200 and r.json()["changed"] is False, (body, r.text)
        assert len(_revisions(users_db, tid)) == n_rev
        assert _task_json(tid) == before_json
    finally:
        _cleanup(tid)


# ====== 双写补偿：删除方向 + 留痕链不被污染（AC8 补充） ======

def test_w2_compensation_restores_removed_tags(auth_headers, users_db, monkeypatch):
    """JSON 写失败时本次「删除的标签」行重建、revision 不新增、摘要列回旧值、JSON
    不变；失败后再次修改的 before 值 = 失败前值（链未被污染）。
    口径：tags 集合语义，补偿重建行换新 id → 表内行序可能变化，本用例按集合核对。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"], tags=["A", "B"])["task_id"]
    url = f"/api/v2/analysis-tasks/{tid}/record"
    try:
        assert client.patch(url, json={"urgency": "E2"},
                            headers=auth_headers).status_code == 200
        tags_before = _tags_in_table(users_db, tid)
        rev_before = len(_revisions(users_db, tid))
        cols_before = _summary_row(users_db, tid)
        json_before = _task_json(tid)

        v2 = getattr(_app_mod, "_app_v2", None)
        assert v2 is not None and hasattr(v2, "_write_task"), "app_v2 应已装载"

        def _boom(_task):
            raise OSError("disk full (injected)")

        monkeypatch.setattr(v2, "_write_task", _boom, raising=True)
        r = client.patch(url, json={"tags": ["A"], "urgency": "E4",
                                    "description": "改动"}, headers=auth_headers)
        assert 500 <= r.status_code < 600, (r.status_code, r.text)
        monkeypatch.undo()

        tags_after = _tags_in_table(users_db, tid)
        assert sorted(tags_after) == sorted(tags_before) and len(tags_after) == 2, tags_after
        assert len(_revisions(users_db, tid)) == rev_before, _revisions(users_db, tid)
        assert _summary_row(users_db, tid) == cols_before, _summary_row(users_db, tid)
        assert _task_json(tid) == json_before

        # 补偿后再次修改：链 before = 失败前值（E2），不是失败请求的 E4
        r = client.patch(url, json={"urgency": "E4"}, headers=auth_headers)
        assert r.status_code == 200 and r.json()["changed"] is True, r.text
        last = _revisions(users_db, tid)[-1]
        changes = json.loads(last["changes_json"])
        assert changes["fields"]["urgency"] == {"before": "E2", "after": "E4"}, changes
    finally:
        _cleanup(tid)
