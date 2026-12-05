# -*- coding: utf-8 -*-
"""
12_tests/unit/test_w2_location_conclusion_doc.py - W2 定位结论文档持久化钉死（A1/A2）

工单 W2（定位问题最终结论·三源一致铁证）：20_docs/定位问题最终结论.md 此前仅
实现侧人工 grep 验收（A1/A2），无持久化测试面。本文件按
12_tests/unit/test_w2_deploy_release_packaging.py 的「文档钉死」先例补齐（同目
录已有部署 W2、frontend 另有地图 W2，均不同工单，本文件只管定位结论文档）：
- A1 文档存在、四节标题（工单结构 ①-④）与六关键词（ipLocation failed/三源/
  怡心街道/街道级/手机GPS/云端部署指引）、「三源一致」定义句语义面
  （①②④ 同一街道、③出口城市相容——防后续改写把相容关系改成第四定位源）
- A2 实测值逐字钉死（30.5109,104.0523 ±75m / 117.176.212.227=四川成都·
  中国移动 / https://192.168.171.5:10443），防走查结论被无声漂移
- 红线：完整高德 Key 不得落盘（仅前 6 后 4 位脱敏展示 192e82…13a1）
- 代码锚点与代码实况绑定：文档第四节引用的能力（config/map 服务端下发、
  /ipLocation failed/i 判定、2km 择优、③屏两态文案）必须在
  13_backend/app_v2.py / 14_miniapp/static/v2_map.js 中有对应实现串——
  防「文档还在、能力已删」的失配；不钉行号（v2_map 演进中，行号会漂移，
  实测 v2_map v17→v18 期间判定行 229→230 已漂过一次）
- 关联文档存在性：文档头「关联」三项不悬空

纯文本断言：零出网、零浏览器、零写盘。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "20_docs" / "定位问题最终结论.md"
MAP_JS = ROOT / "14_miniapp" / "static" / "v2_map.js"
APP_PY = ROOT / "13_backend" / "app_v2.py"


def _doc() -> str:
    return DOC.read_text(encoding="utf-8")


def test_a1_doc_exists_with_sections_and_keywords():
    src = _doc()
    assert DOC.is_file() and DOC.stat().st_size > 0, "20_docs/定位问题最终结论.md 应存在且非空"
    # 四节标题（对应工单四项；§五遗留与跟进为附加节，不强制）
    for head in ("## 一、实测证据表", "## 二、结论", "## 三、使用口径",
                 "## 四、高德定位增强说明"):
        assert head in src, f"应含节标题：{head}"
    # A1 六关键词（实现侧 grep -c 全部 ≥1，此处钉存在性）
    for kw in ("ipLocation failed", "三源", "怡心街道", "街道级", "手机GPS",
               "云端部署指引"):
        assert kw in src, f"应含关键词：{kw}"
    # 「三源一致」定义句语义面：①②④ 同街道、③ 出口城市相容
    assert "同一街道（双流区怡心街道）" in src, \
        "三源一致应明确表述为 ①②④ 指向同一街道（双流区怡心街道）"
    assert "相容" in src, "③公网 IP 归属地应表述为「相容」（城市级佐证，非第四定位源）"
    # 三条结论在位（链路正常 / 街道级物理上限 / 蓝点在地标=正常表现）
    assert "系统定位链路全部正常" in src, "结论 1（链路全部正常、无待修缺陷）应保留"
    assert "街道级精度是电脑网页定位的物理上限" in src, "结论 2（物理上限）应保留"
    assert "正常表现" in src, "结论 3（蓝点在地标=正常表现）应保留"


def test_a2_measured_values_pinned_verbatim():
    src = _doc()
    assert "30.5109,104.0523" in src, "①浏览器实测坐标应逐字钉死"
    assert "30.5109,104.0523 ±75m" in src, "①实测坐标应带 ±75m 精度标注"
    assert "117.176.212.227" in src, "③公网出口 IP 应逐字钉死"
    assert "四川成都" in src and "中国移动" in src, \
        "③IP 归属地结论（四川成都·中国移动）应保留"
    assert "Get ipLocation failed.Get geolocation success.Convert Success." in src, \
        "②高德实测消息原文应逐字保留（服务状态透明化的定论依据）"
    assert "https://192.168.171.5:10443" in src, \
        "野外手机 GPS 局域网 HTTPS 地址应钉死（手机定位 API 硬前提）"


def test_redline_key_masked_only():
    src = _doc()
    assert "192e82…13a1" in src, "Key 应以脱敏形态展示（前 6 后 4 位）"
    # 阈值取 {4,} 而非 {6,}：堵「前6后4误拼接」盲区——'192e8213a1'（省略号被删，
    # 10 位 hex）在 {6,} 下漏报（192e82 后仅剩 4 位 hex），{4,} 下正确命中；
    # 脱敏串 192e82 后是 '…'（非 hex）不误报（本会话 5 组正反向用例实测）
    assert not re.search(r"192e82[0-9a-fA-F]{4,}", src), \
        "红线：完整高德 Key 不得落盘（仅前 6 后 4 位脱敏展示）"


def test_code_anchors_match_reality():
    """文档第四节引用的代码能力必须真实在源码中（不钉行号，防 bump 漂移）。"""
    js = MAP_JS.read_text(encoding="utf-8")
    py = APP_PY.read_text(encoding="utf-8")
    # 能力①：Key 服务端下发、前端不落盘（config/map + 环境变量加载链）；
    # 后端路由前缀拆开注册（APIRouter prefix='/api/v2' + @router.get('/config/map')，
    # app_v2.py:91/95），故按注册形态逐段断言
    assert 'prefix="/api/v2"' in py and '@router.get("/config/map")' in py, \
        "后端应有 config/map 路由（prefix=/api/v2 + /config/map）"
    assert "AMAP_JS_KEY" in py and "AMAP_SECURITY_CODE" in py, \
        "后端应从环境变量加载高德 Key/安全码"
    assert "/api/v2/config/map" in js, "前端应经 config/map 取 Key（服务端下发）"
    # 能力②：双路并行择优，差 >2km 采高德
    assert "var LOC_CMP_DIFF_KM = 2;" in js, "择优阈值 2km 应存在（LOC_CMP_DIFF_KM）"
    # 能力③：服务状态透明化（message 判定 + 诊断透出）。
    # 【修订】原「③屏两态文案」（来源：高德服务已响应…→已回退浏览器定位 /
    # 来源：高德网络定位（WiFi/IP））经走查反馈 2026-10-04 删除——五要素长串
    # 占屏（v2_map.js showLocateDiag 注释：「整体删除……完整诊断转 console」）。
    # 透明化口径改为：amapIpFail/amapMsg 判定保留、随 meta 落 console.log 定位
    # 诊断；UI 保留简短回显 + 低精度纠偏指引。定论文档旧文案列同步废止。
    assert "/ipLocation failed/i" in js, "高德 IP 库失败判定应存在（amapIpFail）"
    assert "amapIpFail" in js and "amapMsg" in js, \
        "高德服务内部状态（IP库失败/原始消息）应随 meta 透出"

    assert "console.log('[定位诊断]'" in js, "完整定位诊断应转 console 排查用"
    assert "精度有限，请拖动图钉对准实际位置" in js, "低精度/回退态应保留纠偏指引（拖动图钉对准实际位置）"


def test_related_docs_exist():
    for rel in ("目标澄清-定位问题诊断与修复.md",
                "定位修复-高德服务状态透明化定论.md",
                "云端部署指引.md"):
        p = ROOT / "20_docs" / rel
        assert p.is_file() and p.stat().st_size > 0, f"关联文档应存在且非空：20_docs/{rel}"
