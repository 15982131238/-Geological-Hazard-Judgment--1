# -*- coding: utf-8 -*-
"""
12_tests/e2e/test_w3_records_export_boundaries.py - W3 记录筛选/导出边界与异常补充

在 test_records_filter_export.py（7 条正面用例）之外，补齐验收标准中尚未覆盖的
边界/异常面；已覆盖项不重复（筛选单/组合、日期当日边界、13 列表头字面常量、
导出跟随筛选、空结果仅表头、无点位排除计数基线、三处取值一致、权限基线、
openpyxl 503、AST 不扫盘均已在原文件）。

本文件覆盖：
- 分页口径（实现登记：缺省 20、封顶 200）：25 条带点位记录 + 1 条无点位 →
  缺省 limit 出 20 条；offset=20 → 余 5 条；limit=500 → 25 条（不足封顶不受影响）；
  再插至 230 条 → limit=5000 实出 200 条（封顶生效）；offset 超总数为空但 total 不变；
  limit=abc → 422（FastAPI query 层，非 400，注释写明）
- 点位状态展示枚举（实现口径）：active → '正常'、abandoned → '已废弃'、
  未知值（直改 DB 'merged'）原样输出——列表与 xlsx「点位状态」列同口径；
  废弃/未知状态点位仍可按 point_id 筛选出其记录（记录保留可查）
- Content-Disposition（实现口径）：filename*=UTF-8'' 解码后逐字
  '{项目名}_{YYYYMMDDHHmm}.xlsx'，ASCII 回退 filename='records_{stamp}.xlsx' 同 stamp；
  Content-Length == 实际字节数（流完整）
- xlsx 格式：表头 13 列全加粗、冻结首行 A2、列宽自适应（界内 8~40 且宽内容列
  大于最小宽）；工作表标题
- W2→W3 联动：新 schema 报告经报告端点回填摘要列后，列表 urgency/hazard/summary_text
  与 xlsx 后 6 列显示报告派生值（不是「—」）——「未填且无真实报告才为 —」的另一半
- owner_uid 筛选边界：已退出成员（members 行 status='left'）的既有记录仍可筛出；
  外项目成员（跨项目探测）→ 404
- excluded_no_point 与筛选同口径：带 tag 的无点位记录在 tag 筛选下计入 excluded、
  在 point_id 筛选下不计（0）；日期筛选同理
- 越权/未认证：两条新路由无 Authorization 头 / 坏令牌 → 401

零出网：TestClient + 隔离 users 库（conftest users_db autouse），无模型调用、无外网；
所有 /api/v2 调用带 Authorization: Bearer 头；任务 JSON 由 conftest 逐测清理 +
本文件 finally 显式清理（直插行不产生盘文件）。
"""
from __future__ import annotations
import io
import json
import re
import sqlite3
import sys
import urllib.parse
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w3rb", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w3rb"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

import openpyxl

TASK_DIR = ROOT / "17_运行数据" / "tasks"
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


# ====== 夹具与助手（与 test_records_filter_export.py 同口径） ======

def _mk_user(prefix: str):
    am = _app_mod.authm
    name = prefix + uuid.uuid4().hex[:8]
    ok, msg = am.register(name, "W3-rb-pass#2026")
    assert ok, msg
    uid = next(u["id"] for u in am.list_users(search=name) if u["username"] == name)
    assert am.approve_user(uid, 0)
    token = am.make_token(uid, am.normalize_role("user"), name)
    return SimpleNamespace(id=uid, username=name, token=token,
                           headers={"Authorization": "Bearer " + token})


def _mk_project(client, headers, name=None) -> int:
    r = client.post("/api/v2/projects",
                    json={"name": name or ("w3rb项目" + uuid.uuid4().hex[:8])},
                    headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["project"]["id"]


def _add_member(users_db, pid, uid, role="member", status="active") -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
            " VALUES(?,?,?,?, datetime('now'))", (pid, uid, role, status))
        conn.commit()
    finally:
        conn.close()


def _mk_point(client, headers, pid, lat=30.1, lng=103.1, note=None) -> dict:
    body = {"lat": lat, "lng": lng}
    if note is not None:
        body["note_name"] = note
    r = client.post(f"/api/v2/projects/{pid}/points", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["point"]


def _mk_task(client, headers, pid, point_id, tags=None) -> str:
    body = {"image_hashes": ["w3rb" + uuid.uuid4().hex[:12] + "0" * 47],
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


def _insert_task_rows(users_db, rows) -> None:
    """直插 project_tasks 行（批量）：rows = [(task_id, pid, owner_uid, created_at, point_id)]。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.executemany(
            "INSERT INTO project_tasks(task_id, project_id, owner_uid, status, created_at,"
            " point_id, image_count) VALUES(?,?,?, 'QUEUED', ?, ?, 0)",
            [(t, p, int(o), c, pt) for (t, p, o, c, pt) in rows])
        conn.commit()
    finally:
        conn.close()


def _insert_no_point_task(users_db, pid, owner_uid, task_id, created_at) -> None:
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute(
            "INSERT INTO project_tasks(task_id, project_id, owner_uid, status, created_at,"
            " point_id, image_count) VALUES(?,?,?,'QUEUED',?, NULL, 0)",
            (task_id, pid, int(owner_uid), created_at))
        conn.commit()
    finally:
        conn.close()


def _xlsx(content: bytes):
    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb.active
    return ws, [[c.value for c in row] for row in ws.iter_rows()]


def _write_report(tid, report) -> None:
    p = TASK_DIR / f"{tid}.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data["professional_report"] = report
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _uid(headers) -> int:
    return int(_app_mod.authm.verify_token(headers["Authorization"][7:])["uid"])


def _cleanup(*tids) -> None:
    for tid in tids:
        p = TASK_DIR / f"{tid}.json"
        if p.exists():
            p.unlink()


def _purge_rows(users_db, like: str) -> None:
    """删除本用例**直插**的 project_tasks / record_tags 行（W3 评审 #5）：
    ISOLATED_USERS_DB 是进程级临时库（conftest），不删会残留到同一会话的其它用例；
    auth_module.delete_user 只清 users/history/login_logs，不碰 project_tasks。"""
    conn = sqlite3.connect(str(users_db))
    try:
        conn.execute("DELETE FROM record_tags WHERE task_id LIKE ?", (like,))
        conn.execute("DELETE FROM project_tasks WHERE task_id LIKE ?", (like,))
        conn.commit()
    finally:
        conn.close()


# ====== 分页口径：缺省 20 / 封顶 200 / offset ======

def test_w3_records_pagination_default_cap_and_offsets(auth_headers, users_db):
    """缺省 limit 出 20 条（total 25）；offset=20 余 5 条；limit 不超封顶时全出；
    记录 ≥230 条时 limit=5000 实出 200（封顶生效）；offset 超总量 → 空数组但 total
    不变；limit=abc → 422（query 解析层，非 400 契约）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    owner = _uid(auth_headers)
    prefix = "ts_w3rbpg" + uuid.uuid4().hex[:4]
    url = f"/api/v2/projects/{pid}/records"
    try:
        _insert_task_rows(users_db, [
            (f"{prefix}{i:03d}", pid, owner, "2026-09-01T10:%02d:00+0800" % (i % 60),
             point["id"]) for i in range(25)])
        _insert_no_point_task(users_db, pid, owner, prefix + "nop",
                              "2026-09-01T11:00:00+0800")
        body = client.get(url, headers=auth_headers).json()
        assert body["total"] == 25 and len(body["records"]) == 20, body
        assert body["excluded_no_point"] == 1, body
        body = client.get(url + "?offset=20", headers=auth_headers).json()
        assert body["total"] == 25 and len(body["records"]) == 5, body
        body = client.get(url + "?limit=500", headers=auth_headers).json()
        assert body["total"] == 25 and len(body["records"]) == 25, body
        assert client.get(url + "?limit=abc", headers=auth_headers).status_code == 422
        # 封顶 200：加插到 230 条带点位记录
        _insert_task_rows(users_db, [
            (f"{prefix}cap{i:03d}", pid, owner, "2026-08-01T10:%02d:00+0800" % (i % 60),
             point["id"]) for i in range(205)])
        body = client.get(url + "?limit=5000", headers=auth_headers).json()
        assert body["total"] == 230 and len(body["records"]) == 200, (body["total"],
                                                                      len(body["records"]))
        body = client.get(url + "?offset=100000", headers=auth_headers).json()
        assert body["total"] == 230 and body["records"] == [], body
        # 评审 #13：导出**不分页**（列表封顶 200，导出应出全量 230；未触 5000 上限）
        _, erows = _xlsx(client.get(f"/api/v2/projects/{pid}/records/export.xlsx",
                                    headers=auth_headers).content)
        assert len(erows) - 1 == 230, len(erows)
    finally:
        _purge_rows(users_db, prefix + "%")


# ====== 点位状态展示枚举与未知值原样 ======

def test_w3_point_status_labels_and_unknown_passthrough(auth_headers, users_db):
    """点位状态列：active→'正常'、abandoned→'已废弃'、未知枚举值原样输出；
    列表与 xlsx 同口径；废弃/未知状态点位的记录仍可按 point_id 筛出（记录保留可查）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pt_active = _mk_point(client, auth_headers, pid, note="在用")
    pt_abandon = _mk_point(client, auth_headers, pid, note="将废弃")
    t_active = _mk_task(client, auth_headers, pid, pt_active["id"])
    t_abandon = _mk_task(client, auth_headers, pid, pt_abandon["id"])
    url = f"/api/v2/projects/{pid}/records"
    exp_url = f"/api/v2/projects/{pid}/records/export.xlsx"
    try:
        assert client.post(f"/api/v2/projects/{pid}/points/{pt_abandon['id']}/abandon",
                           headers=auth_headers).status_code == 200
        body = client.get(url, headers=auth_headers).json()
        by_point = {r["point_id"]: r for r in body["records"]}
        assert by_point[pt_active["id"]]["point_status"] == "active", by_point
        assert by_point[pt_abandon["id"]]["point_status"] == "abandoned", by_point
        _, rows = _xlsx(client.get(exp_url, headers=auth_headers).content)
        cell = {rr[0]: rr[3] for rr in rows[1:]}
        assert cell[pt_active["code"]] == "正常" and cell[pt_abandon["code"]] == "已废弃", cell

        # 未知枚举值（直改 DB）→ 列表与 xlsx 原样输出（不猜中文、不降级成空）
        conn = sqlite3.connect(str(users_db))
        conn.execute("UPDATE project_points SET status='merged' WHERE id=?",
                     (pt_abandon["id"],))
        conn.commit()
        conn.close()
        body = client.get(url + f"?point_id={pt_abandon['id']}", headers=auth_headers).json()
        assert body["total"] == 1 and body["records"][0]["point_status"] == "merged", body
        _, rows = _xlsx(client.get(exp_url + f"?point_id={pt_abandon['id']}",
                                   headers=auth_headers).content)
        assert rows[1][3] == "merged", rows[1]
    finally:
        _cleanup(t_active, t_abandon)


# ====== Content-Disposition 与内容长度 ======

def test_w3_export_content_disposition_and_length(auth_headers):
    """filename*=UTF-8'' 解码后逐字 '{项目名}_{YYYYMMDDHHmm}.xlsx'；ASCII 回退
    filename='records_{同 stamp}.xlsx'；Content-Length == 实际字节数。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers, name="马边地质灾害调查")
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"])
    try:
        r = client.get(f"/api/v2/projects/{pid}/records/export.xlsx", headers=auth_headers)
        assert r.status_code == 200, r.text
        cd = r.headers.get("content-disposition", "")
        m = re.search(r"filename\*=UTF-8''([^;]+)", cd)
        assert m, cd
        star = urllib.parse.unquote(m.group(1))
        assert re.fullmatch(r"马边地质灾害调查_\d{12}\.xlsx", star), star
        m2 = re.search(r'filename="([^"]+)"', cd)
        assert m2, cd
        # 回退名带项目 id（评审 #10/#21：同一分钟导出多项目不再同名）
        assert re.fullmatch(r"records_p\d+_\d{12}\.xlsx", m2.group(1)), cd
        # 两个文件名同 stamp（同一响应内一致）
        stamp_star = re.search(r"_(\d{12})\.xlsx$", star).group(1)
        stamp_plain = re.search(r"_(\d{12})\.xlsx$", m2.group(1)).group(1)
        assert stamp_star == stamp_plain, cd
        assert int(r.headers["content-length"]) == len(r.content), r.headers
    finally:
        _cleanup(tid)


# ====== xlsx 工作簿格式 ======

def test_w3_export_workbook_format(auth_headers):
    """表头 14 列（13 基础列 + 备注）全加粗、冻结首行 A2、列宽自适应（8~40 界内且长内容列宽于最小宽）；
    工作表名固定。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid, lat=30.1234567, lng=103.7654321)
    tid = _mk_task(client, auth_headers, pid, point["id"])
    try:
        ws, rows = _xlsx(client.get(f"/api/v2/projects/{pid}/records/export.xlsx",
                                    headers=auth_headers).content)
        assert len(rows[0]) == 14 and ws.freeze_panes == "A2", (rows[0], ws.freeze_panes)
        for col in range(1, 15):
            assert ws.cell(row=1, column=col).font.bold is True, col
        widths = {ws.cell(row=1, column=c).column_letter:
                  ws.column_dimensions[ws.cell(row=1, column=c).column_letter].width
                  for c in range(1, 15)}
        assert all(8 <= w <= 40 for w in widths.values()), widths
        # 长内容列（经纬度 20 字符 / 判别时间 24 字符）按内容自适应 > 最小宽 8
        assert widths["C"] >= 20 and widths["F"] >= 20, widths
    finally:
        _cleanup(tid)


# ====== W2 报告派生值 → W3 列表/导出（「未填且无报告才为 —」的另一半） ======

def test_w3_report_derived_values_reach_list_and_export(auth_headers, users_db):
    """新 schema 报告经报告端点回填摘要列后：列表 urgency/hazard/summary_text 与
    xlsx 后 6 列显示报告派生值（非「—」），且与摘要列逐字一致。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"])
    try:
        _write_report(tid, _NEW_SCHEMA_REPORT)
        assert client.get(f"/api/v2/analysis-tasks/{tid}/professional-report",
                          headers=auth_headers).status_code == 200
        row = client.get(f"/api/v2/projects/{pid}/records",
                         headers=auth_headers).json()["records"][0]
        assert (row["urgency"], row["hazard"], row["summary_text"]) == \
            ("E3", "危岩", _NEW_SCHEMA_REPORT["summary"]), row
        cols = _sql(users_db, "SELECT urgency, hazard, desc_digest, cause_digest,"
                              " plan_digest, cost_digest FROM project_tasks WHERE task_id=?",
                    (tid,))[0]
        assert (cols["urgency"], cols["hazard"]) == (row["urgency"], row["hazard"]), cols
        _, rows = _xlsx(client.get(f"/api/v2/projects/{pid}/records/export.xlsx",
                                   headers=auth_headers).content)
        assert rows[1][7:13] == ["E3", "危岩", "报告描述", "报告成因", "设置警戒", "5~8"], \
            rows[1]
    finally:
        _cleanup(tid)


# ====== owner_uid 筛选边界：左退成员可筛、跨项目探测 404 ======

def test_w3_owner_uid_filter_left_member_and_cross_project(auth_headers, users_db):
    """已退出成员（status='left'）的既有记录仍可按 owner_uid 筛出（记录可查不丢
    信息）；他项目成员在本项目筛选 → 404（防跨项目探测）。"""
    left_member = _mk_user("w3rbl_")
    other_member = _mk_user("w3rbo_")
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    pid_b = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    url = f"/api/v2/projects/{pid}/records"
    try:
        _add_member(users_db, pid, left_member.id, status="left")
        _insert_task_rows(users_db, [
            ("ts_w3rbleft" + uuid.uuid4().hex[:6], pid, left_member.id,
             "2026-09-10T09:00:00+0800", point["id"])])
        body = client.get(url + f"?owner_uid={left_member.id}", headers=auth_headers).json()
        assert body["total"] == 1, body
        assert body["records"][0]["owner_uid"] == left_member.id, body
        assert body["records"][0]["owner_name"], body
        assert client.get(url + f"?point_id={point['id']}&owner_uid={left_member.id}",
                          headers=auth_headers).json()["total"] == 1
        # 他项目成员（本项目的陌生人）→ 404
        _add_member(users_db, pid_b, other_member.id)
        assert client.get(url + f"?owner_uid={other_member.id}",
                          headers=auth_headers).status_code == 404
    finally:
        _purge_rows(users_db, "ts_w3rbleft%")   # 评审 #5：直插行不留残
        _app_mod.authm.delete_user(left_member.id)
        _app_mod.authm.delete_user(other_member.id)


# ====== excluded_no_point 与筛选同口径 ======

def test_w3_excluded_no_point_respects_filters(auth_headers, users_db):
    """无点位记录（带标签）在 tag 筛选下计入 excluded_no_point，在 point_id /
    日期筛选下不计（0）；无筛选时计数 1 且不进 records；tag 空值=不筛。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    point = _mk_point(client, auth_headers, pid)
    tid = _mk_task(client, auth_headers, pid, point["id"], tags=["共同标签"])
    url = f"/api/v2/projects/{pid}/records"
    nopoint = "ts_w3rbnp" + uuid.uuid4().hex[:6]
    try:
        _insert_no_point_task(users_db, pid, _uid(auth_headers), nopoint,
                              "2026-09-20T09:00:00+0800")
        conn = sqlite3.connect(str(users_db))
        conn.execute("INSERT INTO record_tags(task_id, project_id, tag, created_at)"
                     " VALUES(?,?,?, datetime('now'))", (nopoint, pid, "共同标签"))
        conn.commit()
        conn.close()
        body = client.get(url, headers=auth_headers).json()
        assert body["total"] == 1 and body["excluded_no_point"] == 1, body
        body = client.get(url + "?tag=共同标签", headers=auth_headers).json()
        assert body["total"] == 1 and body["excluded_no_point"] == 1, body
        assert nopoint not in {r["task_id"] for r in body["records"]}, body
        body = client.get(url + f"?point_id={point['id']}", headers=auth_headers).json()
        assert body["total"] == 1 and body["excluded_no_point"] == 0, body
        body = client.get(url + "?date_from=2030-01-01", headers=auth_headers).json()
        assert body["total"] == 0 and body["excluded_no_point"] == 0, body
        # tag 空值（空串/纯空白）= 不筛；逗号自 W3 评审 #6 起是**字面标签**
        # （重复参数 + 完整标签精确匹配，不再按逗号拆分）
        body = client.get(url + "?tag=", headers=auth_headers).json()
        assert body["total"] == 1 and body["excluded_no_point"] == 1, body
        body = client.get(url + "?tag=%20", headers=auth_headers).json()
        assert body["total"] == 1 and body["excluded_no_point"] == 1, body
        body = client.get(url + "?tag=,", headers=auth_headers).json()
        assert body["total"] == 0 and body["excluded_no_point"] == 0, body
    finally:
        _purge_rows(users_db, nopoint)   # 评审 #5：无点位直插行 + 其 tag 行不留残
        _cleanup(tid)


# ====== 越权/未认证：两条新路由 401 ======

def test_w3_records_routes_require_token(auth_headers):
    """无 Authorization 头 / 坏令牌：/records 与 export.xlsx 一律 401（strict 默认）。"""
    client = TestClient(_app_mod.app)
    pid = _mk_project(client, auth_headers)
    calls = (f"/api/v2/projects/{pid}/records",
             f"/api/v2/projects/{pid}/records/export.xlsx")
    for url in calls:
        assert client.get(url, headers={}).status_code == 401, url
        assert client.get(url, headers={"Authorization": "Bearer not-a-valid-token"}
                          ).status_code == 401, url
