# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_map_amap_fallback.py - 高德网络定位回退（smartLocate）结构测试

背景：电脑浏览器为网络估算定位（可能错城市，走查实测定到成都），接入高德 JS API
网络定位（WiFi/IP）作为精度差/失败时的回退。Key 未配置时回退链
静默跳过、行为与旧版一致（零回归面）。

验收口径：结构断言（源码文本）+ 后端配置接口行为（e2e 另测）；
真实高德定位需配置 AMAP_JS_KEY 后人工验证。
"""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
STATIC = ROOT / "14_miniapp" / "static"


def _map_js() -> str:
    return (STATIC / "v2_map.js").read_text(encoding="utf-8")


def test_a1_smartlocate_exists_and_wired():
    src = _map_js()
    assert "function smartLocate(ui)" in src, "应有 smartLocate 包装函数"
    assert src.count("smartLocate(locUi())") >= 5, "②③所有定位调用点应改走 smartLocate（≥5 处）"
    assert "LOC_CMP_DIFF_KM = 2" in src, "择优距离阈值 2km 应可辨识"
    assert "_kmBetween" in src, "应有距离比较函数"
    assert "settled" in src, "应有并行结果收敛控制"
    assert "meta.src = 'amap'" in src or "src: 'amap'" in src, "高德来源应在 meta 中标注"


def test_b1_amap_loader_and_plugin():
    src = _map_js()
    assert "webapi.amap.com/maps" in src, "应按需加载高德 JS API"
    assert "AMap.Geolocation" in src, "应使用高德定位插件"
    assert "getCurrentPosition" in src, "应走高德定位接口（JS API 2.0 唯一接口，高德IP库）"
    assert "_AMapSecurityConfig" in src, "应支持安全密钥（securityJsCode）下发"


def test_c1_config_endpoint_wiring():
    src = _map_js()
    assert "/api/v2/config/map" in src, "应从后端配置接口取 Key（不写死在前端）"
    assert "r.enabled && r.key" in src, "未配置 Key 时应静默跳过（零回归）"


def test_d1_diag_source_distinguishable():
    """2026-10-04 用户走查：五要素长串删除，界面一行简短回显；诊断转 console。"""
    src = _map_js()
    assert "来源：高德网络定位" not in src, "长来源文案应已移除（不占界面）"
    assert "设备未提供 GPS 时为网络估算" not in src, "浏览器来源口径长文案应已移除"
    assert "console.log('[定位诊断]'" in src, "完整诊断转 console 排查"
    assert "reverseGeocode(gcj)" in src, "反向地名正向核对保留"


def test_f1_amap_service_status_transparency():
    """高德服务状态透出（走查定论 2026-10-04）+ 2026-10-04 二次走查（简短口径）：
    amapLocate 成功回调扩为 ok(gcj, acc, extra)，extra={amapIpFail, amapMsg, cost}
    （result.message 判定 /ipLocation failed/i、截 120 字、t0 起端到端计时）；smartLocate
    高德路径并入 meta；界面按用户要求只留一行简短回显，长诊断（WGS84/来源/回退说明）
    转 console 排查；新增反向地名（AMap.Geocoder）正向核对。"""
    src = _map_js()
    # A1：高德内部消息透出（源码断言）
    assert "var msg = (result && typeof result.message === 'string') ? result.message : '';" in src, \
        "应读取高德 getCurrentPosition 回调的 result.message（缺失安全兜底）"
    assert "{ amapIpFail: /ipLocation failed/i.test(msg), amapMsg: msg.slice(0, 120)," in src, \
        "extra 应含 amapIpFail（/ipLocation failed/i 判定）与 amapMsg（截 120 字）"
    assert "cost: (Date.now() - t0) / 1000 });" in src, \
        "amapLocate 应计时并在 extra 透出 cost（评审：高德态耗时不得恒显 '?秒'）"
    assert "var t0 = Date.now();   // 端到端计时（配置链+脚本加载+定位）：高德态诊断「耗时」要素（评审：旧版恒显 '?秒'）" in src, \
        "t0 应在 amapLocate 入口起算（含配置链/脚本加载，端到端口径）"
    assert "amapLocate(function (gcj, acc, extra) {" in src, "smartLocate 应以三参接高德成功回调"
    assert "am = { gcj: gcj, acc: acc, extra: extra || {} };" in src, "extra 应存入 am 供 finish 并入 meta"
    assert "{ src: 'amap', amapIpFail: !!extra.amapIpFail, amapMsg: extra.amapMsg || '' }" in src, \
        "高德成功路径 meta 应为 {src:'amap', amapIpFail, amapMsg}"
    assert "if (extra.cost != null) m.cost = extra.cost;" in src, \
        "amMeta 应把 cost 并入高德 meta（诊断耗时要素数据源）"
    # A2（二次走查）：界面简短口径 + 完整诊断转 console + 反向地名核对
    assert "'已定位：' + gcj.lat.toFixed(6) + ',' + gcj.lng.toFixed(6)" in src, \
        "应使用一行简短定位回显（长串已按用户要求删除）"
    assert "console.log('[定位诊断]'" in src, "完整诊断应转 console 排查"
    assert "reverseGeocode(gcj)" in src, "应触发反向地名正向核对"
    assert "WGS84 原始：" not in src and "来源：高德" not in src and "LOC_SOURCE_NOTE" not in src, \
        "长诊断文案不得回归界面"


def test_g1_unconfigured_key_skip_and_no_message_leak():
    """A4 未配置 Key 时行为不变（回退链跳过，无新文案）+ 高德内部消息不直出界面：
    - amapLocate 配置门失败（未配置 Key）即 skip，浏览器定位链照旧（零回归面）；
    - showLocateDiag 两态文案由 meta.src==='amap' 守卫在高德分支内，浏览器分支
      （LOC_SOURCE_NOTE）不触及新文案；
    - amapMsg 是诊断元数据，③屏文案为固定两态，高德内部消息原文不得直出界面。"""
    src = _map_js()
    assert "if (!cfg) { skip(); return null; }" in src, \
        "未配置 Key 时 amapLocate 应走 skip（回退链静默跳过，行为与旧版一致）"
    assert "r.enabled && r.key" in src, "配置门应判定 enabled+key 同真才启用高德链"
    assert "'已定位：'" in src, "③屏应使用一行简短定位回显"
    i0 = src.index("var showLocateDiag = function (gcj, acc, meta) {")
    i1 = src.index("var afterLocate = function", i0)
    assert "amapMsg" not in src[i0:i1], \
        "高德内部消息原文（amapMsg）不直出界面（仅 console 诊断）"


def test_e1_versions_synced():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    sw = (STATIC / "geohazard-sw.js").read_text(encoding="utf-8")
    assert 'v2_map.js?v=29' in html, "index 应挂载 v2_map v27（20261118 分支B·返工：首访无缓存 fitBounds 修复 bump；断言翻转登记：v26→v27 为本轮有意契约变更，上一轮 v26 为 DOM 审计清零 bump（标记 44px/标签收敛/#mapProjName 夹断+title/zoom 44/attribution ≥32/电子卫星 36/#btnLocateMe 44/.map-op 44））"
    assert "'/static/v2_map.js?v=29'" in sw, "SW ASSETS 应同步 v26（20261118 分支B bump）"
    assert "geohazard-v53" in sw, "CACHE 应为 v49（20261118 分支C：排版/触控地板 bump（顶栏副标题 ≥12px+侧导航 44px）；断言翻转登记：v48→v49 为本轮有意契约变更，上一轮 v48 为分支B 首访 fitBounds+ghz-off 修复 bump）"
