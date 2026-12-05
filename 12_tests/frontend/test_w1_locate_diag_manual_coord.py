# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w1_locate_diag_manual_coord.py - W1 ③定位诊断五要素 + 手动输入坐标（v2_map v19）

工单 W1（③定位诊断显示 + 手动输入坐标）+ 评审修复（W1#1/2/3/4/10/11/12/13）的
持久化断言面。定位以标识符锚点引用（不写行号，防 bump 漂移）：
- A1 定位诊断链：locate()（顶层 _fn2 锚 "function locate(ui) {"）发起即计时 t0、
  转换前留存原始 WGS84、ui.ok 第三参 meta {wgs,cost}；③屏 showLocateDiag
  （renderPointScreen 内 var showLocateDiag）五要素状态条——「已选位置（GCJ02）：
  X,Y（WGS84 原始：… ｜ 精度约X米 ｜ 耗时X.X秒 ｜ 设备未提供 GPS 时为网络估算）
  （可拖动地图微调）」+ ≤500m 时追加高发场景纠偏句（电脑网络定位可能偏差数十至
  数百米…手动路径指引，评审 W1#10），坐标统一 toFixed(6)，精度>500m 警告后缀保留，
  拖动回显仍走 showPicked；②屏与◎控件两参调用方签名兼容（第三参被忽略）、
  ②屏 v8「蓝点 = 浏览器定位」提示未动；诊断仅③屏有（②屏保持 v8 口径，D-A）
- A1 竞态守卫（评审 W1#1）：manualChosen 标志——ptUseCoord 置位、afterLocate
  开头检查（在途自动定位迟到不覆盖手动坐标）、btnLocate 主动重定位复位
- A2 手动输入：③屏 pt-form 默认折叠 details（class="pt-manual"）「高级：手动
  输入坐标」+ 接线（$('ptPaste')/$('ptUseCoord').onclick）；parseCoordPair
  （逗号/空格/中文标点拆分+严格数值+纬经度倒序容错，交换阈值=中国纬度上界 56，
  评审 W1#2/W1#3）与 wgs84ToGcj02 经 Node 子进程直跑纯函数单测——工单示例
  「30.5109,104.0523」可解析，WGS84 勾选时入库坐标=转换后 GCJ02
  （30.508401,104.054771 手算值钉死）
- A3 非法输入拒绝链：严格数值±90/±180 → wgs.outOfChina → 才允许 WGS84 转换与
  解锁（按序排列断言；非法路径 toast 后 return，不得触及 latlng 置值与 btnCreate
  解锁；成功状态条注明 WGS84→GCJ02 转换，评审 W1#13）
- A4 手动路径与 locate() 完全解耦（不走定位、不直接 POST），建点 POST {lat,lng}
  契约前后端双面结构锁定；HTTP 200 端到端属门禁 Playwright 面，本文件不判收
- A5 版本三处同步钉死：index.html v2_map?v=27 / SW ASSETS '/static/v2_map.js?v=29' /
  CACHE geohazard-v52（20261118 分支C 排版/触控地板，含注释链）。与 test_map_locate_toggle.py::test_b1_version_synced
  同面互为登记——同一静态串两处锁定，任一 bump 须两处同步，收敛合并需门禁 owner 确认

分工：与 test_w2_map_structure.py 的坐标系双向口径守卫（btnCreate.onclick 内无
wgs84ToGcj02、getCurrentPosition 全文件唯一）互补——本文件管 W1 新增的「手动路径
不走 locate」与五要素/手动输入细节面。

零浏览器、零出网、无 tmp 落盘（Node 纯函数经 env 传源码路径直跑，不污染 dist）。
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


def _fn2(src: str, header: str) -> str:
    """顶层函数体：函数头到首个『行首两空格 + }』（v2_map.js 顶层缩进口径）。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


def _fn4(src: str, header: str) -> str:
    """③屏内嵌闭包体：函数头到首个『行首四空格 + };』（renderPointScreen 内
    var fn = function () {…}; 与 $('id').onclick = function () {…}; 的缩进口径）。"""
    m = re.search(re.escape(header) + r".*?\n    \};", src, re.S)
    assert m, f"未找到闭包：{header}"
    return m.group(0)


def _run_node_last_line(script: str, **env_extra: str) -> str:
    assert NODE, "node 不可用"
    env = dict(os.environ, **env_extra)
    r = subprocess.run([NODE, "-e", script], env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       timeout=60, cwd=str(ROOT))
    assert r.returncode == 0, f"node 执行失败：{r.stderr[-800:]}"
    return r.stdout.strip().splitlines()[-1]


@pytest.fixture(scope="module")
def v2m() -> str:
    return _read("v2_map.js")


@pytest.fixture(scope="module")
def pt(v2m) -> str:
    """③屏 renderPointScreen 函数体（W1 三处改动全部落在其中）。"""
    return _fn2(v2m, "function renderPointScreen(main, pid) {")


# ====== A1 定位诊断链：locate() 留痕 + showLocateDiag 五要素 ======

def test_a1_locate_keeps_raw_wgs_and_passes_meta(v2m):
    """locate()：发起即计时、转换前留存原始 WGS84、ui.ok 第三参 meta {wgs,cost}
    （工单关键面：诊断数据在转换前取自 pos.coords，转换产物不得覆盖原始值）。"""
    loc = _fn2(v2m, "function locate(ui) {")
    assert "var t0 = Date.now();" in loc, "发起即计时（耗时五要素的数据源）"
    assert "var wgsRaw = { lat: c.latitude, lng: c.longitude };" in loc, \
        "转换前留存原始 WGS84"
    # 时序锁定：计时 → 取原始坐标 → 转 GCJ02 → 带 meta 交 ui.ok
    assert loc.index("var t0 = Date.now();") \
        < loc.index("getCurrentPosition") \
        < loc.index("var wgsRaw") \
        < loc.index("wgs.wgs84ToGcj02") \
        < loc.index("ui.ok("), "时序应为 计时→getCurrentPosition→留存WGS84→转换→ui.ok(meta)"
    assert "ui.ok(gcj, c.accuracy || 0, { wgs: wgsRaw, cost: (Date.now() - t0) / 1000 });" in loc, \
        "ui.ok 第三参 meta {wgs,cost}（前两参口径不变=旧调用方兼容）"


def test_a1_locate_diag_simplified(pt):
    """2026-10-04 用户走查：五要素长串占屏删除。定位成功回显只留一行简短口径，
    完整诊断（WGS84/来源/高德内部消息）转 console；新增反向地名正向核对。"""
    # 长串及其附属文案应整体移除（用户原话：看着奇怪得很，还占空间，不要）
    assert "LOC_SOURCE_NOTE" not in pt, "来源口径长文案应已移除（不占界面）"
    assert "WGS84 原始：" not in pt, "WGS84 原始要素应移出界面"
    assert "高德服务已响应，但其IP定位库在本网络不可用" not in pt, "回退长文案应移出界面"
    assert "电脑网络定位可能偏差数十至数百米" not in pt, "长纠偏指引应移除"
    assert "请拖动微调或展开「高级：手动输入坐标」" not in pt, "旧指引应移除"
    # 简短回显：一行坐标 + 精度差提示（>300m）+ 可拖动微调
    diag = _fn4(pt, "var showLocateDiag = function (gcj, acc, meta) {")
    assert "'已定位：' + gcj.lat.toFixed(6) + ',' + gcj.lng.toFixed(6)" in diag
    assert "accM > 300 ? '（精度有限，请拖动图钉对准实际位置）' : ''" in diag
    assert "'（可拖动微调）'" in diag
    # 完整诊断转 console（开发排查用，不占界面）
    assert "console.log('[定位诊断]'" in diag
    # 反向地名正向核对（新能力：用户一眼核对定位准不准）
    assert "reverseGeocode(gcj)" in diag
    assert "📍 附近：" in pt
    assert "AMap.Geocoder" in pt
    full = (ROOT / "14_miniapp" / "static" / "v2_map.js").read_text(encoding="utf-8")
    assert "function reverseGeocode(gcj)" in full, "反向地名函数应在模块层定义"


def test_a1_after_locate_wiring_and_drag_echo_still_showpicked(pt):
    """定位成功接线：解锁+蓝点+平移+诊断五要素；用户随后拖动微调仍走 showPicked
    （不带 meta，不重复五要素口径）。"""
    al = _fn4(pt, "var afterLocate = function (gcj, acc, meta) {")
    assert "latlng = gcj;" in al
    assert "$('btnCreate').disabled = false;" in al
    assert "drawBlueDot(MAP.map, gcj, acc || 0)" in al
    assert "panTo([gcj.lat, gcj.lng])" in al
    assert "showLocateDiag(gcj, acc, meta);" in al, "ok 回调接入诊断五要素"
    # 竞态守卫（评审 W1#1）：守卫必须在 latlng 覆盖之前
    assert "if (manualChosen) return;" in al, "afterLocate 应有 manualChosen 竞态守卫"
    assert al.index("if (manualChosen) return;") < al.index("latlng = gcj;"), \
        "manualChosen 守卫必须在 latlng 覆盖/panTo/状态条之前"
    # 拖动回显仍走 showPicked（评审 W2 口径不回退）
    mv = re.search(r"MAP\.map\.on\('moveend', function \(\) \{.*?\}\);", pt, re.S)
    assert mv, "③屏应有 moveend 图钉微调接线"
    assert "showPicked(latlng)" in mv.group(0)
    sp = _fn4(pt, "var showPicked = function (c) {")
    assert "'已选位置：' + Number(c.lat).toFixed(6)" in sp
    assert "meta" not in sp, "拖动回显不带诊断 meta（五要素只在定位成功时出现）"


def test_a1_inflight_locate_cannot_override_manual_choice(v2m, pt):
    """评审 W1#1（medium·竞态）：③屏进场即自动定位（timeout 10s），手动选定后
    迟到的定位回调不得覆盖 latlng/平移/状态条；用户主动点「定位到当前位置」视为
    改用定位路径，manualChosen 复位。"""
    assert "var manualChosen = false;" in pt, "竞态标志应声明且初值 false"
    use = _fn4(pt, "$('ptUseCoord').onclick = function () {")
    assert "manualChosen = true;" in use, "手动选定应置位竞态标志"
    assert "manualChosen = true;" in use and \
        use.index("manualChosen = true;") > use.index("wgs.wgs84ToGcj02"), \
        "置位应在校验链通过、转换完成之后（非法路径不得置位）"
    al = _fn4(pt, "var afterLocate = function (gcj, acc, meta) {")
    assert "if (manualChosen) return;" in al
    # 主动重定位复位（单行接线，直接字符串断言）
    assert "$('btnLocate').onclick = function () { manualChosen = false; smartLocate(locUi()); };" in pt, \
        "用户主动点定位按钮应复位 manualChosen（重新采用定位路径）"


def test_a1_fail_state_offers_manual_path(v2m, pt):
    """评审 W1#11：③屏定位失败/被拒文案补「高级：手动输入坐标」替代路径指引 +
    失败态回显当前将以何值建点（latlng 保留且建点仍解锁，不能只显示错误）。
    locate() 顶层失败文案为②③共用，不得掺入手动指引（②屏无该入口）。"""
    denied = _fn4(pt, "denied: function () {")
    fail = _fn4(pt, "fail: function (msg) {")
    for blk in (denied, fail):
        assert "或展开「高级：手动输入坐标」直接建点" in blk, "失败态应给手动路径指引"
        assert "curCoordNote()" in blk, "失败态应回显当前将使用的坐标"
    assert "var curCoordNote = function () {" in pt and "'<br>当前将以 '" in pt
    loc = _fn2(v2m, "function locate(ui) {")
    assert "手动输入坐标" not in loc, "locate() 为②③共用，手动指引只加在③屏回调层"


def test_a1_two_param_callers_signature_compatible(v2m, pt):
    """②屏与◎控件 ui.ok 仍为两参签名（第三参 meta 被忽略=兼容）；②屏 v8
    「蓝点 = 浏览器定位」提示未动。"""
    bm = _fn2(v2m, "function buildMapExtras(map, state) {")
    m2 = _fn2(v2m, "function renderMapScreen(main, pid, focus) {")
    assert "ok: function (gcj, acc) {" in bm, "◎控件两参调用方签名未动"
    assert "ok: function (gcj, acc) {" in m2, "②屏 locUi 两参调用方签名未动"
    assert v2m.count("ok: function (gcj, acc) {") == 2, \
        "全文件应恰有 ◎控件+②屏两处两参 ok（③屏为 ok: afterLocate 三参）"
    assert "ok: afterLocate," in pt
    assert "蓝点 = 浏览器定位" in m2, "②屏 v8 提示文案未动"


# ====== A2 手动输入坐标：details 结构 + 纯函数数值 ======

def test_a2_manual_details_default_collapsed_structure(pt):
    """③屏 pt-form 默认折叠 details「高级：手动输入坐标」：无 open 属性、
    五个控件齐、WGS84 默认勾选（决策 D-B）、「使用此坐标」为 btn--soft 不新增
    第三个主按钮（W2#15 登记豁免口径：③已有 btnLocate+btnCreate 双主按钮）。"""
    dm = re.search(r'<details class="pt-manual".*?</details>', pt, re.S)
    assert dm, "③屏应含 pt-manual 折叠 details"
    blk = dm.group(0)
    assert not re.search(r"<details[^>]*\bopen\b", blk), "details 默认折叠（不得带 open 属性）"
    assert ">高级：手动输入坐标</summary>" in blk
    for i in ("ptLatIn", "ptLngIn", "ptPaste", "ptWgsChk", "ptUseCoord"):
        assert f'id="{i}"' in blk, f"手动输入 details 缺 #{i}"
    assert blk.count('inputmode="decimal"') == 2, "纬度/经度框均应为数字键盘"
    assert 'id="ptWgsChk" checked' in blk, "WGS84 默认勾选（手持 GPS/坐标来源多为 WGS84）"
    assert 'class="btn--soft" id="ptUseCoord"' in blk, "「使用此坐标」为软按钮"
    assert "btn--primary" not in blk, "③屏不新增第三个主按钮（W2#15 豁免口径）"
    assert "可粘贴「30.5109,104.0523」或「30.5109 104.0523」后点解析粘贴自动拆分" in blk, \
        "粘贴示例提示在位"


_PARSE_HARNESS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.env.GEA_MAP, 'utf8');
const m = src.match(/parseCoordPair = (function \(text\) \{[\s\S]*?\n    \});/);
if (!m) { console.error('parseCoordPair 未在 v2_map.js 中找到'); process.exit(2); }
const parseCoordPair = eval('(' + m[1] + ')');
const cases = JSON.parse(process.env.GEA_CASES);
console.log(JSON.stringify(cases.map((c) => parseCoordPair(c))));
"""


@pytest.mark.skipif(NODE is None, reason="本机无 node；拆分口径由源码结构断言锁定")
def test_a2_parse_coord_pair_node(v2m):
    """parseCoordPair 纯函数直跑（工单 A2）：逗号/空格/中文标点拆分、严格数值
    （'30.5109abc' 截断穿透应拒，评审 W1#3）、纬经度倒序容错（交换阈值=中国纬度
    上界 56，评审 W1#2：西部「87.6,43.8」类「经度,纬度」串也能交换）、非法返 null。"""
    ok = {"lat": 30.5109, "lng": 104.0523}
    cases = [
        ("30.5109,104.0523", ok),            # 工单示例：英文逗号
        ("30.5109 104.0523", ok),            # 空格
        ("30.5109，104.0523", ok),           # 中文逗号
        ("30.5109、104.0523", ok),           # 顿号
        ("30.5109;104.0523", ok),            # 英文分号
        ("30.5109；104.0523", ok),           # 中文分号
        ("  30.5109 ,  104.0523  ", ok),     # 前后空白+多分隔符
        ("104.0523,30.5109", ok),            # 纬经度倒序容错（首值>56 交换）
        ("104.0523，30.5109,", ok),          # 倒序+尾随分隔符（空段过滤）
        ("87.6,43.8", {"lat": 43.8, "lng": 87.6}),   # 中国西部「经度,纬度」（乌鲁木齐）：阈值 56 才能交换（评审 W1#2）
        ("-30.5,104.0523", {"lat": -30.5, "lng": 104.0523}),
        ("104.0523,-30.5", {"lat": -30.5, "lng": 104.0523}),   # 负纬度倒序
        ("30.5109", None),                   # 单值不拆
        ("1,2,3", None),                     # 三段不拆
        ("abc", None),                       # 非数值
        ("30.5109abc,104.0523", None),       # 尾随垃圾：parseFloat 截断不得穿透（评审 W1#3）
        ("30.5109,104.0523e3", None),        # 科学计数法拒（严格正则）
        ("30.5109,,", None),                 # 拆后仅剩一段
        ("", None),
    ]
    out_line = _run_node_last_line(
        _PARSE_HARNESS,
        GEA_MAP=str(STATIC / "v2_map.js"),
        GEA_CASES=json.dumps([c for c, _ in cases]),
    )
    got = json.loads(out_line)
    assert len(got) == len(cases)
    for (text, want), g in zip(cases, got):
        assert g == want, f"parseCoordPair({text!r}) 应为 {want}，实得 {g}"


_WGS_HARNESS = r"""
const fs = require('fs');
global.window = {};
eval(fs.readFileSync(process.env.GEA_WGS, 'utf8'));
var w = window.__ghzWgs84;
var g = w.wgs84ToGcj02(104.0523, 30.5109);   // 工单示例（成都，WGS84 勾选入库前转换）
console.log(JSON.stringify({
  lat6: g.lat.toFixed(6), lng6: g.lng.toFixed(6),
  oocIn: w.outOfChina(104.0523, 30.5109),
  oocOut: w.outOfChina(-105.0, 35.0),
  ambiguous: w.outOfChina(30, 85)   // 经纬互换落点（lat30,lng85 在境内、lat85,lng30 在境外）——outOfChina 直接判定口径
}));
"""


@pytest.mark.skipif(NODE is None, reason="本机无 node；转换口径由源码结构断言锁定")
def test_a2_wgs84_conversion_numeric_matches_hand_calc():
    """A2 数值口径：WGS84 勾选时入库坐标=wgs84ToGcj02 转换后 GCJ02，
    工单示例 30.508401,104.054771（手算值钉死）；outOfChina 境内 false/境外 true。"""
    o = json.loads(_run_node_last_line(_WGS_HARNESS, GEA_WGS=str(STATIC / "wgs84.js")))
    assert o["lat6"] == "30.508401" and o["lng6"] == "104.054771", \
        f"转换数值应与工单手算一致，实得 {o['lat6']},{o['lng6']}"
    assert o["oocIn"] is False and o["oocOut"] is True
    assert o["ambiguous"] is True, \
        "parseCoordPair 顺序启发式兜不住的双低值歧义串（85,30），须经 outOfChina 兜底拒绝"


def test_a2_paste_parse_wiring(pt):
    """「解析粘贴」：剪贴板优先；剪贴板不可用/解析失败时兜底解析纬度框直接
    Ctrl+V 的「纬度,经度」串（确定性路径，不依赖剪贴板权限）。"""
    paste = _fn4(pt, "$('ptPaste').onclick = function () {")
    assert "navigator.clipboard && navigator.clipboard.readText" in paste, "剪贴板能力存在才走 readText"
    assert "navigator.clipboard.readText().then(" in paste
    assert "toast('已解析填入纬度/经度')" in paste
    # 三条退路全落 splitFromLatField：then 内解析失败 / readText reject / 无剪贴板 API
    assert paste.count("splitFromLatField") == 3, "then 失败、catch、无 API 三条退路应齐"
    assert ".catch(splitFromLatField)" in paste
    assert "} else splitFromLatField();" in paste
    fb = _fn4(pt, "var splitFromLatField = function () {")
    assert "parseCoordPair($('ptLatIn').value)" in fb, "兜底解析纬度框里的整串"
    assert "toast('未解析到坐标：请粘贴「纬度,经度」，如 30.5109,104.0523')" in fb
    assert "fillManualInputs(pair)" in fb and "toast('已拆分填入纬度/经度')" in fb
    fi = _fn4(pt, "var fillManualInputs = function (pair) {")
    assert "$('ptLatIn').value = String(pair.lat);" in fi
    assert "$('ptLngIn').value = String(pair.lng);" in fi, "拆分结果应分别回填纬/经度框"


# ====== A3 非法输入拒绝链（非法输入 toast 不解锁）======

def test_a3_use_coord_guard_chain_order(pt):
    """「使用此坐标」校验链按序：严格数值±90/±180 → wgs.outOfChina → 勾选 WGS84 时
    wgs84ToGcj02 转换 → 置 latlng → 竞态标志置位 → 解锁 btnCreate → 蓝点/平移/状态条。
    非法路径 toast 后 return，不得触及 latlng 与解锁。"""
    use = _fn4(pt, "$('ptUseCoord').onclick = function () {")
    # 严格数值解析（评审 W1#3）：parseFloat 截断穿透不得过守卫
    assert "var lat = strictNum($('ptLatIn').value), lng = strictNum($('ptLngIn').value);" in use
    # 守卫一：非数值/超范围（文案带「解析粘贴」补救指引，评审 W1#12）
    assert "if (!isFinite(lat) || !isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) {" in use
    assert "toast('坐标不合法：请输入数值，纬度 -90~90、经度 -180~180；'" in use
    assert "'若粘贴了整串或经纬颠倒，点「解析粘贴」可自动拆分'); return;" in use
    # 守卫二：中国范围粗判复用 wgs84.js
    assert "if (wgs.outOfChina(lng, lat)) {" in use
    assert "toast('坐标在中国范围外，请核对是否把经度填进了纬度框'); return;" in use
    # 按序排列：两道守卫（含 return）都在解锁动作之前
    g1 = use.index("toast('坐标不合法")
    g2 = use.index("toast('坐标在中国范围外")
    wgs_chk = use.index("var asWgs = $('ptWgsChk').checked;")
    conv = use.index("var gcj = asWgs ? wgs.wgs84ToGcj02(lng, lat) : { lat: lat, lng: lng };")
    set_ll = use.index("latlng = { lat: +gcj.lat.toFixed(6), lng: +gcj.lng.toFixed(6) };")
    chosen = use.index("manualChosen = true;")
    unlock = use.index("$('btnCreate').disabled = false;")
    assert g1 < g2 < wgs_chk < conv < set_ll < chosen < unlock, \
        "校验链应为 数值范围→outOfChina→勾选判定→WGS84 转换→置 latlng→置竞态标志→解锁"
    assert use.count("return;") == 2, "仅两道守卫可提前返回（return 后不得再有解锁面）"
    # 解锁面：蓝点（精度 0 不出精度圈）+ 平移 + 状态条核对提醒
    assert "drawBlueDot(MAP.map, latlng, 0)" in use
    assert "panTo([latlng.lat, latlng.lng])" in use
    # 状态条：勾选 WGS84 时注明已转换（评审 W1#13，手持 GPS 原始读数对数口径自明）
    assert "statusUi.show('手动坐标：' + latlng.lat + ',' + latlng.lng" in use
    assert "(asWgs ? '（已按 WGS84 转换为 GCJ02）' : '')" in use
    assert "+ '（请核对卫星图上位置正确）'" in use
    assert "callApi(" not in use, "手动路径只置 latlng 解锁，不直接 POST（建点统一走 btnCreate）"


# ====== A4 手动路径与 locate 解耦、建点契约不变 ======

def test_a4_manual_path_independent_of_locate(v2m, pt):
    """手动输入路径完全不走定位：manual 接线段（parseCoordPair→ptUseCoord）内无
    locate/getCurrentPosition；全文件 getCurrentPosition 仍唯一（仅 locate 内）。"""
    i0 = pt.index("====== 手动输入坐标")
    i1 = pt.index("$('btnCreate').onclick = function () {")
    manual_lines = [l for l in pt[i0:i1].splitlines() if not l.lstrip().startswith("//")]
    manual = "\n".join(manual_lines)   # 剔除整行说明注释（注释含「不走 locate()」字样）
    assert "$('ptPaste').onclick" in manual and "$('ptUseCoord').onclick" in manual, \
        "manual 段应覆盖解析粘贴与使用此坐标的接线"
    assert "locate(" not in manual, "手动路径不得走 locate()（绕开浏览器定位源偏差）"
    assert "getCurrentPosition" not in manual
    assert v2m.count("getCurrentPosition") == 2, "定位入口恰两处：locate() WGS84转换链 + amapLocate 高德GCJ02直出"
    use = _fn4(pt, "$('ptUseCoord').onclick = function () {")
    assert "wgs84ToGcj02" in use and "latlng = { lat: +gcj.lat.toFixed(6)" in use, \
        "手动路径在校验链内置 GCJ02 latlng（解锁后的建点消费同一变量）"


def test_a4_create_point_post_contract_unchanged(pt):
    """手动路径解锁的建点走同一 btnCreate：POST /api/v2/projects/{pid}/points
    body {lat,lng} 口径不变（latlng 已是 GCJ02 免转换）；后端允许键/坐标范围
    校验未动（HTTP 200 端到端属门禁 Playwright 面）。"""
    create = _fn4(pt, "$('btnCreate').onclick = function () {")
    assert "var body = { lat: latlng.lat, lng: latlng.lng };" in create
    assert "callApi('/api/v2/projects/' + pid + '/points', {" in create
    assert "method: 'POST'" in create
    assert "wgs84ToGcj02" not in create, "建点 POST 不得二次转换（后端 gcj02 原值入库）"
    pr = (ROOT / "13_backend" / "point_routes.py").read_text(encoding="utf-8")
    assert '_payload_obj(payload, {"lat", "lng", "note_name"})' in pr, \
        "后端建点允许键 {lat,lng,note_name} 未动"
    assert 'lat = _coord(payload, "lat", _LAT_MIN, _LAT_MAX)' in pr
    assert 'lng = _coord(payload, "lng", _LNG_MIN, _LNG_MAX)' in pr


# ====== A5 版本三处同步钉死（v=25 / v39）======

def test_a5_version_pins_three_places():
    """index.html 挂载 v2_map?v=27、SW ASSETS 逐字同步、CACHE geohazard-v52 且
    注释链登记本次改动（与 test_map_locate_toggle.py::test_b1_version_synced
    同面登记，bump 须两处同步）。"""
    html = _read("index.html")
    sw = _read("geohazard-sw.js")
    # 20261118 分支C·断言翻转登记：styles v41→42 / CACHE v48→v49 为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    assert '<script src="/static/v2_map.js?v=29"></script>' in html, \
        "index.html 应挂载 v2_map v25（G1：导出所选 docx→xlsx+照片列）"
    assert "'/static/v2_map.js?v=29'" in sw, "SW ASSETS 应逐字同步 v2_map v27（20261118 分支B bump）"
    assert "const CACHE = 'geohazard-v52';" in sw, "CACHE 应为 v49（20261118 分支C·UX：顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 42→44）"
    assert "v35：⑧往返保留筛选+截断按total精判+结果列表失败重试+④加载失败中文映射" in sw, \
        "CACHE 注释链应登记 W2 删除/查询中心改动（注释链只前进不删旧）"
    assert "v39：" in sw and "xlsx 选择集" in sw, \
        "CACHE 注释链应登记本次 G1 改动（只前进不删旧）"
    iv = html.split("v2_map.js?")[1].split('"')[0]
    sv = sw.split("v2_map.js?")[1].split("'")[0]
    assert iv == sv == "v=29", "index 与 SW 的 v2_map 版本必须逐字一致且为 v=29（20261127 用户反馈：查询中心行信息层级 bump；断言翻转登记 v27→v28；防预缓存错位）"
