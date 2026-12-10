# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_web_v2_map_points.py - W2 项目内地图与点位（②③④ + D18/D9）

覆盖工单 W2 验收（定稿§四②③④、D6/D11/D14/D15/D18、D9、UI 验收 L252/L253/L257）：
- 资产：Leaflet 1.9.4 本地化（assets/leaflet/ 文件在位、字节数>0），index.html 版本化
  引用；全部前端文件零外部地图库 CDN（高德 webrd 是瓦片数据源，不在黑名单）
- levels.js 唯一映射源：E0~E4+未判别灰+废弃灰 的 class/文案映射仅此一处；色值唯一定义
  处=styles.css .lv-* class（与既有 .badge[data-level]:78-83 同 token）；废弃优先于
  last_urgency（resolve 单测，定稿 L114 优于 L257）
- wgs84.js 纯函数单测：境内点转换非恒等且偏移<0.01°；境外点恒等；geolocation 回调
  链路必经 wgs84.js（结构断言 locate 函数体）
- D18 上色（结构 + 渲染两层）：经真实后端接口造数（HTTP 注册→admin 审批→建项目→
  建点→合成 hash 建 analysis-task 挂点→PATCH record.urgency（apply_record_edit 同步
  project_tasks 摘要列（apply_record_edit→_write_summary_cols 在 project_auth.py:2257，
  由 app_v2.py:679 调用；last_urgency 读侧 project_auth.py:1636-1638；评审 W2#17 引用勘误，
  无需 run 桥）→废弃），浏览器断言②屏标记
  class：E3 点=lv-e3、未判别点=lv-none、废弃点=lv-abandoned（优先于其 last_urgency）
- 屏结构：②唯一主按钮「开始判别」+空态文案；③「定位到当前位置」为默认主色高亮
  （L253）+确认建点 disabled 初态（L97）；④条目五类字段（D15）+空态引导（L115）+
  ✎ 仅 can_manage 渲染；新文件无「修改次数|修改历史」（L252/D13）

鉴权路径取舍（工单二选一）：采用首选方案——frontend/conftest.py:34-41 的
GEA_USERS_DB 隔离库（uvicorn 子进程独立 users 库）+ 初始管理员（子库首启动 init_db
种子 admin/Geohazard@2026，auth_module.py:136）走真实 HTTP 审批；不直写库（pytest
进程与 uvicorn 子进程是两个连接），不用 V2_AUTH=off。
浏览器边界（如实声明）：headless 无法验收定位授权弹窗、瓦片网络加载、手势拖动等
真机行为——本文件验收口径=结构测试+纯函数单测+经真实接口造数的 D18 渲染断言
（divIcon 标记渲染不依赖瓦片加载成功）；人工浏览器冒烟仅作参考不判收。
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import pytest

pytest.importorskip("playwright")

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
ADMIN_USER, ADMIN_PASS = "admin", "Geohazard@2026"   # auth_module.py:136 默认管理员
USER_PASS = "W2-map-pass#2026"
# E0~E4 色值（styles.css 既有 .badge[data-level] token；新定义唯一处=.lv-* class）
LEVEL_COLORS = ["#d64545", "#e2703a", "#e08a00", "#2b6cb0", "#8a9a95"]


def _sw_allowed_header(server_url: str) -> str:
    """GET /static/geohazard-sw.js 的 Service-Worker-Allowed 响应头（评审 W2#11
    运行时半边：scope 静态断言在 test_w2_map_static_structure.py，此处验真实下发）。"""
    with urllib.request.urlopen(server_url.rstrip("/") + "/static/geohazard-sw.js", timeout=20) as r:
        return r.headers.get("Service-Worker-Allowed", "")


def test_sw_scope_allowed_header(server_url):
    assert _sw_allowed_header(server_url) == "/",         "SW 文件响应应携带 Service-Worker-Allowed: /（否则 scope='/' 注册被拒）"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """按函数头截取函数体（到首个『行首两空格 + }』为止）。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== HTTP helpers（全程真实端点，与 test_web_v2_shell.py 同口径）======

def _http(server_url: str, method: str, path: str, token: str = "", payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _mk_user(server_url: str, tag: str) -> str:
    """注册待审用户（POST /auth/register），返回用户名；审批由 _approve 完成。"""
    name = f"w2{tag}_" + uuid.uuid4().hex[:8]
    resp = _http(server_url, "POST", "/auth/register", payload={
        "username": name, "password": USER_PASS, "confirm_password": USER_PASS,
        "real_name": "W2测试" + tag.upper(), "department": "地灾所"})
    assert resp.get("ok"), f"注册失败：{resp}"
    return name


def _login_token(server_url: str, username: str, password: str) -> str:
    resp = _http(server_url, "POST", "/auth/login",
                 payload={"username": username, "password": password})
    assert resp.get("ok"), f"登录失败：{resp}"
    return resp["data"]["token"]


def _approve(server_url: str, usernames: list[str]) -> dict:
    """默认管理员登录 → 真实审批端点放行；返回 {username: user_id}。"""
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


# ====== 资产本地化与零 CDN（验收 1）======

def test_leaflet_assets_local_and_referenced():
    html = _read("index.html")
    assert re.search(r'href="/static/assets/leaflet/leaflet\.css\?v=\d+"', html), \
        "index.html 应版本化引用本地 leaflet.css"
    assert re.search(r'src="/static/assets/leaflet/leaflet\.js\?v=\d+"', html), \
        "index.html 应版本化引用本地 leaflet.js"
    js = STATIC / "assets" / "leaflet" / "leaflet.js"
    css = STATIC / "assets" / "leaflet" / "leaflet.css"
    assert js.is_file() and js.stat().st_size > 100_000, "leaflet.js 应在位且非空壳"
    assert css.is_file() and css.stat().st_size > 10_000, "leaflet.css 应在位且非空壳"
    for f in ("marker-icon.png", "marker-icon-2x.png", "marker-shadow.png",
              "layers.png", "layers-2x.png"):
        p = STATIC / "assets" / "leaflet" / "images" / f
        assert p.is_file() and p.stat().st_size > 0, f"leaflet 图标缺失：{f}"


def test_no_external_map_library_cdn():
    bad = ["unpkg.com", "cdnjs.cloudflare.com", "cdn.jsdelivr.net", "api.map.baidu.com",
           "maps.googleapis.com", "libs.baidu.com", "lib.sinaapp.com"]
    # webapi.amap.com 于定位增强（2026-10）移出黑名单：它是高德官方定位插件
    # （AMap.Geolocation）的数据源脚本，与瓦片域名同类——只允许出现在
    # v2_map.js（定位层）按需加载，Leaflet 仍是唯一地图渲染库
    for f in sorted(STATIC.glob("*.js")) + sorted(STATIC.glob("*.html")):
        text = f.read_text(encoding="utf-8", errors="ignore")
        for b in bad:
            assert b not in text, f"{f.name} 引用了外部库 CDN：{b}"
        if f.name != "v2_map.js":
            assert "webapi.amap.com" not in text, \
                f"{f.name} 引用了高德定位插件脚本（仅允许 v2_map.js 按需加载）"
    # 瓦片域名（webrd*.is.autonavi.com）是地图瓦片数据源而非 JS/CSS 库 CDN，允许：
    # 但必须只出现在 v2_map.js（瓦片层），不得作为库 script 引入
    for f in sorted(STATIC.glob("*.html")):
        assert "autonavi.com" not in f.read_text(encoding="utf-8"), \
            "HTML 不得直接引用瓦片/地图服务脚本"


# ====== levels.js 唯一映射源（验收 2）======

def test_levels_is_single_mapping_source():
    lv = _read("levels.js")
    # 七个映射键（E0~E4 + 未判别 + 废弃）与 class 名在位
    for k, cls in (("E4", "lv-e4"), ("E3", "lv-e3"), ("E2", "lv-e2"), ("E1", "lv-e1"),
                   ("E0", "lv-e0"), ("''", "lv-none"), ("'abandoned'", "lv-abandoned")):
        assert cls in lv, f"levels.js 缺 {k}→{cls} 映射"
    # 色值硬编码禁止：levels.js/wgs84.js/v2_map.js 的**代码行**不得出现 E0~E4 十六进制
    # 色值（唯一色值定义处 = styles.css 的 .lv-* class；levels.js 头注释登记 token
    # 来源属文档说明，剔除注释行后判定）
    for name in ("levels.js", "wgs84.js", "v2_map.js"):
        text = _read(name)
        code_only = "\n".join(l for l in text.splitlines() if not l.strip().startswith("//"))
        for c in LEVEL_COLORS:
            assert c not in code_only, f"{name} 代码行出现等级色值 {c}（应只由 styles.css .lv-* 定义）"
    css = _read("styles.css")
    for cls in (".lv-e4", ".lv-e3", ".lv-e2", ".lv-e1", ".lv-e0", ".lv-none", ".lv-abandoned"):
        assert cls + "{" in css, f"styles.css 缺 {cls} 色值定义"
    # ②④渲染均经 levels.js 取映射（结构断言：v2_map.js 不得自建等级→色映射）
    v2m = _read("v2_map.js")
    assert "markerCls(" in v2m and "badgeHtml(" in v2m, "②标记与④徽章应经 levels.js 取映射"
    assert not re.search(r"urgency[^'\"]*['\"]lv-", v2m), "v2_map.js 不得内联等级→class 映射"


def test_levels_abandoned_priority(browser, server_url):
    page = browser.new_page()
    try:
        page.goto(server_url, wait_until="load", timeout=30000)
        page.wait_for_function("!!window.__ghzLevels", timeout=15000)
        # D18 + 定稿 L114：废弃优先于等级（E1 点废弃后仍是灰 lv-abandoned）
        assert page.evaluate("window.__ghzLevels.resolve('E1','abandoned').cls") == "lv-abandoned"
        assert page.evaluate("window.__ghzLevels.resolve('E1','active').cls") == "lv-e1"
        assert page.evaluate("window.__ghzLevels.resolve('', 'active').cls") == "lv-none"
        assert page.evaluate("window.__ghzLevels.resolve('E3', undefined).cls") == "lv-e3"
        # ④徽章 HTML 经映射生成（badgeHtml 不吃点位状态：等级是记录自身属性，D15）
        badge = page.evaluate("window.__ghzLevels.badgeHtml('E2')")
        assert "lv-e2" in badge and 'data-level="E2"' in badge
    finally:
        page.close()


# ====== wgs84.js 纯函数（验收 3）======

def test_wgs84_pure_functions(browser, server_url):
    page = browser.new_page()
    try:
        page.goto(server_url, wait_until="load", timeout=30000)
        page.wait_for_function("!!window.__ghzWgs84", timeout=15000)
        # 境内点（北京 116.4E, 39.9N）：转换非恒等且偏移 <0.01°（≈1km 量级的数 100 倍裕度）
        r = page.evaluate(
            "() => { var c = window.__ghzWgs84.wgs84ToGcj02(116.4, 39.9);"
            " return { dLng: Math.abs(c.lng - 116.4), dLat: Math.abs(c.lat - 39.9) }; }")
        assert 0 < r["dLng"] < 0.01 and 0 < r["dLat"] < 0.01, f"境内转换偏移异常：{r}"
        # 境外点（美国本土 -105E, 35N）：恒等返回
        o = page.evaluate("() => window.__ghzWgs84.wgs84ToGcj02(-105.0, 35.0)")
        assert o["lng"] == -105.0 and o["lat"] == 35.0, f"境外点应恒等：{o}"
        # 结构断言：geolocation 回调链路必经 wgs84.js（locate 函数体内既有
        # getCurrentPosition 又有 wgs84ToGcj02，且每个 getCurrentPosition 唯一）
        v2m = _read("v2_map.js")
        loc = _fn_body(v2m, "function locate(ui) {")
        assert "getCurrentPosition" in loc, "定位应走 navigator.geolocation"
        assert "wgs84ToGcj02" in loc, "geolocation 回调必须经 wgs84.js 转 GCJ02（否则偏移 300-500m）"
        assert v2m.count("getCurrentPosition") == 2, "定位入口应唯一：locate() 转换链 + amapLocate 高德GCJ02直出（不走转换链）"
    finally:
        page.close()


# ====== 屏结构（验收 5）======

def test_screen_structure():
    v2m = _read("v2_map.js")
    # ②：地图容器 + 唯一主按钮「开始判别」+ 无点位空态（定稿 L82）
    m2 = _fn_body(v2m, "function renderMapScreen(main, pid, focus, from) {")
    assert 'id="mapBox"' in m2, "②屏应有地图容器"
    assert 'id="mapStart"' in m2 and "开始判别" in m2, "②屏应有「开始判别」主按钮"
    assert m2.count("btn btn--primary") == 1, "②屏唯一主按钮（全局规则1）"
    assert "还没有点位，点开始判别建第一个点" in m2, "②无点位空态文案（定稿 L82）"
    assert "ptsCacheKey" in v2m and "localStorage.setItem" in v2m, "点位列表应落 localStorage 缓存（D9 弱网不丢）"
    # ③：默认高亮「定位到当前位置」（L253）+ 确认建点 disabled 初态（L97）+ 备注 ≤50
    m3 = _fn_body(v2m, "function renderPointScreen(main, pid) {")
    assert "◎ 定位到当前位置" in m3, "③屏应有一键定位按钮"
    assert re.search(r'id="btnLocate"[^>]*class="[^"]*btn btn--primary', m3) or \
        re.search(r'class="btn btn--primary"[^>]*id="btnLocate"', m3), \
        "「定位到当前位置」应为默认高亮主色按钮（定稿 UI 验收 L253）"
    assert re.search(r'id="btnCreate" disabled', m3), "确认建点初始应 disabled（L97 坐标缺失不可确认）"
    assert 'maxlength="50"' in m3, "备注名 ≤50 字（定稿 L98）"
    assert "-预计" in m3, "编号预览应显示「{short_name}-预计」（真实编号以 POST 出参为准）"
    # ④：条目五类字段（D15）+ 空态引导（L115）+ ✎ 仅 can_manage + 废弃隐藏继续判别
    m4 = _fn_body(v2m, "function drawRecords(pid, ptid, data) {")
    assert "badgeHtml(" in m4, "④条目等级徽章应经 levels.js 带色（D14/D15）"
    assert "owner_name" in m4 and "created_at" in m4, "④条目应含 时间/判别人"
    assert "hazard" in m4 and "rec-tag" in m4, "④条目应含 灾种/标签"
    assert "该点还没判过" in m4, "④空态应引导第一次判别（定稿 L115）"
    assert "point.can_manage" in m4, "✎ 应仅建点人可见（D11）"
    assert "if (!abandoned)" in m4 and "recContinue" in m4, "废弃点应隐藏「继续判别」入口"
    # 新文件无修改痕迹字样（定稿 UI 验收 L252/D13）
    for name in ("v2_map.js", "levels.js", "wgs84.js"):
        text = _read(name)
        assert "修改次数" not in text and "修改历史" not in text, f"{name} 出现修改痕迹字样"


# ====== D18 造数 + ②④渲染断言（验收 4）======

def test_d18_marker_coloring_and_records_screen(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        # ---- 全 HTTP 造数（真实端点）----
        name_a = _mk_user(server_url, "a")
        _approve(server_url, [name_a])
        token = _login_token(server_url, name_a, USER_PASS)

        proj = _http(server_url, "POST", "/api/v2/projects", token=token,
                     payload={"name": "W2着色验证" + uuid.uuid4().hex[:5]})
        pid = proj["project"]["id"]

        def mk_point(note: str) -> int:
            r = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=token,
                      payload={"lat": 28.45 + uuid.uuid4().hex.count("f") * 1e-6,
                               "lng": 103.55, "note_name": note})
            assert r.get("point", {}).get("id"), f"建点失败：{r}"
            return r["point"]["id"]

        def patch_urgency(ptid: int, urgency: str, hazard: str, tags: list) -> None:
            t = _http(server_url, "POST", "/api/v2/analysis-tasks", token=token,
                      payload={"image_hashes": ["w2e2synth-" + uuid.uuid4().hex[:12]],
                               "project_id": pid, "point_id": ptid})
            tid = t.get("task_id")
            assert tid, f"建任务失败：{t}"
            r = _http(server_url, "PATCH", f"/api/v2/analysis-tasks/{tid}/record", token=token,
                      payload={"urgency": urgency, "hazard": hazard, "tags": tags})
            assert r.get("ok", True), f"PATCH record 失败：{r}"

        pt_e3 = mk_point("危岩坡脚")           # E3 → 红橙
        pt_none = mk_point("未判别点")          # 无记录 → 灰 lv-none
        pt_ab = mk_point("废弃点")              # E1 后废弃 → 灰且优先于等级（L114）
        patch_urgency(pt_e3, "E3", "危岩", ["坡脚"])
        patch_urgency(pt_ab, "E1", "滑坡", ["坡脚"])
        ab = _http(server_url, "POST", f"/api/v2/projects/{pid}/points/{pt_ab}/abandon", token=token)
        assert ab.get("point", {}).get("status") == "abandoned", f"废弃失败：{ab}"

        # 列表口径确认（last_urgency 已随 apply_record_edit 落 project_tasks 摘要列）
        pts = _http(server_url, "GET", f"/api/v2/projects/{pid}/points", token=token)
        by_id = {p["id"]: p for p in pts["points"]}
        assert by_id[pt_e3]["last_urgency"] == "E3"
        assert by_id[pt_none]["last_urgency"] == ""
        assert by_id[pt_ab]["status"] == "abandoned" and by_id[pt_ab]["last_urgency"] == "E1"

        # ---- 浏览器渲染断言（A UI 登录 → hash 直达②屏）----
        _login_ui(page, server_url, name_a, USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/map", wait_until="load", timeout=30000)
        page.wait_for_selector(".pt-marker.lv-e3", timeout=20000)
        assert page.locator(".pt-marker.lv-e3").count() == 1, "E3 点标记应唯一且 lv-e3"
        assert page.locator(".pt-marker.lv-none").count() == 1, "未判别点应为灰 lv-none"
        assert page.locator(".pt-marker.lv-abandoned").count() == 1, "废弃点应为灰 lv-abandoned（优先于 last_urgency）"
        # ②唯一主按钮 + 标题
        assert page.locator("#mapStart").inner_text().strip() == "开始判别"
        assert page.locator("#mapStart").count() == 1

        # ④屏：条目五类字段 + ✎（建点人 can_manage）+ 继续判别入口
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/records/{pt_e3}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".rec-item", timeout=20000)
        item = page.locator(".rec-item").first
        assert item.locator(".lv-badge.lv-e3").count() == 1, "条目等级徽章应带色 lv-e3"
        text = item.inner_text()
        assert "W2测试A" in text, "条目应含判别人"
        assert "危岩" in text, "条目应含灾种"
        # 20261127 用户反馈翻转：展示标签去「#」前缀（筛选 chips 仍带 #）
        assert "坡脚" in text, "条目应含标签"
        assert "#坡脚" not in text, "条目展示标签不得带「#」前缀"
        assert re.search(r"\d{2}-\d{2} \d{2}:\d{2}", text), "条目应含时间（MM-DD HH:MM）"
        assert "修改次数" not in text and "修改历史" not in text, "界面不显示修改痕迹（D13/L252）"
        assert page.locator("#recEdit").count() == 1, "建点人应见 ✎（can_manage）"
        assert page.locator("#recContinue").count() == 1, "未废弃点应有「在此点位继续判别」"

        # 废弃点④：✎ 仍在（can_manage 不变）但「继续判别」隐藏
        # （等 #recEdit 而非 .card：recManage 管理卡默认 display:none 不满足可见等待）
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/records/{pt_ab}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#recEdit", timeout=20000)
        assert page.locator("#recContinue").count() == 0, "废弃点应隐藏「继续判别」（D11）"
        assert page.locator("#recEdit").count() == 1, "建点人对废弃点仍可重命名（D11 不含恢复）"

        # 空态点④：引导第一次判别（定稿 L115）
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/records/{pt_none}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".rec-empty", timeout=20000)
        assert "该点还没判过" in page.locator(".rec-empty").inner_text()

        # ③屏：定位按钮为主色高亮（L253）+ 确认建点 disabled 初态（L97）
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/point",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#btnLocate", timeout=20000)
        assert "btn--primary" in (page.locator("#btnLocate").get_attribute("class") or ""), \
            "「定位到当前位置」应为默认高亮主色按钮"
        assert page.locator("#btnCreate").is_disabled(), "确认建点初始应 disabled（坐标缺失不可确认）"
    finally:
        page.close()


# ====== G1/G2/G4/G5：本轮四条改动的运行时行为（同文件既有造数 helpers）======

@pytest.fixture(scope="module")
def g_seeded(server_url):
    """一个用户 + 一个项目 + 一个含 3 条记录的点位（真实端点造数）。"""
    name = _mk_user(server_url, "g")
    _approve(server_url, [name])
    token = _login_token(server_url, name, USER_PASS)
    proj = _http(server_url, "POST", "/api/v2/projects", token=token,
                 payload={"name": "G批量验证" + uuid.uuid4().hex[:5]})
    pid = proj["project"]["id"]
    pt = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=token,
               payload={"lat": 28.45, "lng": 103.55, "note_name": "批量记录点"})
    ptid = pt["point"]["id"]
    task_ids = []
    for hazard, urgency in (("危岩", "E3"), ("滑坡", "E2"), ("崩塌", "E1")):
        t = _http(server_url, "POST", "/api/v2/analysis-tasks", token=token,
                  payload={"image_hashes": ["gsyn-" + uuid.uuid4().hex[:12]],
                           "project_id": pid, "point_id": ptid})
        tid = t.get("task_id")
        assert tid, f"建任务失败：{t}"
        r = _http(server_url, "PATCH", f"/api/v2/analysis-tasks/{tid}/record", token=token,
                  payload={"urgency": urgency, "hazard": hazard, "tags": ["批量"]})
        assert r.get("ok", True), f"PATCH record 失败：{r}"
        task_ids.append(tid)
    return {"name": name, "pid": pid, "ptid": ptid, "task_ids": task_ids,
            "server_url": server_url}


# ====== G1：顶栏图标+文字 + 触控高度 ======

def test_g1_topbar_ops_text_and_touch_height(browser, g_seeded):
    page = browser.new_page(viewport={"width": 390, "height": 844})   # 手机竖屏
    try:
        _login_ui(page, g_seeded["server_url"], g_seeded["name"], USER_PASS, "#projects")
        page.goto(g_seeded["server_url"].rstrip("/") + f"/user/home#p/{g_seeded['pid']}/map",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#mapMembers", timeout=20000)
        # 可见文字（不是只靠 title）
        assert "成员" in page.locator("#mapMembers").inner_text()
        assert "筛选导出" in page.locator("#mapExport").inner_text()
        # 触控高度 ≥40px（实测 computed 高度，不是读样式表）
        for bid in ("mapMembers", "mapExport"):
            h = page.locator("#" + bid).evaluate("el => el.getBoundingClientRect().height")
            assert h >= 40, f"#{bid} 触控高度应 ≥40px，实测 {h:.1f}px"
            w = page.locator("#" + bid).evaluate("el => el.getBoundingClientRect().width")
            assert w >= 44, f"#{bid} 触控宽度应 ≥44px，实测 {w:.1f}px"
        # 窄屏（390px）不溢出：ops 区右边缘不超出视口，标题允许省略
        right = page.locator(".map-topbar__ops").evaluate(
            "el => el.getBoundingClientRect().right")
        assert right <= 390 + 0.5, f"顶栏 ops 溢出窄屏视口：right={right:.1f}"
        # 入口跳转仍正确
        page.click("#mapExport")
        page.wait_for_function(f"location.hash === '#p/{g_seeded['pid']}/export'", timeout=15000)
    finally:
        page.close()


# ====== G5：标记 44×44 实测（20261118 断言翻转登记·分支B：28→44——用户反馈
# 「点击定位后，地图上的图标稍微大点嘛，不然看不清」+ DOM 审计 A-tap medium 28<32；
# 点击区 44×44、视觉圆点 32px 内容+4px 白描边=40px）=======

def test_g5_marker_size_rendered(browser, g_seeded):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, g_seeded["server_url"], g_seeded["name"], USER_PASS, "#projects")
        page.goto(g_seeded["server_url"].rstrip("/") + f"/user/home#p/{g_seeded['pid']}/map",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".pt-marker", timeout=20000)
        box = page.locator(".pt-marker").first.evaluate(
            "el => { const r = el.getBoundingClientRect();"
            " return { w: r.width, h: r.height }; }")
        # Leaflet 把 iconSize 落成内联 width/height，实测应等于 44
        assert round(box["w"]) == 44 and round(box["h"]) == 44, \
            f".pt-marker 实测尺寸应 44×44，实际 {box}"
        # 锚点居中：标记容器中心 ≈ iconAnchor（divIcon 定位后容器左上角 = 点位 - anchor）
        assert page.locator(".pt-marker[data-point-id]").count() >= 1
        # 圆点也已放大（32px 内容 + 4px 白描边 = 视觉 40px）且仍在容器内
        dot = page.locator(".pt-marker .pt-dot").first.evaluate(
            "el => { const r = el.getBoundingClientRect();"
            " return { w: r.width, h: r.height }; }")
        assert round(dot["w"]) == 40 and round(dot["h"]) == 40, \
            f".pt-dot 实测应 40×40（32+2×4 描边），实际 {dot}"
    finally:
        page.close()


# ====== G2：④批量选择 + 导出契约 ======

def test_g2_bulk_select_and_export_contract(browser, g_seeded):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    captured = {}

    def _intercept(route):
        req = route.request
        captured["url"] = req.url
        captured["method"] = req.method
        captured["headers"] = dict(req.headers)
        try:
            captured["query"] = urllib.parse.parse_qs(
                urllib.parse.urlparse(req.url).query, keep_blank_values=True)
        except Exception:
            captured["query"] = {}
        captured["body"] = req.post_data
        # 返回 400（模拟后端参数拒绝）→ 只验前端错误映射，不写文件
        route.fulfill(status=400, content_type="application/json",
                      body=json.dumps({"detail": "task_ids invalid"}))

    try:
        _login_ui(page, g_seeded["server_url"], g_seeded["name"], USER_PASS, "#projects")
        page.goto(g_seeded["server_url"].rstrip("/") + f"/user/home#p/{g_seeded['pid']}/records/{g_seeded['ptid']}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".rec-item", timeout=20000)

        assert page.locator(".rec-ck").count() == 3, "3 条记录应有 3 个复选框"
        assert page.locator("#recSelAll").count() == 1, "标题行应有全选"
        exp = page.locator("#recExport")
        assert exp.inner_text().strip() == "导出所选(0)"
        assert exp.is_disabled(), "0 选中时导出应置灰"

        # ① 勾选单个：不触发跳转（仍在 ④ 屏）、计数变 1、按钮可用
        page.locator(".rec-ck").first.check()
        assert page.url.endswith(f"#p/{g_seeded['pid']}/records/{g_seeded['ptid']}"), \
            "勾选复选框不得跳转到⑥结果页"
        assert exp.inner_text().strip() == "导出所选(1)"
        assert not exp.is_disabled()
        assert exp.evaluate("el => el.className").find("btn--soft") >= 0, \
            "导出应为软按钮（每屏唯一主按钮规则）"

        # ② 再勾一个：部分选中 → 全选 indeterminate
        page.locator(".rec-ck").nth(1).check()
        assert page.locator("#recSelAll").evaluate("el => el.indeterminate") is True
        assert page.locator("#recSelAll").evaluate("el => el.checked") is False

        # ③ 全选：三条全勾、计数 3、全选 checked、indeterminate 归零
        page.locator("#recSelAll").check()
        assert exp.inner_text().strip() == "导出所选(3)"
        assert page.locator(".rec-ck:checked").count() == 3
        assert page.locator("#recSelAll").evaluate("el => el.indeterminate") is False

        # ④ 全部取消：0 选中 → 置灰
        page.locator("#recSelAll").uncheck()
        assert exp.inner_text().strip() == "导出所选(0)"
        assert exp.is_disabled()

        # ⑤ 点击条目本体仍直达⑥（原有链路不回归）
        page.locator(".rec-ck").first.check()   # 先勾一个，稍后验导出
        page.route("**/records/export.xlsx*", _intercept)
        page.locator("#recExport").click()
        page.wait_for_function(
            "document.getElementById('recExportMsg') && "
            "document.getElementById('recExportMsg').textContent.length > 0", timeout=15000)

        # ---- 契约逐字校验：GET + ?task_ids=<逗号拼接> + Bearer ----
        assert captured.get("method") == "GET", captured.get("method")
        assert re.search(r"/api/v2/projects/%s/records/export\.xlsx(\?|$)" % g_seeded["pid"],
                         captured.get("url") or ""), captured.get("url")
        query = captured.get("query") or {}
        assert list(query.keys()) == ["task_ids"], f"查询串应只含 task_ids：{query}"
        assert len(query["task_ids"]) == 1, f"task_ids 应出现一次（逗号拼接）：{query}"
        sent = [x for x in query["task_ids"][0].split(",") if x]
        assert len(sent) == 1, f"应发送 1 个 task_id：{sent}"
        # 契约（G1）：task_ids 为**逗号分隔的文本主键**（ts_xxx），前端不得做类型
        # 转换/臆造 id（auth_module.py:929 `task_id TEXT PRIMARY KEY`；实库值 typeof=text）
        assert all(isinstance(x, str) for x in sent), \
            f"task_ids 应为文本主键，实际：{sent}"
        assert all(0 < len(x) <= 64 for x in sent), f"每项应为非空且 ≤64 字符：{sent}"
        assert sent[0] in {str(t) for t in g_seeded["task_ids"]}, \
            f"发送的 id 应逐字等于本点记录的 task_id：{sent} vs {g_seeded['task_ids']}"
        assert sent[0].startswith("ts_"), f"应为真实主键形态（ts_ 前缀），实际 {sent[0]!r}"
        # 请求不得带 JSON 体（GET 选择集只走查询串）
        assert not captured.get("body"), f"GET 导出不应带请求体：{captured.get('body')!r}"
        assert (captured.get("headers", {}).get("authorization") or "").startswith("Bearer "), \
            "导出请求必须带 Bearer 鉴权头"

        # ---- 400 错误映射（与 xlsx 导出同款中文口径，不透传英文 detail）----
        msg = page.locator("#recExportMsg").inner_text()
        assert "导出参数不合法" in msg, f"400 应映射为中文提示，实际：{msg!r}"
        assert "task_ids invalid" not in msg, "不得把后端英文 detail 直出给用户"
        # 失败后按钮恢复可用（勾选仍在）
        assert exp.inner_text().strip() == "导出所选(1)"
        assert not exp.is_disabled()
    finally:
        page.close()


# ====== G4：⑧结果行直达⑥ + 地图查看为次要 ======

def test_g4_export_row_view_result_and_map_secondary(browser, g_seeded):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, g_seeded["server_url"], g_seeded["name"], USER_PASS, "#projects")
        page.goto(g_seeded["server_url"].rstrip("/") + f"/user/home#p/{g_seeded['pid']}/export",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".exp-row", timeout=20000)
        row = page.locator(".exp-row").first
        assert row.locator(".exp-row__view").count() == 1, "每行应有「查看结果」"
        assert row.locator(".exp-row__go").count() == 1, "每行应保留「在地图上查看」"
        assert row.locator(".exp-row__view").inner_text().strip() == "查看结果"
        assert row.locator(".exp-row__go").inner_text().strip() == "在地图上查看"
        # 主次样式：查看结果带 ok，地图查看无 ok
        assert "ok" in (row.locator(".exp-row__view").get_attribute("class") or "").split()
        assert "ok" not in (row.locator(".exp-row__go").get_attribute("class") or "").split()

        tid = row.get_attribute("data-task-id")
        assert tid and str(tid) in {str(t) for t in g_seeded["task_ids"]}, \
            f"结果行应带 /records 下发的 task_id：{tid}"

        # 点「查看结果」→ ⑥结果页（不再回地图点点位）
        page.locator(".exp-row").first.locator(".exp-row__view").click()
        # 20261127：直达结果页带 from=export（结果页「←」据此回查询中心）
        page.wait_for_function(
            f"location.hash.indexOf('#p/{g_seeded['pid']}/result/{tid}') === 0", timeout=15000)
        assert "#result" not in page.url and f"#p/{g_seeded['pid']}/result/{tid}" in page.url

        # 回⑧点「在地图上查看」→ 仍走 focus 跳转（次要动作保留）
        page.goto(g_seeded["server_url"].rstrip("/") + f"/user/home#p/{g_seeded['pid']}/export",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".exp-row", timeout=20000)
        point_id = page.locator(".exp-row").first.get_attribute("data-point-id")
        page.locator(".exp-row").first.locator(".exp-row__go").click()
        # 20261210：跳转现在带 &from=export，按前缀匹配
        page.wait_for_function(
            f"location.hash.indexOf('#p/{g_seeded['pid']}/map?focus={point_id}') === 0",
            timeout=15000)
        # 点行本体（非按钮区）也直达⑥
        page.goto(g_seeded["server_url"].rstrip("/") + f"/user/home#p/{g_seeded['pid']}/export",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".exp-row", timeout=20000)
        tid2 = page.locator(".exp-row").first.get_attribute("data-task-id")
        page.locator(".exp-row").first.locator(".exp-row__meta").click()
        # 20261127：行本体点击同样带 from=export
        page.wait_for_function(
            f"location.hash.indexOf('#p/{g_seeded['pid']}/result/{tid2}') === 0", timeout=15000)
    finally:
        page.close()


# ====== 首访视野适配（20261118 检察复核返工缺陷回归）======
# 缺陷：全新浏览器上下文（新设备/清存储/无痕——无 localStorage 点位缓存）首访
# #p/{pid}/map 时，初始化中心是成都默认（v2_map.js renderMapScreen 仅缓存命中才
# 以首点为中心），项目点位远离成都则标记全部落在 .map-box 容器矩形外、被
# tameMarkerEdges 收敛为 opacity:0（ghz-off），用户看到空地图必须手动拖图找点
# （Playwright 双视口实测 9 枚标记全滚出）。既有用例（d18/g5）同会话已有缓存或
# 只断言 DOM 存在性，均未覆盖。修复：drawMarkers 每屏第一次绘制 fitBounds 一次
# （MAP.fitted 门闩，重绘不重置用户视野）。

def test_first_visit_fitbounds_no_drag_needed(browser, server_url):
    """全新浏览器上下文首访远离成都的项目地图：不拖图即有点位可见且可点进④。"""
    # ---- 造数：点位 (30.55, 104.25) 距成都默认中心 (30.65, 104.07) 约 20km，
    # 390px 视口 zoom12 下水平偏移约 +520px，修复前必然整枚滚出容器右缘 ----
    name = _mk_user(server_url, "fit")
    _approve(server_url, [name])
    token = _login_token(server_url, name, USER_PASS)
    proj = _http(server_url, "POST", "/api/v2/projects", token=token,
                 payload={"name": "首访视野验证" + uuid.uuid4().hex[:5]})
    pid = proj["project"]["id"]
    pt = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=token,
               payload={"lat": 30.55, "lng": 104.25, "note_name": "远处坡脚点"})
    ptid = pt["point"]["id"]

    # browser.new_page() 每次新建独立 context：无 localStorage 点位缓存 = 首访
    page = browser.new_page(viewport={"width": 390, "height": 844})   # 缺陷实测手机视口
    try:
        _login_ui(page, server_url, name, USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/map",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".pt-marker", timeout=20000)

        # 不做任何拖图/平移操作，直接几何测量：至少一枚标记 wrap 与 .map-box
        # 容器矩形相交（有可见面积）且未被 ghz-off 收敛（opacity:0）
        res = page.evaluate(
            """() => {
              const box = document.getElementById('mapBox');
              if (!box) return { ok: false, why: 'no #mapBox' };
              const b = box.getBoundingClientRect();
              const wraps = Array.from(document.querySelectorAll('.pt-marker-wrap'));
              const seen = [];
              for (const w of wraps) {
                const r = w.getBoundingClientRect();
                const inside = r.left < b.right && r.right > b.left
                            && r.top < b.bottom && r.bottom > b.top;
                const rec = { off: w.classList.contains('ghz-off'), inside,
                             x: Math.round(r.left), y: Math.round(r.top),
                             w: Math.round(r.width), h: Math.round(r.height) };
                seen.push(rec);
                const badge = w.querySelector('.pt-marker');
                if (!rec.off && inside && badge)
                  return { ok: true, pointId: badge.getAttribute('data-point-id'),
                           total: wraps.length, seen };
              }
              return { ok: false, total: wraps.length, seen,
                       box: { l: Math.round(b.left), r: Math.round(b.right),
                              t: Math.round(b.top), b: Math.round(b.bottom) } };
            }""")
        assert res.get("ok"), (
            f"首访无缓存时应有至少一枚标记在 .map-box 容器矩形内可见（无 ghz-off），"
            f"实际：{res}（修复前=用户看到空地图须手动拖图）")
        assert res.get("total") >= 1, "项目已建 1 个点位，标记应存在"

        # 点这枚可见标记 → 跳转④记录页（hash 含 /records/）
        point_id = res["pointId"]
        assert point_id, "可见标记应带 data-point-id"
        page.locator(f".pt-marker[data-point-id='{point_id}']").click()
        page.wait_for_function(
            f"location.hash === '#p/{pid}/records/{ptid}'", timeout=15000)
        assert "/records/" in page.url, f"点击标记应进入记录页，实际 {page.url}"
    finally:
        page.close()
