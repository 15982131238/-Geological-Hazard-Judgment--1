# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w2_map_structure.py - W2 地图/点位结构断言（读静态文件+Node，零浏览器）

【来源与断言面分工（评审 W2#5 登记）】本文件为门禁补充线（9/30 03:37）：分工与
重复断言面说明见 test_w2_map_static_structure.py 文件头（同一登记，两处可见）。

与 test_web_v2_map_points.py（Playwright 渲染断言）互补，补其未覆盖的结构面：
- wgs84.js / levels.js 纯函数单测经 **Node 直跑**（验收 2/3 的「单测」口径落为持久
  测试；无 node 环境自动跳过——浏览器等价断言在 test_web_v2_map_points.py）：
  境内点非恒等且偏移<0.01°、境外恒等、NaN 安全；abandoned 优先于等级（定稿 L114）
- D9 稳定性（定稿/工单口径）：tileerror→2s 节流整层 redraw（60 次上限）防死循环、
  tileload 计数归零；定位授权被拒→引导开启+重试按钮不降级（②③两屏）；点位/项目
  brief 落 localStorage 缓存弱网可用；Leaflet 库缺失→刷新重试入口（不提供降级地图）；
  SPA 换屏 destroyMap 防实例/定时器泄漏
- SW 预缓存：CACHE 升 v5、leaflet/levels/wgs84/v2_map 进 ASSETS（离线首访后可用）
- 关键取舍（登记 a）：auth_ui.js 游客分支改「登录态优先」——guest && 有 token 不走
  游客通道（登录后 goto/hash 直达刷新不被劫持回 judge）；无 token 游客通道本体保留
  （conftest.py:87-90 ghz_guest 注入依赖，既有 8 个游客测试的回归红线）
- 坐标系双向口径：geolocation 成功回调必经 wgs84ToGcj02（唯一 getCurrentPosition，
  Playwright 文件已测）；反向口径——③屏图钉微调 moveend 与建点 POST 的 latlng 已是
  GCJ02 **免转换**（二次转换会造成反向偏移，同样致命）
- 「界面不显示修改痕迹」（定稿 UI 验收 L252/D15）扩大到 W2 全部改动文件
- styles.css 零外部 @import/url 引用（验收 1 零 CDN 的 CSS 侧补口）

真机边界（与工单口径一致，如实声明）：地图手势、定位授权弹窗、瓦片网络加载无法
headless 自动化——本文件只做结构与代码正确性判定，人工冒烟仅参考不判收。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
NODE = shutil.which("node")


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """按函数头截取函数体（到首个『行首两空格 + }』为止）；找不到即断言失败。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


def _run_node_js(path: Path, probe: str) -> dict:
    """Node 直跑一个挂 window.__ghz* 的 IIFE，probe 为取数表达式，返回 JSON。"""
    script = ("const fs=require('fs');global.window={};"
              "eval(fs.readFileSync(process.env.GEA_JS,'utf8'));"
              + probe + ";console.log(JSON.stringify(out));")
    env = dict(os.environ, GEA_JS=str(path))
    r = subprocess.run([NODE, "-e", script], env=env, capture_output=True,
                       text=True, timeout=60, cwd=str(ROOT))
    assert r.returncode == 0, f"node 执行失败：{r.stderr[-800:]}"
    return json.loads(r.stdout.strip().splitlines()[-1])


# ====== wgs84.js 纯函数单测（验收 3，Node 直跑零浏览器）======

@pytest.mark.skipif(NODE is None, reason="本机无 node；浏览器等价断言见 test_web_v2_map_points.py")
def test_wgs84_pure_functions_node():
    out = _run_node_js(STATIC / "wgs84.js", """
var w = window.__ghzWgs84;
var bj = w.wgs84ToGcj02(116.4, 39.9);            // 境内（北京）
var cd = w.wgs84ToGcj02(104.07, 30.65);          // 境内（成都）
var ov = w.wgs84ToGcj02(-105.0, 35.0);           // 境外（美国本土）
var edge = w.wgs84ToGcj02(71.0, 39.9);           // outOfChina 西边界外 → 恒等
var nn = w.wgs84ToGcj02(NaN, 39.9);              // NaN 安全：透传不抛
var back = w.gcj02ToWgs84(bj.lng, bj.lat);       // 粗逆回差
out = { bj: bj, cd: cd, ov: ov, edge: edge, nnNaN: isNaN(nn.lng) && !isNaN(nn.lat),
        back: back };""")
    dLng, dLat = abs(out["bj"]["lng"] - 116.4), abs(out["bj"]["lat"] - 39.9)
    assert 0 < dLng < 0.01 and 0 < dLat < 0.01, f"境内转换应非恒等且偏移<0.01°：{out['bj']}"
    cLng, cLat = abs(out["cd"]["lng"] - 104.07), abs(out["cd"]["lat"] - 30.65)
    assert 0 < cLng < 0.01 and 0 < cLat < 0.01, f"成都点偏移异常：{out['cd']}"
    assert out["ov"] == {"lng": -105.0, "lat": 35.0}, f"境外点应恒等返回：{out['ov']}"
    assert out["edge"] == {"lng": 71.0, "lat": 39.9}, f"范围外点应恒等：{out['edge']}"
    assert out["nnNaN"] is True, "NaN 输入应透传不抛错（lng 保持 NaN、lat 原值，不置 0）"
    back = out["back"]
    assert abs(back["lng"] - 116.4) < 0.01 and abs(back["lat"] - 39.9) < 0.01, \
        f"GCJ02→WGS84 粗逆回差应 <0.01°：{back}"


# ====== levels.js 映射单测（验收 2：abandoned 优先级分支，Node 直跑）======

@pytest.mark.skipif(NODE is None, reason="本机无 node；浏览器等价断言见 test_web_v2_map_points.py")
def test_levels_mapping_and_abandoned_priority_node():
    out = _run_node_js(STATIC / "levels.js", """
var lv = window.__ghzLevels;
out = {
  all: Object.keys(lv.LEVELS),
  e3: lv.resolve('E3', 'active'), e3n: lv.resolve('E3', undefined),
  ab_e1: lv.resolve('E1', 'abandoned'), ab_e4: lv.resolve('E4', 'abandoned'),
  unk: lv.resolve('E9', 'active'), none: lv.resolve('', 'active'),
  mk: lv.markerCls('E0', 'active'),
  badge: lv.badgeHtml('E2'),
  orders: ['E4','E3','E2','E1','E0',''].map(function(k){ return lv.LEVELS[k].order; })
};""")
    assert set(out["all"]) == {"E4", "E3", "E2", "E1", "E0", "", "abandoned"}, \
        f"映射键应为 E0~E4+未判别+废弃：{out['all']}"
    assert out["e3"]["cls"] == "lv-e3" and out["e3n"]["cls"] == "lv-e3"
    # 废弃强制灰，优先于任何 last_urgency（定稿 L114 优于 L257 / point_routes.py:121-122）
    assert out["ab_e1"]["cls"] == "lv-abandoned" and out["ab_e4"]["cls"] == "lv-abandoned"
    assert out["ab_e1"]["text"] == "已废弃"
    assert out["unk"]["cls"] == "lv-none" and out["none"]["text"] == "未判别", "未知/空等级→未判别灰"
    assert out["mk"] == "lv-e0"
    assert "lv-e2" in out["badge"] and 'data-level="E2"' in out["badge"]
    # order 严格单调降（E4 5 … E0 1），供后续排序类需求
    assert out["orders"] == [5, 4, 3, 2, 1, 0], f"order 单调：{out['orders']}"


# ====== D9 稳定性结构断言 ======

def test_d9_tile_retry_throttle_and_cap():
    v2m = _read("v2_map.js")
    layer = _fn_body(v2m, "function amapTileLayer(kind) {")
    # tileerror → 节流（2s 一次整层 redraw）+ 上限（60 次）防死循环；tileload 归零
    assert "layer.on('tileerror'" in layer and "layer.on('tileload'" in layer
    assert "fails++" in layer and "fails > 24" in layer, "重试须有上限防死循环（24 次）"
    assert "setTimeout" in layer and "2500" in layer, "tileerror 应 2.5s 节流整层重试"
    assert "layer.redraw()" in layer
    assert "fails = 0;" in layer, "任一瓦片成功即归零计数（连片失败才整层重载）"
    # 瓦片源为高德在线 GCJ02（数据源，非库 CDN）；本地 Leaflet vendor 零 CDN
    assert "webrd0{s}.is.autonavi.com" in v2m and "subdomains: '1234'" in layer


def test_d9_geolocation_denied_guided_not_degraded():
    v2m = _read("v2_map.js")
    for fn in ("function renderMapScreen(main, pid, focus, from) {", "function renderPointScreen(main, pid) {"):
        body = _fn_body(v2m, fn)
        # 授权被拒 → 引导开启 + 重试按钮（不降级、不静默）；失败/超时 → 重试入口
        assert "定位授权被拒绝" in body, f"{fn} 缺授权被拒引导文案"
        assert "重试定位" in body, f"{fn} 缺重试定位按钮"
        assert "正在定位…" in body
    loc = _fn_body(v2m, "function locate(ui) {")
    assert "err.code === 1" in loc, "code=1（授权拒绝）应走 denied 分支（引导开启）"
    assert "不支持定位" in loc, "无 geolocation API 亦明示不降级"


def test_d9_offline_caches_and_no_degraded_map():
    v2m = _read("v2_map.js")
    # 点位列表 + 项目 brief 双缓存（弱网数据不丢，目标澄清 L27）
    assert "'ghz_points_' + pid" in v2m, "点位列表缓存键 ghz_points_{pid}"
    assert "'ghz_proj_' + pid" in v2m, "项目 brief 缓存键 ghz_proj_{pid}（short_name 兜底）"
    rp = _fn_body(v2m, "function renderPoints(pid, fromCache) {")
    assert "readPtsCache(pid)" in rp and "drawMarkers(cached.points, true)" in rp, \
        "拉取失败应落本地缓存继续可用（弱网兜底）"
    bm = _fn_body(v2m, "function buildMap(container, center, zoom) {")
    assert "if (!window.L)" in bm and "map-fatal" in bm and "location.reload()" in bm, \
        "Leaflet 未加载应给刷新重试入口（不提供降级地图，D9 不降级口径）"
    # SPA 换屏销毁重建：三屏入口首行 destroyMap（防 Leaflet 实例/定时器泄漏）
    # （_fn_body 的 group(0) 含函数头行，首条语句在第 1 行）
    for fn in ("function renderMapScreen(main, pid, focus, from) {", "function renderPointScreen(main, pid) {",
               "function renderRecordsScreen(main, pid, ptid) {"):
        lines = _fn_body(v2m, fn).strip().splitlines()
        assert len(lines) > 1 and lines[1].strip() == "destroyMap();", \
            f"{fn} 应首行销毁旧地图实例"


# ====== SW 预缓存（离线可用闭环）======

def test_sw_precache_leaflet_and_v5():
    sw = _read("geohazard-sw.js")
    # W2 评审修复：ASSETS 改为与 index.html 版本化 URL 逐字同步（Cache.match 默认
    # 含 query 精确匹配），CACHE 随之升 v9；逐字对账断言在 test_w2_map_static_structure.py
    assert re.search(r"const CACHE = 'geohazard-v\d+'", sw), "CACHE 应升 v9（ASSETS 版本化 URL 同步，旧缓存清理）"
    for asset in ("/static/assets/leaflet/leaflet.js", "/static/assets/leaflet/leaflet.css",
                  "/static/levels.js", "/static/wgs84.js", "/static/v2_map.js"):
        assert asset in sw, f"SW 预缓存清单缺 {asset}"
    assert "caches.delete" in sw, "activate 应清理旧版本缓存"


# ====== 关键取舍 a：游客分支登录态优先（回归红线锁定）======

def test_guest_branch_login_first_regression_guard():
    ui = _read("auth_ui.js")
    # W2 修正：有登录态时游客标记不得劫持（登录后 goto/hash 直达 #p/{pid}/… 靠会话恢复）
    assert "if (guest && window.__ghzToken) { guest = false; }" in ui, \
        "游客分支必须登录态优先（否则项目内路由经刷新永不可达）"
    i_guard = ui.index("if (guest && window.__ghzToken)")
    i_guest = ui.index("if (guest) {")
    assert i_guard < i_guest, "登录态优先判定必须在进入游客通道之前"
    # 无 token 游客通道本体保留（conftest.py:87-90 ghz_guest 注入依赖，既有 8 个游客测试）
    assert "CURRENT = CURRENT || { username: 'guest', real_name: '游客', role: 'guest' };" in ui
    assert "ROUTE = 'judge';" in ui


# ====== 坐标系双向口径：geolocation 必转、地图 latlng 免转 ======

def test_coordinate_conversion_directions():
    v2m = _read("v2_map.js")
    # 正向（关键修正）：geolocation 成功回调内必经 wgs84ToGcj02 后才上图/入库
    loc = _fn_body(v2m, "function locate(ui) {")
    assert loc.index("getCurrentPosition") < loc.index("wgs84ToGcj02") < loc.index("ui.ok("), \
        "成功回调应先转 GCJ02 再交 ui.ok（上图/入库）"
    # 反向（免转换同样致命）：③屏图钉微调 moveend 与建点 POST 直接用地图 latlng（GCJ02）
    pt = _fn_body(v2m, "function renderPointScreen(main, pid) {")
    mv = re.search(r"MAP\.map\.on\('moveend', function \(\) \{.*?\}\);", pt, re.S)
    assert mv, "③屏应有 moveend 图钉微调接线"
    assert "wgs84ToGcj02" not in mv.group(0), "地图 latlng 已是 GCJ02，moveend 不得二次转换（反向偏移）"
    create = _fn_body(pt, "$('btnCreate').onclick = function () {")
    assert "var body = { lat: latlng.lat, lng: latlng.lng };" in create
    assert "wgs84ToGcj02" not in create, "建点 POST 不得二次转换（后端 gcj02 原值入库）"
    # 蓝点与中心图钉共用 GCJ02 输入
    blue = _fn_body(v2m, "function drawBlueDot(map, gcj, accuracy) {")
    assert "wgs84ToGcj02" not in blue


# ====== D15/L252 扩大面 + styles.css 零外部引用 ======

def test_no_revision_trace_words_all_w2_files():
    for name in ("v2_map.js", "levels.js", "wgs84.js", "v2_ui.js",
                 "index.html", "styles.css", "geohazard-sw.js"):
        text = _read(name)
        assert "修改次数" not in text and "修改历史" not in text, \
            f"{name} 出现修改痕迹字样（定稿 UI 验收 L252/D15）"


def test_styles_css_no_external_references():
    css = _read("styles.css")
    assert "@import" not in css, "styles.css 不得 @import 外部样式（零 CDN）"
    assert not re.search(r"url\(\s*['\"]?https?:", css), \
        "styles.css 不得引用外部 URL 资源（零 CDN；leaflet 图标走本地相对路径）"
