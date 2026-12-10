# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w2_map_static_structure.py - W2 地图/点位 静态结构补充断言（读文件即判定）

【来源与断言面分工（评审 W2#5 登记）】本文件为门禁补充线（9/30 03:36），非工单
「预计改动」清单原生项；与 test_w2_map_structure.py 同为静态断言，分工口径——
本文件管 SW 预缓存对账/三屏委托/D9 守卫/防重入/两层色 token/Node 纯函数单测；
test_w2_map_structure.py 管 D9 状态机文案/guest 分支回归红线/坐标系双向口径/修改
痕迹全文件扫描/styles.css 零外部引用。两文件在「SW v5→v7、D9 重试上限、
wgs84/levels Node 单测」三处存在重复断言面：同一静态串两处锁定，任一实现变更
须两处同步——收敛合并需门禁 owner 确认（本工单不改预置用例集，仅登记）。

与 test_web_v2_map_points.py（Playwright+真实后端，含 D18 造数渲染断言）互补，零浏览器、
零出网，补足实现方测试未覆盖的六个面：
- service worker 预缓存（D9 离线前提）：CACHE v6 + ASSETS 与 index.html 版本化 URL
  **逐字同步**（评审 W2 修正：Cache.match 默认 ignoreSearch=false，query 参与匹配键，
  无 ?v= 的预缓存条目永不命中）；SW 注册 scope='/' + 后端 Service-Worker-Allowed 头
  （评审 W2：默认作用域 /static/ 管不到主入口）
- v2_ui→v2_map 三屏委托：map/point/records 运行时解引用 __ghzV2Map（v2_map 未加载
  落 W1 占位不白屏）；invitations 主界面级特判（定稿 L217 入口在①红点）
- D9 稳定性守卫：buildMap 的 window.L 缺失浮层（不降级给刷新重试）、瓦片 tileerror
  重试上限/防重入、三屏入口统一 destroyMap（防 SPA 换屏 Leaflet 实例泄漏）、
  moveend/drawMarkers 空引用守卫
- D15 修正点固化：④徽章 badgeHtml(rec.urgency || '') 单参（等级是记录自身属性，
  废弃点记录保留原等级；废弃态由顶栏徽章+隐藏继续判别表达）
- 防重入模式：projSave/btnCreate/recRename 提交中 disabled（防连点并发创建）
- styles.css 两层色 token 一致：.lv-* 徽章与 .pt-marker.lv-* 标记同值（色值唯一定
  义处的两层消费方不分叉）；.lv-e3 全文件唯一定义；并行段去重后的 3 条缺项在位
- 纯函数单测（Node 子进程，脱离 Chrome 可跑）：wgs84.js 境内偏移∈(0,0.01°)/境外恒等/
  粗逆回程、levels.js 废弃优先级/未知等级回落（验收 2/3 的"单测"口径；node 缺失时
  skip，浏览器路径由 test_web_v2_map_points.py::test_wgs84_pure_functions 覆盖）

真机行为（瓦片网络加载、定位授权弹窗、手势拖动）无法自动化，不判收——与
test_web_v2_map_points.py 文件头同口径。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== service worker 预缓存（D9 离线前提）======

def test_sw_precaches_all_w2_assets():
    sw = _read("geohazard-sw.js")
    assert re.search(r"const CACHE = 'geohazard-v\d+'", sw), "CACHE 随资源版本联动 bump 触发重缓存（版本号不锁字面，逐字对账在本函数下方）"
    # 评审 W2 修正：Cache.match 默认 ignoreSearch=false（query 参与匹配键），ASSETS
    # 预缓存条目必须与 index.html 的版本化请求 URL **逐字一致**（带 ?v=N），
    # 否则 install 预缓存永不命中、离线兜底退化为仅运行时缓存
    html = _read("index.html")
    versioned = re.findall(r'"(/static/[^"]+\?v=\d+)"', html)
    assert versioned, "index.html 应存在版本化静态引用"
    for url in versioned:
        assert f"'{url}'" in sw, f"ASSETS 应与 index.html 版本化 URL 逐字同步：{url}"
    # SW 作用域闭环（评审 W2）：注册带 scope='/'，后端对 SW 文件下发
    # Service-Worker-Allowed: / 头（默认作用域 /static/ 管不到主入口页）
    assert "{ scope: '/' }" in html, "SW 注册应声明 scope='/'（否则只覆盖 /static/ 直开路径）"
    app = (ROOT / "13_backend" / "app.py").read_text(encoding="utf-8")
    assert "Service-Worker-Allowed" in app, "后端应对 SW 文件下发 Service-Worker-Allowed: / 头"
    assert app.index("_sw_page") < app.index('app.mount("/static"'), \
        "SW 显式路由应在 StaticFiles mount 之前注册（否则被 mount 截走）"


# ====== v2_ui → v2_map 三屏委托与占位兜底 ======

def test_v2_ui_delegates_map_screens_with_placeholder_fallback():
    v2 = _read("v2_ui.js")
    body = _fn_body(v2, "function renderRoute(route, main) {")
    # 运行时解引用（v2_map.js 未加载 → 落 W1 占位屏，不白屏不报错）
    assert "var vm = window.__ghzV2Map;" in body
    assert "if (kind === 'map' && vm) { vm.renderMapScreen(main, pid, focus, fromWhere); return; }" in body
    assert "if (kind === 'point' && vm) { vm.renderPointScreen(main, pid); return; }" in body
    assert "if (kind === 'records' && vm) { vm.renderRecordsScreen(main, pid, m[3]); return; }" in body
    # invitations 主界面级特判（不带 pid；定稿 L217 入口在①红点，W5 实现）
    assert "if (route === 'invitations') {" in body and "name = '邀请通知';" in body
    # 屏名表更新：②③④ 三屏 + edit/invite 文案（'invitations' 不在表内=主界面级特判承担）
    m = re.search(r"var SCREEN_NAMES = \{(.*?)\};", v2, re.S)
    assert m, "SCREEN_NAMES 应存在"
    for pair in ("'map': '项目地图'", "'point': '选点'", "'records': '点位记录'",
                 "'edit': '修改保存'", "'invite': '邀请搜索'"):
        assert pair in m.group(1), f"SCREEN_NAMES 缺 {pair}"
    assert "'invitations'" not in m.group(1)
    # 其余屏/v2_map 未加载 → 占位兜底在位（不伪造功能）
    assert "将在后续版本开放" in body and "id=\"projBack\"" in body
    # 出口侧守卫（评审 W2）：离开②③④到任何屏（①主界面/占位/邀请通知）统一销毁
    # 旧 Leaflet 实例——renderRoute 入口先 destroyMap（三屏入口重建前再次调用，幂等）
    assert "window.__ghzV2Map) { try { window.__ghzV2Map.destroyMap(); } catch (e) {} }" in body, \
        "renderRoute 应在非②③④分支统一销毁旧地图实例（防 detached 容器泄漏）"
    # 锚点用委托调用行（注释文字里也含 renderMapScreen，不可作位置锚点）
    # 20261210：委托调用扩为 4 参（focus + fromWhere，来源感知返回）
    assert body.index("window.__ghzV2Map.destroyMap()") < body.index(
        "vm.renderMapScreen(main, pid, focus, fromWhere)"), \
        "出口侧销毁应先于三屏委托执行"


# ====== D9 稳定性守卫（v2_map.js）======

def test_d9_map_library_and_tile_retry_guards():
    v2m = _read("v2_map.js")
    build = _fn_body(v2m, "function buildMap(container, center, zoom) {")
    # Leaflet 未加载（离线且无缓存首访）：不降级，给刷新重试浮层（不 ReferenceError）
    assert "if (!window.L) {" in build
    assert "地图组件加载失败" in build and "刷新重试" in build
    assert "return null;" in build
    # 瓦片失败自动重载：上限防死循环 + timer 防重入 + 成功清零
    tile = _fn_body(v2m, "function amapTileLayer(kind) {")
    assert "if (timer || fails > 24) return;" in tile, "重试须有上限且防重入"
    assert "fails === 6" in tile, "连片失败应有可见的受阻提示（不再静默灰屏）"
    assert "layer.redraw()" in tile
    assert "layer.on('tileload', function () { fails = 0; });" in tile
    # 三屏入口统一销毁旧实例（SPA 换屏防 Leaflet 实例/定时器泄漏）
    for header in ("function renderMapScreen(main, pid, focus, from) {",
                   "function renderPointScreen(main, pid) {",
                   "function renderRecordsScreen(main, pid, ptid) {"):
        assert _fn_body(v2m, header).index("destroyMap();") < 200, f"{header} 入口应先 destroyMap"
    # 空引用守卫：moveend 挂钩与标记绘制均在地图实例存在时才执行（buildMap 可能返回 null）
    assert "if (MAP.map) MAP.map.on('moveend'" in v2m
    assert "if (!(MAP && MAP.map)) return;" in _fn_body(v2m, "function drawMarkers(points, offline) {")
    # 跨项目守卫的类型口径（W2 评审修复回归锁）：路由捕获的 pid 是字符串、后端
    # project_id 是数值，直接 !== 恒不等会丢弃全部标记——必须统一 String 后比较
    dm = _fn_body(v2m, "function drawMarkers(points, offline) {")
    assert "String(MAP.pid) !== String(first.project_id)" in dm, \
        "跨项目守卫须 String 化比较（字符串 pid vs 数值 project_id 的类型坑）"


def test_records_badge_is_record_own_urgency():
    """D15 修正点固化：④徽章取记录自身 urgency 单参——废弃点历史记录保留原等级
    （定稿 L114「记录保留可查」）；废弃态表达=顶栏「已废弃」徽章+隐藏继续判别。"""
    v2m = _read("v2_map.js")
    draw = _fn_body(v2m, "function drawRecords(pid, ptid, data) {")
    assert "lv.badgeHtml(rec.urgency || '')" in draw
    assert "badgeHtml(rec.urgency || ''," not in draw, "不得把点位状态作第二参（会抹掉废弃点原等级）"
    # 废弃态两处表达在位：顶栏徽章经 levels.badgeHtml 取映射（评审 W2：唯一映射源
    # 无旁路，badgeHtml('','abandoned')→resolve→LEVELS['abandoned']）
    assert "lv.badgeHtml('', point.status)" in draw
    assert 'lv-badge lv-abandoned">已废弃' not in draw, "顶栏废弃徽章不得硬编码 class（应经 levels.js 映射）"
    assert "if (!abandoned) {" in draw and "recContinue" in draw
    # 空态分支（评审 W2）：废弃+零记录时引导不得指向不存在的「点下方按钮」
    assert "该点还没判过；点位已废弃" in draw


# ====== 防重入模式（提交中 disabled）======

def test_submit_buttons_disable_while_pending():
    v2 = _read("v2_ui.js")
    sub = _fn_body(v2, "function submitProject() {")
    assert "if (sb.disabled) return;" in sub, "创建项目防连点"
    assert "sb.disabled = true;" in sub and "sb.disabled = false;" in sub, "提交中禁用、失败恢复"
    v2m = _read("v2_map.js")
    create = _fn_body(v2m, "$('btnCreate').onclick = function () {")
    assert "if (btn.disabled) return;" in create and "btn.disabled = true;" in create
    assert "btn.disabled = false;" in create, "建点失败应恢复按钮"
    rename = _fn_body(v2m, "$('recRename').onclick = function () {")
    assert "if (btn.disabled) return;" in rename and "btn.disabled = true;" in rename
    # 废弃防重入（评审 W2）：confirm 后在途禁点，失败恢复、409 给专用文案
    ab = _fn_body(v2m, "if (ab) ab.onclick = function () {")
    assert "if (ab.disabled) return;" in ab and "ab.disabled = true;" in ab
    assert "ab.disabled = false;" in ab, "废弃失败应恢复按钮"
    # 管理卡展开降级（评审 W2）：唯一主按钮——recContinue 随 recManage 展开/收起切换
    edit = _fn_body(v2m, "$('recEdit').onclick = function () {")
    assert "cont.className = opening ? 'btn btn--soft map-cta' : 'btn btn--primary map-cta';" in edit


# ====== styles.css：两层色 token 一致 + 去重后缺项 ======

def test_styles_css_two_layer_color_tokens_consistent():
    css = _read("styles.css")
    for k in ("e4", "e3", "e2", "e1", "e0", "none", "abandoned"):
        badge = re.search(r"\.lv-%s\{background:([^;}]+)\}" % k, css)
        dot = re.search(r"\.pt-marker\.lv-%s \.pt-dot\{background:([^;}]+)" % k, css)
        assert badge and dot, f"等级 {k} 的徽章与标记两层样式都应存在"
        assert badge.group(1) == dot.group(1), \
            f"等级 {k} 两层色 token 分叉：{badge.group(1)} != {dot.group(1)}"
    # .lv-e3 全文件唯一定义（并行段去重验收：实现说明登记 styles.css:1165 一处）
    assert len(re.findall(r"^\.lv-e3\{", css, re.M)) == 1, ".lv-e3 定义必须唯一"
    # 并行段去重后保留的 3 条缺项（styles.css:1230-1233）
    for cls in (".map-fatal{", ".pt-form{", ".lv-badge.lv-abandoned{"):
        assert cls in css, f"去重后缺项丢失：{cls}"
    # ②③④ 屏结构类在位
    for cls in (".pt-marker{", ".pt-dot{", ".pt-label{", ".map-topbar{", ".map-box{",
                ".pin-overlay{", ".rec-item{", ".rec-tag{", ".rec-empty{"):
        assert cls in css, f"styles.css 缺 {cls}"


# ====== G1：②顶栏入口「图标+文字」+ .map-op 触控高度 ≥40px ======

def test_g1_map_topbar_ops_icon_with_text():
    v2m = _read("v2_map.js")
    # 两个入口按钮内均为 图标 + 可见文字（触屏无 hover：title 不可见，文字承担语义）
    assert ">成员</span></button>" in v2m and ">筛选导出</span></button>" in v2m, \
        "mapMembers/mapExport 应渲染可见文字（成员 / 筛选导出）"
    for ico, txt, bid in (("👥", "成员", "mapMembers"), ("⋱", "筛选导出", "mapExport")):
        m = re.search(r'id="%s".*?</button>' % bid, v2m, re.S)
        assert m, f"顶栏按钮 {bid} 缺失"
        frag = m.group(0)
        assert ico in frag and txt in frag, f"{bid} 应为图标+文字（{ico} {txt}）"
        assert 'aria-hidden="true"' in frag, f"{bid} 的图标应 aria-hidden（避免读屏重复播报）"
    # 跳转目标不回归
    assert "$('mapMembers').onclick = function () { go('p/' + pid + '/members'); };" in v2m
    assert "$('mapExport').onclick = function () { go('p/' + pid + '/export'); };" in v2m

    css = _read("styles.css")
    rule = re.search(r"\.map-op\{([^}]*)\}", css)
    assert rule, "styles.css 应有 .map-op 规则"
    body = rule.group(1)
    assert "display:inline-flex" in body and "align-items:center" in body, \
        ".map-op 需 flex 布局才能图标+文字同行居中"
    mh = re.search(r"min-height:(\d+)px", body)
    assert mh and int(mh.group(1)) >= 40, f".map-op 触控高度应 ≥40px，实际 {mh and mh.group(1)}px"
    # 小屏不挤压标题：标题可收缩、ops 不参与伸缩
    assert re.search(r"\.map-topbar__name\{[^}]*min-width:0", css), "标题需 min-width:0 才可收缩省略"
    assert re.search(r"\.map-topbar__ops\{[^}]*flex:none", css), "ops 区应 flex:none（不被标题挤压）"


# ====== G2：④记录复选框 / 全选 / 底部「导出所选(N)」======

def test_g2_records_bulk_select_and_export_static():
    """G2 批量选择三件套 + G1 起「导出所选」的调用面（xlsx 选择集：GET export.xlsx?
    task_ids=逗号拼接，Bearer 头，Blob 下载，503 文案指向 openpyxl）。"""
    v2m = _read("v2_map.js")
    draw = _fn_body(v2m, "function drawRecords(pid, ptid, data) {")
    # 标题行「全选」+ 列表容器
    assert 'id="recSelAll"' in draw and "全选" in draw, "记录标题行应有全选控件"
    # 每条记录左侧复选框（与条目按钮并列，不复用 button 作外壳）
    assert 'class="rec-ck"' in draw and 'class="rec-row"' in draw, "每条记录应含复选框行"
    assert '<div class="rec-row" data-task-id=' in draw
    # 复选框与 button.rec-item 并列：button 内不得嵌 input（非法嵌套）
    assert 'type="checkbox" class="rec-ck"' in draw
    item_seg = draw[draw.index('class="rec-row"'):]
    assert item_seg.index('class="rec-ck"') < item_seg.index('<button type="button" class="rec-item"'), \
        "复选框应在条目按钮之前且同级（不嵌在 button 内）"
    # 底部批量导出按钮：软按钮（不抢唯一主按钮位）+ 0 选中置灰 + 计数文案
    assert 'id="recExport" disabled' in draw and "导出所选(0)" in draw
    assert "btn btn--soft rec-bulk__btn" in draw, "导出应为 btn--soft（每屏唯一主按钮规则）"
    assert "btn btn--primary map-cta\" id=\"recContinue\"" in draw, "继续判别仍为唯一实心主按钮"

    bulk = _fn_body(v2m, "function bindRecordBulkExport(pid) {")
    # 0 选中置灰、计数随勾选同步、部分选中 indeterminate
    assert "btn.disabled = on.length === 0;" in bulk
    assert "btn.textContent = '导出所选(' + on.length + ')';" in bulk
    assert "selAll.indeterminate = on.length > 0 && on.length < cks.length;" in bulk
    # 勾选不触发行跳转（stopPropagation + 并列结构）
    assert "c.onclick = function (ev) { ev.stopPropagation(); };" in bulk
    # 全选扇出 + 防重入 + 上限 500
    assert "cks.forEach(function (c) { c.checked = on; });" in bulk
    assert "if (btn.disabled) return;" in bulk
    assert "ids.length > 500" in bulk

    # 契约调用面（G1 起：「导出所选」产出 xlsx 选择集，不再是 docx zip）：
    # GET /records/export.xlsx?task_ids=<逗号拼接>，Bearer 头，Blob 下载
    exp = _fn_body(v2m, "function exportRecordsXlsx(pid, ids, btn, msg) {")
    assert "'/api/v2/projects/' + pid + '/records/export.xlsx?' + q" in exp
    assert "method: 'GET'" in exp
    assert "var q = 'task_ids=' + encodeURIComponent(ids.join(','));" in exp
    assert "'Authorization': 'Bearer ' + (window.__ghzToken || '')" in exp
    # xlsx 下载 + 文件名兜底（records_selected_<YYYYmmdd_HHMMSS>.xlsx）
    assert "URL.createObjectURL(r.blob)" in exp
    assert "records_selected_" in v2m and ".xlsx" in v2m, \
        "回退文件名应为 records_selected_<时间戳>.xlsx"
    # 错误语义与筛选导出同源：400/403/404/503 均给中文，不裸奔
    for st, kw in ((400, "导出参数不合法"), (403, "无权导出该项目记录"),
                   (404, "记录不存在或不属于本项目"), (503, "openpyxl")):
        assert f"st === {st}" in exp, f"应显式处理 {st}"
        assert kw in exp, f"{st} 应有中文文案（{kw}）"
    # 旧 docx 调用面清零（产品决策：④「导出所选」不再产出 zip）
    assert "export-docx" not in v2m and "exportRecordsDocx" not in v2m

    css = _read("styles.css")
    for cls in (".rec-head{", ".rec-selall{", ".rec-row{", ".rec-row__ck{", ".rec-ck{",
                ".rec-bulk{", ".rec-bulk__btn{"):
        assert cls in css, f"styles.css 缺 G2 样式 {cls}"
    # 20261117 UX 触控热区（有意契约变更，登记翻转）：DOM 审计 A-tap high——
    # 复选框本体 18px < 32px 硬门禁（手机点不中，用户实测反馈）。.rec-ck 本体改
    # 36px + appearance:none 自绘 20px 视觉（--ck-* SVG 三态），与 .exp-ck/
    # .admin-table 复选框统一规格；label .rec-row__ck 40x44 命中区继续叠加
    ck = re.search(r"\.rec-ck\{([^}]*)\}", css)
    assert ck and "width:36px" in ck.group(1) and "height:36px" in ck.group(1)
    assert "appearance:none" in ck.group(1)
    assert "var(--ck-off)" in ck.group(1)
    assert ".rec-ck:checked{background-image:var(--ck-on)}" in css
    assert ".rec-ck:indeterminate{background-image:var(--ck-half)}" in css
    # 触控命中区 ≥40px（label 承载）
    ckrow = re.search(r"\.rec-row__ck\{([^}]*)\}", css)
    assert ckrow and re.search(r"min-height:(\d+)px", ckrow.group(1))
    assert int(re.search(r"min-height:(\d+)px", ckrow.group(1)).group(1)) >= 40


# ====== G5：标记等比放大（16→28→44px；JS iconSize + CSS 三处同步）======
# 20261118 断言翻转登记（分支B·UX）：28→44px 的契约变更为有意为之——用户原话
# 「点击定位后，地图上的图标稍微大点嘛，不然看不清」+ DOM 审计 A-tap medium
# （28x28 <32）：点击区 44×44（≥44）、视觉圆点 32px 内容+4px 白描边=40px（≥36）。

def test_g5_marker_enlarged_44px_js_css_in_sync():
    v2m = _read("v2_map.js")
    icon = _fn_body(v2m, "function pointIcon(p) {")
    assert "iconSize: [44, 44]" in icon, "iconSize 应放大到 44×44（点击区 ≥44）"
    assert "iconAnchor: [22, 22]" in icon, "iconAnchor 应为尺寸一半 22×22（否则点位整体偏移）"
    # 标签文本收敛（DOM 审计 G-edge）：备注名展示截短 + title 挂全名
    assert "note.length > 10" in icon and 'class="pt-label" title="' in icon, \
        "标签应截短展示（>10 字符）并挂 title 全名（CSS 省略会触发 B-overflow）"

    css = _read("styles.css")
    marker = re.search(r"\.pt-marker\{([^}]*)\}", css)
    dot = re.search(r"\.pt-dot\{([^}]*)\}", css)
    label = re.search(r"\.pt-label\{([^}]*)\}", css)
    assert marker and dot and label, "styles.css 应保留 .pt-marker/.pt-dot/.pt-label"
    assert "width:44px" in marker.group(1) and "height:44px" in marker.group(1), \
        ".pt-marker 应与 iconSize 同步 44px（不一致会裁切）"
    assert "width:40px" in dot.group(1) and "height:40px" in dot.group(1), \
        ".pt-dot 应等比 40px（全局 border-box：宽含 4px 描边=视觉直径 40px≥36）"
    assert "left:2px" in dot.group(1) and "top:2px" in dot.group(1), \
        ".pt-dot 内缩应同步（(44-40)/2=2px）"
    assert "left:46px" in label.group(1), \
        ".pt-label 的 left 应按 44px 标记 + 2px 间距重算为 46px"
    # 贴右缘翻转到标记左侧（G-edge 收敛）的选择器在位
    assert ".pt-marker--flip .pt-label{left:auto;right:46px}" in css, \
        "标签翻转规则应在位（v2_map.js tameMarkerEdges 依赖）"
    # focus 扩散圈随圆点等比（28→44 时 6/12 → 10/20）
    focus = re.search(r"\.pt-marker--focus \.pt-dot\{([^}]*)\}", css)
    assert focus and "0 0 0 10px" in focus.group(1) and "0 0 0 20px" in focus.group(1), \
        "focus 扩散圈应按放大后的圆点等比调整"
    # 既有选择器/类名不得破坏（playwright 依赖 .pt-marker.lv-*）
    for k in ("e4", "e3", "e2", "e1", "e0", "none", "abandoned"):
        assert f".pt-marker.lv-{k} .pt-dot{{background:" in css, f".pt-marker.lv-{k} 选择器被破坏"


# ====== 20261118 UX：项目地图页 DOM 审计阻塞项清零（分支B）======

def test_ux_map_dom_audit_blockers_fixed_static():
    """静态面钉死：Leaflet 原生控件触控热区 + 顶栏按钮高度 + 项目名两行夹断。
    断言翻转登记（分支B·UX，v47）：.map-op 40→44、zoom 钮 30→44、attribution 链
    ≥32（BSD 许可要求保留，只放大不删）、#mapProjName 单行省略→两行夹断+title。"""
    v2m = _read("v2_map.js")
    css = _read("styles.css")

    # Leaflet 缩放钮 44×44（覆盖 leaflet.css 的 26/30px；styles.css 晚加载同特异性即胜）
    assert ".leaflet-bar a,.leaflet-touch .leaflet-bar a{width:44px;height:44px" in css, \
        "缩放钮应放大到 44×44（DOM 审计 A-tap medium 30x30<32，尽力 44）"
    # attribution「Leaflet」链可点 ≥32（high 51x14；不删 attribution=Leaflet BSD 要求）
    attr = re.search(r"\.leaflet-control-attribution a\{([^}]*)\}", css)
    assert attr and "min-height:32px" in attr.group(1) and "min-width:32px" in attr.group(1), \
        "attribution 链应可点 ≥32×32（只放大美化，不得删除）"
    # .map-op 触控高度 44（#mapMembers/#mapExport 审计 40px 高 <44）
    op = re.search(r"\.map-op\{([^}]*)\}", css)
    mh = re.search(r"min-height:(\d+)px", op.group(1))
    assert mh and int(mh.group(1)) >= 44, f".map-op 触控高度应 ≥44px，实际 {mh and mh.group(1)}px"
    # #mapProjName：两行夹断（水平不再截断）+ v2_map.js 挂 title 全名
    name = re.search(r"\.map-topbar__name\{([^}]*)\}", css)
    assert name and "-webkit-line-clamp:2" in name.group(1), \
        "项目名应两行自适应夹断（单行省略会触发 B-overflow 截断口径）"
    assert "el.title = brief.name" in v2m, "mapProjName 应挂 title 供看全名"
    # 电子/卫星钮高 36 / #btnLocateMe 44（内联样式面）
    extras = _fn_body(v2m, "function buildMapExtras(map, state) {")
    assert "height:36px" in extras and "width:44px;height:44px" in extras, \
        "电子/卫星钮高应 36px、#btnLocateMe 应 44×44"
    # 滚出容器的标记 opacity:0 收敛 + moveend/zoomend 重算（G-edge 清零）
    assert "function tameMarkerEdges()" in v2m and \
        "map.on('moveend zoomend', tameMarkerEdges)" in v2m, \
        "标记右缘收敛函数应在位并随平移/缩放重算"


# ====== 纯函数单测（Node 子进程，脱离 Chrome；验收 2/3 的"单测"口径）======

_NODE_HARNESS = r"""
globalThis.window = globalThis;
const fs = require('fs');
const dir = process.env.GHZ_STATIC;
new Function(fs.readFileSync(dir + '/wgs84.js', 'utf8'))();
new Function(fs.readFileSync(dir + '/levels.js', 'utf8'))();
const w = window.__ghzWgs84, lv = window.__ghzLevels;
const out = {};
// 境内点（北京 116.4E,39.9N）：非恒等且偏移 <0.01°
const c = w.wgs84ToGcj02(116.4, 39.9);
out.dLng = Math.abs(c.lng - 116.4); out.dLat = Math.abs(c.lat - 39.9);
// 境外点恒等
const o = w.wgs84ToGcj02(-105.0, 35.0);
out.identityLng = o.lng; out.identityLat = o.lat;
// 范围粗判
out.oocIn = w.outOfChina(116.4, 39.9); out.oocOut = w.outOfChina(-105.0, 35.0);
// GCJ02→WGS84 粗逆仅供回显：回程落回原 WGS 附近（<0.01°）
const rt = w.gcj02ToWgs84(c.lng, c.lat);
out.rtLng = Math.abs(rt.lng - 116.4); out.rtLat = Math.abs(rt.lat - 39.9);
// levels：废弃优先于等级、未知等级回落未判别灰
out.resAb = lv.resolve('E1', 'abandoned').cls;
out.resActive = lv.resolve('E1', 'active').cls;
out.resNone = lv.resolve('', 'active').cls;
out.resE3 = lv.resolve('E3', undefined).cls;
out.resUnknown = lv.resolve('E9', 'active').cls;
out.markerAb = lv.markerCls('E3', 'abandoned');
out.badge = lv.badgeHtml('E2');
out.lvKeys = Object.keys(lv.LEVELS).join(',');
console.log(JSON.stringify(out));
"""


def test_wgs84_levels_pure_functions_node():
    if shutil.which("node") is None:
        pytest.skip("node 不可用：纯函数单测经浏览器路径由 "
                    "test_web_v2_map_points.py 覆盖")
    env = dict(os.environ, GHZ_STATIC=str(STATIC))
    r = subprocess.run(["node", "-e", _NODE_HARNESS], env=env, timeout=30,
                       capture_output=True, text=True, cwd=str(ROOT))
    assert r.returncode == 0, f"node 执行失败：{r.stderr[-500:]}"
    o = __import__("json").loads(r.stdout.strip().splitlines()[-1])

    # wgs84.js：境内非恒等且偏移 <0.01°（≈1km 量级，100 倍裕度）
    assert 0 < o["dLng"] < 0.01 and 0 < o["dLat"] < 0.01, f"境内转换偏移异常：{o}"
    assert o["identityLng"] == -105.0 and o["identityLat"] == 35.0, "境外点应恒等"
    assert o["oocIn"] is False and o["oocOut"] is True
    assert 0 < o["rtLng"] < 0.01 and 0 < o["rtLat"] < 0.01, "粗逆回程应落回原 WGS 附近"

    # levels.js：废弃灰优先于任何 last_urgency（定稿 L114）；未知等级回落 lv-none
    assert o["resAb"] == "lv-abandoned", "废弃必须优先于等级（E1+abandoned 仍灰）"
    assert o["resActive"] == "lv-e1" and o["resE3"] == "lv-e3"
    assert o["resNone"] == "lv-none" and o["resUnknown"] == "lv-none"
    assert o["markerAb"] == "lv-abandoned"
    assert "lv-badge lv-e2" in o["badge"] and 'data-level="E2"' in o["badge"]
    # 七键齐：E4~E0 + 未判别（''）+ 废弃
    assert o["lvKeys"] == "E4,E3,E2,E1,E0,,abandoned"
