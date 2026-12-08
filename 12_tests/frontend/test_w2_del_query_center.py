# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w2_del_query_center.py - W2 前端三项升级（云端实测反馈①②③）

覆盖工单 W2 验收：
- A1 ①项目卡删除入口：仅创建者/admin 可见（my_role=='owner'|'admin' 才渲染
  .proj-del）；确认弹窗文案含「点位与判别记录保留备查」；确认后 DELETE
  /api/v2/projects/{pid} 并刷新列表（Playwright 端到端：owner 见入口+弹窗文案
  逐字断言+删除后卡片消失；member 无入口）
- A2 ④✎菜单删除点位：仅建点人（can_manage，✎ 同口径）；无记录（task_count==0）
  可删（确认后 DELETE → 回 #p/{pid}/map 且标记消失+本地缓存剔除）；有记录置灰
  disabled 并提示「已有判别记录，请使用废弃」（后端 409 兜底文案同源）
- A3 ⑧查询中心：结果列表每行 点位编号/备注名/判别人/时间/等级带色/灾种/标签
  （/records 出参取数面）+「在地图上查看」→ #p/{pid}/map?focus={point_id}；
  ②地图 focusId → flyTo 该标记 + 气泡显示编号/备注 + .pt-marker--focus 高亮
  （5 秒消退）；v2_ui 路由对带 query 的 hash 兼容（isV2Route/V2_RE 取 ? 前路径）
- A4 导出不回归：#expBtn 主按钮、doExport、Blob 下载面（fetchBlob/
  URL.createObjectURL）原样在位
- A5 版本四处同步：index.html ?v= / SW ASSETS / CACHE 注释链 / 本文件钉死断言
  （styles v42 / v2_map v27 / v2_export v11 / v2_ui v8 / geohazard-v59；双向逐字
  对账由 test_w6_version_closure.py 收口，此处锁 index 逐字挂载+注释链登记）

静态断言（读文件即判定）+ Node 纯函数（isV2Route 带 query）+ Playwright 真实后端
端到端（注册→审批→登录→真实端点，与 test_web_v2_shell.py 同口径；记录经 QUEUED
伪 hash 建单 + PATCH record 造数，与 test_web_export_screen.py::_seed 同口径）。
"""
from __future__ import annotations

import json
import re
import subprocess
import urllib.request
import uuid
from pathlib import Path

import pytest

pytest.importorskip("playwright")

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
ADMIN_USER, ADMIN_PASS = "admin", "Geohazard@2026"
USER_PASS = "W2-del-pass#2026"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== A1：①项目卡删除入口（静态面）======

def test_a1_del_project_entry_static():
    v2 = _read("v2_ui.js")
    # 可见性口径：仅 my_role owner/admin 渲染入口（member 卡无 .proj-del）
    assert "var canDel = (p.my_role === 'owner' || p.my_role === 'admin');" in v2
    assert "proj-del" in v2 and "data-del-pid" in v2
    # 卡点击分流：删除入口不触发进图（closest 分流）
    assert "ev.target.closest('.proj-del')" in v2
    assert "go('p/' + c.dataset.pid + '/map')" in v2
    # 确认弹窗文案（工单 A1 逐字要求）
    dp = _fn_body(v2, "function confirmDeleteProject(pid) {")
    assert "删除后项目将从列表消失，成员无法访问；点位与判别记录保留备查。确定删除？" in dp
    # DELETE 调用 + 成功刷新列表 + 失败中文映射（不透传英文 detail）
    assert "callApi('/api/v2/projects/' + pid, { method: 'DELETE' }, 15000)" in dp
    assert "loadProjects()" in dp
    assert "仅项目创建者或管理员可删除" in dp and "项目不存在或已删除" in dp


# ====== A2：④✎菜单删除点位（静态面）======

def test_a2_del_point_entry_static():
    v2m = _read("v2_map.js")
    draw = _fn_body(v2m, "function drawRecords(pid, ptid, data) {")
    # 无记录可删判定：task_count==0（/points/{id} 出参 task_count）
    assert "var canDel = !(point.task_count > 0);" in draw
    assert "'recDelPoint'" in draw
    # 有记录置灰 + 提示文案（工单 A2 逐字）
    assert "(canDel ? '' : ' disabled') + '>删除点位</button>'" in draw
    assert "已有判别记录，请使用废弃" in draw
    # 删除处理：confirm → DELETE → 缓存剔除 → 回地图
    h = _fn_body(v2m, "if (delp) delp.onclick = function () {")
    assert "if (delp.disabled) return;" in h
    assert "callApi('/api/v2/projects/' + pid + '/points/' + ptid, { method: 'DELETE' }, 15000)" in h
    assert "cached.points.filter" in h and "savePtsCache(pid, cached.points)" in h
    assert "go('p/' + pid + '/map')" in h
    # 409 兜底文案与后端 detail 同源（point_auth.delete_point）
    assert "该点位已有判别记录，请使用废弃功能" in h
    assert "仅点位创建者可删除" in h and "点位不存在或已被删除" in h


# ====== A3：⑧查询中心 + ②focus（静态面）======

def test_a3_query_center_and_focus_static():
    exp = _read("v2_export.js")
    # 结果列表容器 + 行渲染（六字段取数面=/records 出参）
    assert 'id="expResults"' in exp
    dr = _fn_body(exp, "function drawResults(records, total) {")
    for field in ("rec.point_code", "rec.point_name", "rec.owner_name",
                  "rec.created_at", "rec.urgency", "rec.hazard", "rec.tags"):
        assert field in dr, f"结果行缺取数面 {field}"
    assert "exp-row__go" in dr and "在地图上查看" in dr
    # 20261127 用户反馈：标签不再带「#」前缀（#滑坡 → 滑坡）；识别人员靠右（.exp-row__who）
    assert 'rec-tag">\' + esc(t)' in dr, "标签渲染须为无前缀形式（rec-tag\">\' + esc(t)）"
    assert 'rec-tag">#' not in dr, "标签前缀「#」已按用户要求移除，不得回流"
    assert "exp-row__who" in dr, "主行须含识别人员右侧定位 span（.exp-row__who）"
    # 等级带色经 levels.js 唯一映射源（禁硬编码色值/等级 class）
    assert "lv.badgeHtml(rec.urgency || '')" in dr
    # focus 跳转（工单 A3 路由形态逐字）
    assert "go('p/' + pid + '/map?focus=' + encodeURIComponent(ptid))" in dr
    # 列表与命中数同参（buildQuery）+ 截断提示
    assert "var qList = new URLSearchParams(q.toString());" in exp
    assert "仅显示前 " in exp and "导出 Excel" in exp

    v2 = _read("v2_ui.js")
    # 路由带 query 兼容：isV2Route/分发取 ? 前路径；focus 解析传入②
    assert "function routePath(r)" in v2 and "function routeQuery(r)" in v2
    rr = _fn_body(v2, "function renderRoute(route, main) {")
    assert "V2_RE.exec(routePath(route))" in rr
    assert "new URLSearchParams(routeQuery(route)).get('focus')" in rr
    assert "vm.renderMapScreen(main, pid, focus)" in rr

    v2m = _read("v2_map.js")
    # ②签名收 focus；标记按 id 索引；flyTo+气泡+高亮+5 秒消退；仅应用一次
    assert "function renderMapScreen(main, pid, focus) {" in v2m
    dm = _fn_body(v2m, "function drawMarkers(points, offline) {")
    assert "MAP.markers[String(p.id)] = { marker: mk, p: p };" in dm
    assert "focusPoint(entry)" in dm and "MAP.focusId = null" in dm
    fp = _fn_body(v2m, "function focusPoint(entry) {")
    assert "map.flyTo([p.lat, p.lng]" in fp
    assert "L.popup(" in fp and "closePopup(popup)" in fp
    assert "pt-marker--focus" in fp
    assert "}, 5000);" in fp
    # 换屏清 focus 定时器（防操作已销毁地图）
    dm2 = _fn_body(v2m, "function destroyMap() {")
    assert "clearTimeout(FOCUS_TIMER)" in dm2


# ====== A4：导出不回归（静态面）======

def test_a4_export_button_intact_static():
    exp = _read("v2_export.js")
    assert "id=\"expBtn\"" in exp and ">导出 Excel</button>" in exp
    assert "$('expBtn').onclick = doExport;" in exp
    assert "fetchBlob('/api/v2/projects/' + ST.pid + '/records/export.xlsx?' + q.toString())" in exp
    assert "URL.createObjectURL(blob)" in exp
    assert "window.__ghzV2Export = { renderExport: renderExport, buildQuery: buildQuery };" in exp


# ====== A5：版本四处同步（本文件钉死断言）======

def test_a5_version_pins_four_places():
    html = _read("index.html")
    sw = _read("geohazard-sw.js")
    # index 逐字挂载新版本（styles/v2_export/v2_ui 本票 bump；v2_map 随 G1 至 v25）
    # 20261118 分支C·断言翻转登记：styles v41→42 / CACHE v48→v49 为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    for ref in ("styles.css?v=46", "v2_map.js?v=30", "v2_export.js?v=16", "v2_ui.js?v=9"):
        assert ref in html, f"index.html 应挂载 {ref}（本票 bump）"
    # SW ASSETS 逐字同步（双向逐字对账由 test_w6_version_closure 收口）
    for entry in ("'/static/styles.css?v=46'", "'/static/v2_map.js?v=30'",
                  "'/static/v2_export.js?v=16'", "'/static/v2_ui.js?v=9'"):
        assert entry in sw, f"SW ASSETS 应同步 {entry}"
    # G1 RCA 修复 bump 到 v43（v42 的 G3/G1 历史保留；v41 等已发布记录保留）
    assert "const CACHE = 'geohazard-v59';" in sw, "CACHE 应 bump 到 v49（20261118 分支C·UX：顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 42→44）"
    assert "v39：" in sw and "v38：" in sw and "v37：再次识别按钮+L0缺费明示" in sw
    assert "v35：⑧往返保留筛选+截断按total精判+结果列表失败重试+④加载失败中文映射" in sw
    # 双向对账复述（快速失败面；全量对账在 test_w6_version_closure）
    index_refs = set(re.findall(r'(?:src|href)="(/static/[^"]+\?v=\d+)"', html))
    sw_refs = set(re.findall(r"'(/static/[^']+\?v=\d+)'", sw))
    assert index_refs == sw_refs, f"index/SW 版本引用集合不等：{index_refs ^ sw_refs}"


# ====== 评审修复：⑧往返保留筛选 / 截断精判 / 失败重试 / ④中文映射（静态面）======

def test_export_roundtrip_retention_and_retry_static():
    exp = _read("v2_export.js")
    render = _fn_body(exp, "function renderExport(main, pid) {")
    # 同 pid 再入保留四筛选（⑧→②核对→⋱返回⑧ 往返对比场景，评审#4）
    assert "if (ST.pid !== pid) {" in render
    assert "ST.pid = pid; ST.busy = false; ST.filename = '';" in render
    assert "if (ST.point) sel.value = ST.point;" in render
    assert "if (ST.owner) sel.value = ST.owner;" in render
    assert "if (ST.tags.indexOf(b.dataset.t) >= 0) b.classList.add('exp-chip--on');" in render
    assert "'input[name=\"expPreset\"][value=\"' + ST.preset + '\"]'" in render
    # 截断精判（评审#5）：用 /records 出参 total，恰等上限不误报
    assert "drawResults((r && r.records) || [], (r && r.total) || 0);" in exp
    dr = _fn_body(exp, "function drawResults(records, total) {")
    assert "var truncated = (total > 0 ? total : records.length) > LIST_LIMIT;" in dr
    # 结果列表失败态带重试入口（评审#6，①②④同款全站口径）
    assert 'id="expListRetry"' in exp and "if (rb) rb.onclick = function () { refreshCount(); };" in exp


def test_records_load_failure_status_mapping_static():
    v2m = _read("v2_map.js")
    rr = _fn_body(v2m, "function renderRecordsScreen(main, pid, ptid) {")
    # 404/403 中文映射（评审#7，与删除入口文案同款口径），重试入口保留
    assert "'点位不存在或已被删除'" in rr
    assert "'无权访问该点位'" in rr
    assert "id=\"recRetry\"" in rr and "renderRecordsScreen(main, pid, ptid)" in rr


# ====== G4：⑧查询中心「查看结果」直达⑥（地图查看降为次要）======

def test_g4_query_center_view_result_direct_link():
    """工单 G4：结果列表每行取 /records 已下发的 task_id（project_auth.py:2398
    SELECT、:2507 _record_out），行与主按钮直达 #p/{pid}/result/{task_id}；
    「在地图上查看」保留为次要动作（核对点位位置仍需地图）。"""
    exp = _read("v2_export.js")
    dr = _fn_body(exp, "function drawResults(records, total) {")
    # task_id 落入行数据面（此前被丢弃）
    assert "data-task-id=\"' + esc(rec.task_id) + '\"" in dr, \
        "行应带 data-task-id（/records 出参已有）"
    # 主按钮「查看结果」+ 次要「在地图上查看」并存
    assert "查看结果" in dr and "在地图上查看" in dr
    assert 'class="btn-mini ok exp-row__view"' in dr, "查看结果应为主样式（ok）"
    assert 'class="btn-mini exp-row__go"' in dr, "在地图上查看应为次要样式（无 ok）"
    # 行点击/键盘/主按钮 → ⑥；地图按钮 → ②focus（stopPropagation 分流）
    # 20261127 实测反馈（落地效果专家 high #2）：带 from=export——结果页顶栏「←」据此
    # 回到查询中心（原硬编码回点位记录页，要回列表得再点 3 次且滚动位置重置）
    assert "go('p/' + pid + '/result/' + encodeURIComponent(tid) + '?from=export')" in dr, \
        "行/查看结果应直达⑥结果页并带来源标记"
    assert "go('p/' + pid + '/map?focus=' + encodeURIComponent(ptid))" in dr, \
        "在地图上查看应保留 focus 跳转"
    assert "if (viewBtn) viewBtn.onclick = function (ev) { ev.stopPropagation(); act(); };" in dr
    # 空 task_id 时不跳⑥（防御：避免拼出 #p/1/result/undefined）
    assert "var act = function () { if (tid) go(" in dr

    css = _read("styles.css")
    view = re.search(r"\.exp-row__view\{([^}]*)\}", css)
    go_rule = re.search(r"\.exp-row__go\{([^}]*)\}", css)
    assert view and "font-weight:700" in view.group(1), "查看结果应加重（主）"
    assert go_rule and "background:#f2f8f6" in go_rule.group(1), "地图查看应降为浅色次要按钮"


# ====== Node 纯函数：isV2Route 对带 query 的路由判定（A3 路由面）======

_NODE_HARNESS = r"""
globalThis.window = globalThis;
const fs = require('fs');
const src = fs.readFileSync(process.env.GHZ_STATIC + '/v2_ui.js', 'utf8');
new Function(src)();
const v = window.__ghzV2;
const out = {
  mapFocus: v.isV2Route('p/3/map?focus=7'),
  mapPlain: v.isV2Route('p/3/map'),
  records: v.isV2Route('p/3/records/9'),
  main: v.isV2Route('projects'),
  bad: v.isV2Route('judge'),
  badDeep: v.isV2Route('p/3/unknown?focus=7')
};
console.log(JSON.stringify(out));
"""


def test_is_v2_route_accepts_query_strings():
    if not shutil_which("node"):
        pytest.skip("node 不可用：路由 query 兼容由 Playwright 用例覆盖")
    import os
    env = dict(os.environ, GHZ_STATIC=str(STATIC))
    r = subprocess.run(["node", "-e", _NODE_HARNESS], env=env, timeout=30,
                       capture_output=True, text=True, cwd=str(ROOT))
    assert r.returncode == 0, f"node 执行失败：{r.stderr[-500:]}"
    o = json.loads(r.stdout.strip().splitlines()[-1])
    # 带 query 的 focus 路由必须判定为 v2 路由（⑧→②跳转不落占位屏）
    assert o["mapFocus"] is True and o["mapPlain"] is True and o["records"] is True
    assert o["main"] is True and o["bad"] is False and o["badDeep"] is False


def shutil_which(name: str):
    import shutil
    return shutil.which(name)


# ====== Playwright 端到端（真实后端）======

def _http(server_url: str, method: str, path: str, token: str = "", payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _mk_user(server_url: str, tag: str) -> str:
    name = f"w2del{tag}_" + uuid.uuid4().hex[:8]
    resp = _http(server_url, "POST", "/auth/register", payload={
        "username": name, "password": USER_PASS, "confirm_password": USER_PASS,
        "real_name": "W2删除" + tag.upper(), "department": "地灾所"})
    assert resp.get("ok"), f"注册失败：{resp}"
    return name


def _login_token(server_url: str, username: str, password: str) -> str:
    resp = _http(server_url, "POST", "/auth/login",
                 payload={"username": username, "password": password})
    assert resp.get("ok"), f"登录失败：{resp}"
    return resp["data"]["token"]


def _approve(server_url: str, usernames: list) -> dict:
    token = _login_token(server_url, ADMIN_USER, ADMIN_PASS)
    users = _http(server_url, "GET", "/admin/users", token=token).get("users", [])
    ids = {}
    for want in usernames:
        row = next((u for u in users if u.get("username") == want), None)
        assert row is not None, f"用户 {want} 不在管理列表"
        resp = _http(server_url, "POST", f"/admin/users/{row['id']}/approve", token=token)
        assert resp.get("ok"), f"审批失败：{resp}"
        ids[want] = row["id"]
    return ids


def _login_ui(page, server_url: str, username: str, password: str, expect_hash: str) -> None:
    page.goto(server_url.rstrip("/") + "/login", wait_until="load", timeout=30000)
    page.wait_for_selector("#loginForm", state="visible", timeout=15000)
    page.fill("#loginUser", username)
    page.fill("#loginPass", password)
    page.click("#btnLogin")
    page.wait_for_function(f"location.hash === '{expect_hash}'", timeout=20000)


def _seed_with_member(server_url: str) -> dict:
    """A 建项目+一点位；邀请 B 入项目（accept 后为 member，无删除入口面）。"""
    name_a = _mk_user(server_url, "a")
    name_b = _mk_user(server_url, "b")
    ids = _approve(server_url, [name_a, name_b])
    tok_a = _login_token(server_url, name_a, USER_PASS)
    tok_b = _login_token(server_url, name_b, USER_PASS)
    pid = _http(server_url, "POST", "/api/v2/projects", token=tok_a,
                payload={"name": "W2删除验证" + uuid.uuid4().hex[:5]})["project"]["id"]
    pt = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=tok_a,
               payload={"lat": 28.45, "lng": 103.55, "note_name": "坡脚"})["point"]
    inv = _http(server_url, "POST", f"/api/v2/projects/{pid}/invitations", token=tok_a,
                payload={"user_id": ids[name_b]})["invitation"]
    acc = _http(server_url, "POST", f"/api/v2/invitations/{inv['id']}/accept", token=tok_b)
    assert acc.get("ok") is True, acc
    return {"pid": pid, "pt": pt, "name_a": name_a, "name_b": name_b,
            "tok_a": tok_a, "tok_b": tok_b}


def _add_record(server_url: str, seed: dict, point_id: int, tok: str) -> str:
    """QUEUED 伪 hash 建单 + PATCH record 打等级/灾种/标签（同 _seed 口径）。"""
    t = _http(server_url, "POST", "/api/v2/analysis-tasks", token=tok,
              payload={"image_hashes": ["w2del-" + uuid.uuid4().hex[:12]],
                       "project_id": seed["pid"], "point_id": point_id})["task_id"]
    pr = _http(server_url, "PATCH", f"/api/v2/analysis-tasks/{t}/record", token=tok,
               payload={"urgency": "E2", "hazard": "危岩", "tags": ["坡脚"]})
    assert pr.get("record", {}).get("tags") == ["坡脚"], pr
    return t


def test_a1_owner_sees_delete_member_not_and_delete_roundtrip(server_url, browser):
    seed = _seed_with_member(server_url)
    pid = seed["pid"]
    gone = f"!document.querySelector('.proj-card[data-pid=\"{pid}\"]')"
    # 先验 member（删除前）：项目可见但无删除入口（顺序敏感：owner 删除后项目从
    # 成员列表一并消失——设计决策「列表/邀请/访问全部消失」，届时无从验「无入口」）
    page2 = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page2, server_url, seed["name_b"], USER_PASS, "#projects")
        page2.wait_for_selector(".proj-card", timeout=15000)
        assert page2.locator(".proj-del").count() == 0, "member 卡不应有删除入口"
    finally:
        page2.close()
    # owner：删除入口可见；弹窗文案逐字含「点位与判别记录保留备查」；确认后卡片消失
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.wait_for_selector(".proj-card", timeout=15000)
        n = page.locator(".proj-card").count()
        assert n >= 1, "owner 应至少看到 1 张项目卡"
        dels = page.locator(".proj-del")
        assert dels.count() == n, "owner 的每张自建项目卡都应有删除入口"
        # 2026-10-05：原生 confirm 改页面内确认框（内嵌浏览器兼容）——点删除后
        # 断言确认框文案，再点确认按钮（第一个按钮为主操作）
        dels.first.click()
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        box_text = page.locator("#ghzConfirmBox").inner_text()
        assert "点位与判别记录保留备查" in box_text, box_text
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_function(gone, timeout=15000)
    finally:
        page.close()


def test_a2_del_point_no_record_roundtrip_and_disabled_with_records(server_url, browser):
    seed = _seed_with_member(server_url)
    pid, pt = seed["pid"], seed["pt"]
    _add_record(server_url, seed, pt["id"], seed["tok_a"])   # 有记录点位（置灰面）
    pt_free = _http(server_url, "POST", f"/api/v2/projects/{pid}/points",
                    token=seed["tok_a"], payload={"lat": 28.46, "lng": 103.56,
                                                  "note_name": "可删点"})["point"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        # 有记录点位：✎ 菜单内删除按钮置灰 + 提示「已有判别记录，请使用废弃」
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/records/{pt['id']}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#recEdit", timeout=20000)
        page.click("#recEdit")
        page.wait_for_selector("#recDelPoint", state="visible", timeout=15000)
        assert page.locator("#recDelPoint").is_disabled(), "有记录点位删除按钮应置灰"
        assert "已有判别记录，请使用废弃" in page.inner_text("#recManage")
        # 无记录点位：确认后删除 → 回 #p/{pid}/map 且标记消失
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/records/{pt_free['id']}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#recEdit", timeout=20000)
        page.click("#recEdit")
        page.wait_for_selector("#recDelPoint", state="visible", timeout=15000)
        assert not page.locator("#recDelPoint").is_disabled(), "无记录点位删除按钮应可用"
        page.click("#recDelPoint")
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_function(f"location.hash === '#p/{pid}/map'", timeout=15000)
        page.wait_for_selector(".pt-marker", timeout=20000)
        page.wait_for_function(
            f"!document.querySelector('.pt-marker[data-point-id=\\'{pt_free['id']}\\']')",
            timeout=15000)
        assert page.locator(f".pt-marker[data-point-id='{pt['id']}']").count() == 1, \
            "有记录点位标记不受牵连"
    finally:
        page.close()


def test_a3_query_center_rows_and_focus_jump(server_url, browser):
    seed = _seed_with_member(server_url)
    pid, pt = seed["pid"], seed["pt"]
    _add_record(server_url, seed, pt["id"], seed["tok_a"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/export",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#expBtn", timeout=20000)
        assert page.locator("#expBtn").inner_text().strip() == "导出 Excel"
        # 结果列表：行六字段（编号/备注/判别人/时间/等级徽章/灾种/标签）
        page.wait_for_selector(".exp-row", timeout=20000)
        row = page.locator(".exp-row").first
        assert pt["code"] in row.inner_text(), "行应含点位编号"
        assert "坡脚" in row.inner_text(), "行应含备注名"
        assert "W2删除A" in row.inner_text(), "行应含判别人"
        assert "危岩" in row.inner_text(), "行应含灾种"
        # 20261127 用户反馈翻转：展示标签去「#」前缀（输入框/筛选 chips 不受影响）
        _row_txt = row.inner_text()
        assert "坡脚" in _row_txt, "行应含标签"
        assert "#坡脚" not in _row_txt, "展示标签不得再带「#」前缀"
        assert row.locator(".lv-badge").count() == 1, "行应含等级带色徽章"
        assert "在地图上查看" in row.inner_text()
        # 点击行按钮 → #p/{pid}/map?focus={point_id} → flyTo+气泡高亮
        page.click(".exp-row .exp-row__go")
        page.wait_for_function(
            f"location.hash === '#p/{pid}/map?focus={pt['id']}'", timeout=15000)
        page.wait_for_selector(".pt-marker--focus", timeout=20000)
        page.wait_for_selector(".leaflet-popup-content", timeout=15000)
        assert pt["code"] in page.inner_text(".leaflet-popup-content"), "气泡应含点位编号"
    finally:
        page.close()


def _admin_uid(server_url: str) -> int:
    token = _login_token(server_url, ADMIN_USER, ADMIN_PASS)
    users = _http(server_url, "GET", "/admin/users", token=token).get("users", [])
    row = next(u for u in users if u.get("username") == ADMIN_USER)
    return int(row["id"])


def test_a1_admin_sees_delete_entry_and_deletes(server_url, browser):
    """评审#2/#8：真实 admin 账号端到端——owner 邀请全局 admin 入项目后，admin 登录
    应在**非自己创建**的项目卡上看到删除入口，且确认删除成功（A1 三角色覆盖）。"""
    seed = _seed_with_member(server_url)
    pid = seed["pid"]
    # owner 邀请默认 admin 账号入项目（真实端点；admin 账号已审批可被邀请）
    inv = _http(server_url, "POST", f"/api/v2/projects/{pid}/invitations",
                token=seed["tok_a"], payload={"user_id": _admin_uid(server_url)})["invitation"]
    tok_admin = _login_token(server_url, ADMIN_USER, ADMIN_PASS)
    acc = _http(server_url, "POST", f"/api/v2/invitations/{inv['id']}/accept", token=tok_admin)
    assert acc.get("ok") is True, acc

    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        # admin 登录落地 #users（isAdmin fallback），切到 #projects 看成员项目卡
        _login_ui(page, server_url, ADMIN_USER, ADMIN_PASS, "#users")
        page.goto(server_url.rstrip("/") + "/user/home#projects", wait_until="load")
        page.wait_for_selector(".proj-card", timeout=20000)
        card = page.locator(f".proj-card[data-pid='{pid}']")
        assert card.count() == 1, "admin 应看到其成员项目卡"
        assert card.locator(".proj-del").count() == 1, "admin 对非 owner 项目卡应见删除入口"
        # admin 确认删除 → 卡片消失（后端 owner/admin 可删，幂等 200）
        card.locator(".proj-del").click()
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        bt = page.locator("#ghzConfirmBox").inner_text()
        assert "点位与判别记录保留备查" in bt, bt
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_function(
            f"!document.querySelector('.proj-card[data-pid=\"{pid}\"]')", timeout=15000)
    finally:
        page.close()


def test_export_filters_survive_roundtrip(server_url, browser):
    """评审#4：⑧设筛选→②核对→⋱返回⑧，同 pid 再次进入保留四筛选（不用重设），
    结果列表与命中数按保留条件直出——云端反馈③『搜索→跳地图核对→再决定导出』
    多次往返对比的核心场景。"""
    seed = _seed_with_member(server_url)
    pid, pt = seed["pid"], seed["pt"]
    _add_record(server_url, seed, pt["id"], seed["tok_a"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/export",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".exp-row", timeout=20000)
        # 设筛选：点位下拉选 pt（1 条）
        page.wait_for_function(
            "document.getElementById('expPoint') && document.getElementById('expPoint').options.length >= 2",
            timeout=15000)
        page.select_option("#expPoint", str(pt["id"]))
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('1 条') >= 0", timeout=15000)
        # 命中数与结果列表是两次独立请求：count 先到、列表后到属正常顺序。
        # 原断言紧跟在 count 之后会间歇性读到旧 DOM/加载占位（打回 #2 实测 0==1），
        # 改为与下方往返断言同款的等待式断言，意图不变、只消除请求竞态。
        page.wait_for_function(
            "document.querySelectorAll('.exp-row').length === 1", timeout=15000)
        assert page.locator(".exp-row").count() == 1
        # 往返：⑧→②（返回键）→⋱（回到⑧）
        page.click("#expBack")
        page.wait_for_function(f"location.hash === '#p/{pid}/map'", timeout=15000)
        page.wait_for_selector("#mapExport", timeout=20000)
        page.click("#mapExport")
        page.wait_for_function(f"location.hash === '#p/{pid}/export'", timeout=15000)
        # 保留断言：点位下拉仍选中 pt、命中数仍 1 条、结果行仍 1 行（无需重设筛选）
        page.wait_for_function(
            "document.getElementById('expPoint') && "
            f"document.getElementById('expPoint').value === '{pt['id']}'", timeout=15000)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('1 条') >= 0", timeout=15000)
        page.wait_for_function(
            "document.querySelectorAll('.exp-row').length === 1", timeout=15000)   # 列表响应晚于命中数，等待式断言
        assert page.locator(".exp-row").count() == 1, "往返后结果列表应按保留筛选直出"
    finally:
        page.close()
