# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_web_export_screen.py - W4 ⑧筛选与导出（web）

覆盖工单 W4 验收：
- 代码断言：导出实现含 URL.createObjectURL 且不含 window.open（令牌不进 URL——
  /api/v2 仅认 Authorization 头，跨页导航请求带不了令牌，工单 Blob 取舍）；
  时间预设读取 /records 出参 server_today（服务端日历日基准，不取设备本地日历日）；
  命中数与导出共用 buildQuery（「导出与当前筛选一致」的前端保证）
- Playwright 结构：⑧屏四筛选控件（点位/判别人下拉、标签 chips、时间预设+自定义区间）
  + 命中数节点 + 导出按钮在位；候选集来自 /records/options；筛选变更刷新命中数
- Playwright 端到端下载：page.expect_download 捕获 Blob 下载——文件名取
  Content-Disposition（'{项目名}_{stamp}.xlsx'），openpyxl 解析表头逐字等于
  EXPORT_COLUMNS 13 列（record_routes.py:71-73 字面常量同源）、行集与筛选一致、
  表头无「修改次数」（D16/定稿 UI 验收 L255）
- e2e（真实后端）：造不同标签/判别人记录 → 四种单筛与组合筛 total 断言 →
  服务端导出同参字节流逐字验证；日期筛选以 server_today 基准（今日区间命中全部
  今日记录、明日区间 0 条）
- 空结果导出仅表头（200）；超 EXPORT_ROW_LIMIT 400 的前端文案「记录过多，请收窄
  筛选范围后导出」（静态断言，5000 行造数不现实）

鉴权路径：HTTP 注册 → 默认管理员审批（auth_module.py:136 子库首启动种子）→ 全真实
端点；不直写库（pytest 进程与 uvicorn 子进程两份连接）。
"""
from __future__ import annotations

import io
import json
import re
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from _asset_sync import assert_registered_both

import pytest

pytest.importorskip("playwright")

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
ADMIN_USER, ADMIN_PASS = "admin", "Geohazard@2026"
USER_PASS = "W4-export-pass#2026"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _http(server_url: str, method: str, path: str, token: str = "", payload: dict | None = None) -> dict:
    # query 含中文（如 tag=坡脚）时按 RFC 3986 编码，避免 http client UnicodeEncodeError
    if "?" in path:
        base, _, qs = path.partition("?")
        path = base + "?" + urllib.parse.urlencode(
            urllib.parse.parse_qsl(qs, keep_blank_values=True))
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _mk_user(server_url: str, tag: str) -> str:
    name = f"w4{tag}_" + uuid.uuid4().hex[:8]
    resp = _http(server_url, "POST", "/auth/register", payload={
        "username": name, "password": USER_PASS, "confirm_password": USER_PASS,
        "real_name": "W4测试" + tag.upper(), "department": "地灾所"})
    assert resp.get("ok"), f"注册失败：{resp}"
    return name


def _login_token(server_url: str, username: str, password: str) -> str:
    resp = _http(server_url, "POST", "/auth/login",
                 payload={"username": username, "password": password})
    return resp["data"]["token"]


def _approve(server_url: str, usernames: list[str]) -> dict:
    token = _login_token(server_url, ADMIN_USER, ADMIN_PASS)
    users = _http(server_url, "GET", "/admin/users", token=token).get("users", [])
    ids = {}
    for want in usernames:
        row = next((u for u in users if u.get("username") == want), None)
        assert row is not None
        resp = _http(server_url, "POST", f"/admin/users/{row['id']}/approve", token=token)
        assert resp.get("ok"), f"审批失败：{resp}"
        ids[want] = row["id"]
    return ids


def _seed(server_url: str) -> dict:
    """A 建项目+两点位；邀请 B 入项目（accept 后为 member）；A/B 各建带不同标签的
    记录（伪 hash QUEUED 任务 + 各自 PATCH record 打标签/灾种，owner=建单人）。
    返回 {pid, pt1, pt2, uid_a, uid_b, name_a, token_a, token_b}。"""
    name_a = _mk_user(server_url, "a")
    name_b = _mk_user(server_url, "b")
    ids = _approve(server_url, [name_a, name_b])
    token = _login_token(server_url, name_a, USER_PASS)
    tok_b = _login_token(server_url, name_b, USER_PASS)
    pid = _http(server_url, "POST", "/api/v2/projects", token=token,
                payload={"name": "W4导出验证" + uuid.uuid4().hex[:5]})["project"]["id"]
    pt1 = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=token,
                payload={"lat": 28.45, "lng": 103.55, "note_name": "坡脚"})["point"]["id"]
    pt2 = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=token,
                payload={"lat": 28.46, "lng": 103.56, "note_name": "沟口"})["point"]["id"]
    # B 入项目：A 定向邀请 → B 本人 accept（A3：accept 落 active 成员行）
    inv = _http(server_url, "POST", f"/api/v2/projects/{pid}/invitations", token=token,
                payload={"user_id": ids[name_b]})["invitation"]
    acc = _http(server_url, "POST", f"/api/v2/invitations/{inv['id']}/accept", token=tok_b)
    assert acc.get("ok") is True, acc

    def mk_task(point_id: int, who_token: str, tags: list) -> None:
        """建单（owner=令牌持有人）→ 本人 PATCH 打等级/灾种/标签（D1 仅判别人可改）。"""
        t = _http(server_url, "POST", "/api/v2/analysis-tasks", token=who_token,
                  payload={"image_hashes": ["w4e2-" + uuid.uuid4().hex[:12]],
                           "project_id": pid, "point_id": point_id})["task_id"]
        pr = _http(server_url, "PATCH", f"/api/v2/analysis-tasks/{t}/record", token=who_token,
                   payload={"urgency": "E2", "hazard": "危岩", "tags": tags})
        assert pr.get("record", {}).get("tags") == tags, pr

    mk_task(pt1, token, ["坡脚"])          # A @pt1 标签坡脚
    mk_task(pt1, tok_b, ["裂缝"])          # B @pt1 标签裂缝
    mk_task(pt2, token, ["坡脚", "危岩"])  # A @pt2 双标签
    return {"pid": pid, "pt1": pt1, "pt2": pt2, "uid_a": ids[name_a],
            "uid_b": ids[name_b], "name_a": name_a, "token_a": token,
            "token_b": tok_b}


# ====== 代码断言（工单验收 1）======

def test_export_code_assertions():
    src = _read("v2_export.js")
    # Blob 下载取舍：createObjectURL 在位；window.open 禁入（令牌不进 URL）
    assert "URL.createObjectURL" in src, "导出应走 Blob + createObjectURL"
    code_only = chr(10).join(l for l in src.splitlines() if not l.strip().startswith("//"))
    assert "window.open" not in code_only, "代码行不得用 window.open（跨页导航带不了 Authorization 头）"
    assert 'a.download' in src or "a.download" in src, "应经 a[download] 触发保存"
    assert "URL.revokeObjectURL" in src, "Blob URL 应回收"
    # 文件名：优先 Content-Disposition filename*，回退 records_p{pid}_{stamp}
    assert "filename*=UTF-8''" in src.replace("\\", "") or "filename\\*=UTF-8''" in src or \
        "filename*" in src, "应解析 filename* UTF-8 名"
    assert "records_p" in src, "应有无 Content-Disposition 时的回退文件名"
    # 时间预设基准=服务端日历日（server_today），不取设备本地日历日
    assert "server_today" in src, "时间预设应以 /records 出参 server_today 为基准"
    assert "new Date().toISOString" not in src and "toLocaleDateString" not in src, \
        "不得取设备本地日历日做预设基准"
    # 命中数与导出共用同参拼接（「导出与当前筛选一致」的前端保证）
    assert src.count("buildQuery()") >= 2, "命中数与导出应共用 buildQuery 同参"
    # 超限文案（EXPORT_ROW_LIMIT=5000 超限 400 → 前端收窄提示）；收窄判定按
    # detail 关键词（narrow/上限/收窄）而非一切 400（W4 评审：from>to 的 400 不得误报）
    assert "记录过多，请收窄筛选范围后导出" in src
    assert "d.indexOf('narrow') >= 0" in src and "st === 401" in src
    # 命中数竞态守卫（W4 评审）：请求序号丢弃过期响应；server_today 未就绪时
    # today/month 不发日期参数（空串=不筛、'-01'=400）
    assert "var seq = ++COUNT_SEQ;" in src and "seq !== COUNT_SEQ" in src
    assert "ST.preset === 'today' && ST.today" in src and "ST.preset === 'month' && ST.today" in src
    # 401 对齐全局登出（fetchBlob 绕过 api() 的补偿）+ 404 中文映射 + API 前缀同源
    assert "location.href = '/login'" in src
    assert "无权访问该项目或项目不存在" in src
    assert "window.GEOHAZARD_API_BASE" in src
    # tag 语义：多值 OR 重复参数（URLSearchParams.append）
    assert "q.append('tag'" in src.replace('"', "'"), "标签应按重复参数提交（精确匹配 OR）"


def test_index_wiring_and_sw():
    html = _read("index.html")
    # 20261210：按意图 A 断言（挂载 + index/SW 一致），不锁版本号字面量
    assert_registered_both("v2_export.js", html, _read("geohazard-sw.js"))
    # 版本断言只锁 W4 自身面（v2_export v2）；相邻屏版本（v2_ui/styles/auth_ui）由
    # 各自工单的锁定断言维护，此处不重复锁字面（并行修订下易漂移，评审 W3#1 口径）
    assert 'v2_ui.js?v=' in html and 'styles.css?v=' in html, "W4 bump 应同步（版本由各工单锁面维护）"
    sw = _read("geohazard-sw.js")
    assert_registered_both("v2_export.js", html, sw)  # SW ASSETS 登记 + 与 index 一致
    import re as _re
    assert _re.search(r"const CACHE = 'geohazard-v\d+'", sw), "CACHE 随资源版本联动 bump（版本号不锁字面）"
    v2 = _read("v2_ui.js")
    assert "window.__ghzV2Export" in v2 and "renderExport(main, pid)" in v2, \
        "v2_ui 应委托 ⑧ 屏到 v2_export"
    # ②右上 ⋱ 入口（W2 已接）仍指向 export 路由
    assert "go('p/' + pid + '/export')" in _read("v2_map.js")


# ====== Playwright：⑧屏结构 + 筛选联动 + 端到端下载 ======

def test_export_screen_structure(server_url, browser):
    seed = _seed(server_url)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        page.goto(server_url.rstrip("/") + "/login", wait_until="load")
        page.fill("#loginUser", seed["name_a"])
        page.fill("#loginPass", USER_PASS)
        page.click("#btnLogin")
        page.wait_for_function("location.hash === '#projects'", timeout=20000)
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/export",
                  wait_until="load", timeout=30000)
        # 四筛选控件 + 命中数 + 导出按钮
        page.wait_for_selector("#expPoint", timeout=20000)
        page.wait_for_selector("#expOwner", timeout=15000)
        page.wait_for_selector("#expTags", timeout=15000)
        page.wait_for_selector("#expTime", timeout=15000)
        page.wait_for_selector("#expBtn", timeout=15000)
        assert page.locator("#expBtn").inner_text().strip() == "导出 Excel"
        # 命中数实时显示（3 条记录）
        page.wait_for_function(
            "document.getElementById('expCount') && document.getElementById('expCount').innerText.indexOf('3') >= 0",
            timeout=15000)
        assert "3 条记录" in page.inner_text("#expCount")
        # 候选集来自 /records/options：判别人下拉含 A/B、标签 chips 含 坡脚/裂缝/危岩
        page.wait_for_function(
            "document.getElementById('expOwner') && document.getElementById('expOwner').options.length >= 3",
            timeout=15000)
        opts = page.locator("#expOwner option").all_inner_texts()
        assert any("W4测试A" in o for o in opts) and any("W4测试B" in o for o in opts)
        # 20261127 用户反馈翻转：筛选 chips 也去「#」前缀
        _tags = page.inner_text("#expTags")
        assert "坡脚" in _tags and "裂缝" in _tags
        assert "#坡脚" not in _tags and "#裂缝" not in _tags, "筛选 chips 不得带「#」前缀"
        # 点位下拉含两点位（含备注名）
        page.wait_for_function(
            "document.getElementById('expPoint') && document.getElementById('expPoint').options.length >= 3",
            timeout=15000)
        # 标签筛选联动命中数：勾选「裂缝」→ 1 条
        page.click("#expTags button[data-t='裂缝']")
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('1 条') >= 0", timeout=15000)
        # 取消勾选恢复 3 条
        page.click("#expTags button[data-t='裂缝']")
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('3 条') >= 0", timeout=15000)
        # 时间预设：今日（server_today 基准）→ 3 条（全部今日建）；自定义明日区间 → 0 条
        page.click("input[name='expPreset'][value='today']")
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('3 条') >= 0", timeout=15000)
        page.click("input[name='expPreset'][value='custom']")
        page.wait_for_selector("#expCustom", state="visible", timeout=10000)
        today = page.evaluate(
            "fetch('/api/v2/projects/%s/records?limit=1', {headers:{Authorization:'Bearer '+localStorage.getItem('ghz_token')}})"
            ".then(r=>r.json()).then(j=>j.server_today)" % seed["pid"])
        assert today, "server_today 应存在"
        tomorrow = _shift_day(today, 1)
        page.fill("#expFrom", tomorrow)
        page.dispatch_event("#expFrom", "change")
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('0 条') >= 0", timeout=15000)
    finally:
        page.close()


def _shift_day(ymd: str, delta: int) -> str:
    from datetime import date, timedelta
    y, m, d = (int(x) for x in ymd.split("-"))
    return str(date(y, m, d) + timedelta(days=delta))


def test_export_download_end_to_end(server_url, browser):
    """端到端：⑧屏勾选标签筛选 → 导出 → Playwright 捕获 Blob 下载 → openpyxl 验证
    表头=EXPORT_COLUMNS 13 列、行集与筛选一致、文件名取 Content-Disposition。"""
    from openpyxl import load_workbook
    seed = _seed(server_url)
    # 后端契约同源：13 列字面常量（record_routes.py:71-73）
    spec_ok = "EXPORT_COLUMNS" in (ROOT / "13_backend" / "record_routes.py").read_text(encoding="utf-8")
    assert spec_ok
    sys_rr = ROOT / "13_backend" / "record_routes.py"
    ns: dict = {}
    exec(compile("EXPORT_COLUMNS = " + re.search(
        r"EXPORT_COLUMNS = (\[[^\]]+\])", sys_rr.read_text(encoding="utf-8")).group(1),
        "<const>", "exec"), ns)
    export_columns = ns["EXPORT_COLUMNS"]
    assert len(export_columns) == 13 and "修改次数" not in export_columns

    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        page.goto(server_url.rstrip("/") + "/login", wait_until="load")
        page.fill("#loginUser", seed["name_a"])
        page.fill("#loginPass", USER_PASS)
        page.click("#btnLogin")
        page.wait_for_function("location.hash === '#projects'", timeout=20000)
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/export",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#expBtn", timeout=20000)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('3 条') >= 0", timeout=15000)

        # 全量导出：捕获 Blob 下载
        with page.expect_download(timeout=30000) as dl:
            page.click("#expBtn")
        download = dl.value
        fname = download.suggested_filename
        assert fname.endswith(".xlsx"), f"下载文件名应以 .xlsx 结尾：{fname}"
        assert "W4导出验证" in fname, f"文件名应取 Content-Disposition UTF-8 名（含项目名）：{fname}"
        wb = load_workbook(io.BytesIO(download.path() and Path(download.path()).read_bytes()))
        ws = wb.active
        headers = [c.value for c in ws[1]]
        assert headers == export_columns + ["备注"], f"表头应 13 列 + 末列「备注」：{headers}"
        assert not any("修改次数" in str(h) for h in headers), "D16：不得有修改次数列"
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        assert len(rows) == 3, f"全量导出应 3 行：{len(rows)}"

        # 筛选导出一致：勾选「坡脚」（2 条）后导出，行集随筛选
        page.click("#expTags button[data-t='坡脚']")
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('2 条') >= 0", timeout=15000)
        with page.expect_download(timeout=30000) as dl2:
            page.click("#expBtn")
        wb2 = load_workbook(io.BytesIO(Path(dl2.value.path()).read_bytes()))
        rows2 = list(wb2.active.iter_rows(min_row=2, values_only=True))
        assert len(rows2) == 2, f"筛选导出应 2 行：{len(rows2)}"
        assert all("坡脚" in (r[6] or "") for r in rows2), "行集标签列应全部含「坡脚」"
    finally:
        page.close()


# ====== e2e（HTTP 同参验证：total 与导出一致、空结果仅表头、超限文案静态面）======

def test_records_filter_and_export_consistency(server_url):
    seed = _seed(server_url)
    token = seed["token_a"]
    base = f"/api/v2/projects/{seed['pid']}/records"

    # 单筛：点位 / 判别人 / 标签
    assert _http(server_url, "GET", f"{base}?point_id={seed['pt1']}", token=token)["total"] == 2
    assert _http(server_url, "GET", f"{base}?owner_uid={seed['uid_b']}", token=token)["total"] == 1
    assert _http(server_url, "GET", f"{base}?tag=坡脚", token=token)["total"] == 2
    assert _http(server_url, "GET", f"{base}?tag=裂缝", token=token)["total"] == 1
    # 组合：tag+owner（B 的裂缝 1 条）；tag 多值 OR（坡脚 OR 裂缝 = 3）
    q = f"{base}?tag=裂缝&owner_uid={seed['uid_b']}"
    assert _http(server_url, "GET", q, token=token)["total"] == 1
    q = f"{base}?tag=坡脚&tag=裂缝"
    assert _http(server_url, "GET", q, token=token)["total"] == 3, "tag 多值应为 OR"
    # 无匹配标签 → 0（空结果导出仅表头）
    assert _http(server_url, "GET", f"{base}?tag=不存在", token=token)["total"] == 0
    r0 = urllib.request.urlopen(urllib.request.Request(
        server_url.rstrip("/") + f"{base}/export.xlsx?" + urllib.parse.urlencode({"tag": "不存在"}),
        headers={"Authorization": "Bearer " + token}), timeout=20)
    assert r0.status == 200  # 空结果仍可导出（仅表头）

    # 服务端导出同参字节流：表头逐字与筛选行集一致（openpyxl）
    from openpyxl import load_workbook
    rr = urllib.request.urlopen(urllib.request.Request(
        server_url.rstrip("/") + f"{base}/export.xlsx?" + urllib.parse.urlencode({"tag": "坡脚"}),
        headers={"Authorization": "Bearer " + token}), timeout=30)
    wb = load_workbook(io.BytesIO(rr.read()))
    rows = list(wb.active.iter_rows(min_row=2, values_only=True))
    assert len(rows) == 2
    assert all("坡脚" in (r[6] or "") for r in rows)

    # 非成员导出 → 404（guard 与 /records 同款）
    outsider = _mk_user(server_url, "x")
    _approve(server_url, [outsider])
    tok_x = _login_token(server_url, outsider, USER_PASS)
    try:
        urllib.request.urlopen(urllib.request.Request(
            server_url.rstrip("/") + f"{base}/export.xlsx",
            headers={"Authorization": "Bearer " + tok_x}), timeout=20)
        pytest.fail("非成员导出应 404")
    except urllib.error.HTTPError as e:
        assert e.code == 404
