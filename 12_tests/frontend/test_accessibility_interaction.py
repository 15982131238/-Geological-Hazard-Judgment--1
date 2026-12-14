# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_accessibility_interaction.py - 阶段7：折叠交互、响应式和可访问性

1. 键盘 Enter/Space 可操作折叠（原生 details）
2. 展开状态同步（open 属性切换正确 = aria 语义同步）
3. 焦点状态可见（focus-visible 样式存在）
4. 多次展开收起无异常
5. 重新分析后折叠交互仍有效
6. （历史功能已移除）
7. 触控区域（summary ≥40px、主按钮 ≥44px、删除按钮 ≥32px）
8. 长规范名称不撑破卡片（无横向溢出）
9. 状态不只依赖颜色（L0/L1/L2 文字标签存在）
10. 小屏幕无溢出
"""
from __future__ import annotations

import io
import json
from functools import partial

import pytest

pytest.importorskip("playwright")

CA = {
    "mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
    "preliminary_estimate": {"low": 30, "high": 60,
                             "basis": "按坡长约30–50m、坡高约10–15m经验估算。".ljust(200, "长")},
    "normative_basis": [
        {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范", "category": "主要依据"},
        {"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额（上、下册）", "category": "造价依据"},
        {"standard_number": "JTG 5120", "standard_name": "公路桥涵养护规范", "category": "交叉参考"},
    ],
    "price_source": None, "price_base_date": "", "cost_complexity": "中等",
    "main_cost_components": ["坡面清危与人工排险", "主动防护网及锚杆系统", "坡顶截排水沟与坡面排水沟"],
    "key_cost_drivers": ["坡高坡长与坡面面积", "施工进场条件"], "quantity_formulas": [],
    "missing_for_pricing": ["精确面积", "地区单价"], "cost_items": [],
    "cost_summary": {"low_total": None, "base_total": None, "high_total": None},
}

HIST = {"history": [{"id": "h1", "created_at": "2026-08-05T02:00:00", "image_count": 1,
                     "emergency_level": "E2", "hazards": ["崩塌"], "description": "历史"}]}
HIST_REC = {"id": "h1", "created_at": "2026-08-05T02:00:00", "image_count": 1,
            "result": {"task_id": "t", "status": "model_call", "mode": "model_call", "model": "s",
                       "output": {
                           "emergency_screening": {"level": "E2"}, "hazard_type": {"primary": "崩塌"},
                           "risk_assessment": {"exposure": {"level": "low"}, "overall_risk": {"level": "medium"},
                                               "hazard_likelihood": {"level": "high"}},
                           "immediate_actions": ["a"], "prohibited_actions": ["b"],
                           "cost_assessment": CA, "normative_references": [],
                       }, "uncertainties": [], "data_requests": [], "retrieved": []}}


def _resp():
    return {"task_id": "t", "status": "model_call", "mode": "model_call", "model": "s",
            "output": {
                "emergency_screening": {"level": "E2"}, "hazard_type": {"primary": "崩塌"},
                "risk_assessment": {"exposure": {"level": "low"}, "overall_risk": {"level": "medium"},
                                    "hazard_likelihood": {"level": "high"}},
                "immediate_actions": ["a"], "prohibited_actions": ["b"],
                "cost_assessment": CA, "normative_references": [],
            }, "uncertainties": [], "data_requests": [], "retrieved": []}


def _render(page, url, payload):
    def fulfill_with(payload_, route_):
        route_.fulfill(status=200, content_type="application/json", body=payload_)

    page.route("**/analyze", partial(fulfill_with, json.dumps(payload, ensure_ascii=False)))
    page.goto(url, wait_until="load", timeout=30000)
    page.wait_for_timeout(600)
    buf = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (128, 128), (100, 110, 120)).save(buf, "JPEG")
    page.set_input_files("#file", {"name": "t.jpg", "mimeType": "image/jpeg", "buffer": buf.getvalue()})
    page.wait_for_timeout(500)
    page.click("#start")
    page.wait_for_selector(".cost-card__head", timeout=15000)   # 等造价结果出来；细节默认折叠，不能等折叠区内的元素可见
    page.wait_for_timeout(300)


@pytest.fixture()
def a11y_page(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    _render(page, server_url, _resp())
    yield page
    page.close()


# ---------- 1. 键盘 Enter/Space 操作折叠 ----------
def test_keyboard_toggle(a11y_page):
    a11y_page.evaluate("document.querySelector('.res-cost-more').open = true")
    s = a11y_page.locator("details.cost-detail summary").first
    s.focus()
    open_state = lambda: a11y_page.evaluate("document.querySelector('details.cost-detail').open")
    assert open_state() is False
    a11y_page.keyboard.press("Enter")
    assert open_state() is True, "Enter 应展开"
    a11y_page.keyboard.press("Space")
    assert open_state() is False, "Space 应折叠"


# ---------- 2. 多次展开收起无异常 ----------
def test_repeated_toggle_stable(a11y_page):
    a11y_page.evaluate("document.querySelector('.res-cost-more').open = true")
    s = a11y_page.locator("details.cost-detail summary").first
    s.focus()
    states = []
    for _ in range(6):
        a11y_page.keyboard.press("Enter")
        states.append(a11y_page.evaluate("document.querySelector('details.cost-detail').open"))
    assert states == [True, False, True, False, True, False], "6 次切换应交替且无异常"


# ---------- 3. 焦点可达 + focus-visible 样式规则存在 ----------
# 注：JS programmatic focus() 不触发 :focus-visible（浏览器规范），
# 可聚焦性与键盘操作（Enter/Space 切换）已由用例 1/2 覆盖；
# 此处验证：summary 可获得焦点 + 页面存在 focus-visible 样式规则（视觉焦点指示）
def test_focus_visible_style(a11y_page):
    a11y_page.evaluate("document.querySelector('.res-cost-more').open = true")
    s = a11y_page.locator("details.cost-detail summary").first
    s.focus()
    info = a11y_page.evaluate("""() => {
      const s = document.querySelector('details.cost-detail summary');
      let hasRule = false;
      try {
        for (const sh of document.styleSheets) {
          for (const r of sh.cssRules) {
            if (r.selectorText && r.selectorText.includes('focus-visible')) { hasRule = true; break; }
          }
          if (hasRule) break;
        }
      } catch (e) {}
      return { focused: document.activeElement === s, hasRule };
    }""")
    assert info["focused"], "summary 应可获得焦点"
    assert info["hasRule"], "应存在 :focus-visible 样式规则（视觉焦点指示）"


# ---------- 4. 触控区域尺寸 ----------
def test_touch_target_sizes(a11y_page):
    dims = a11y_page.evaluate("""() => {
      const sum = document.querySelector('details.cost-detail summary').getBoundingClientRect();
      const start = document.querySelector('#start');
      const rm = document.querySelector('.thumb__rm');
      const rmR = rm ? rm.getBoundingClientRect() : null;
      return {sumH: Math.round(sum.height),
              startDisplay: start ? getComputedStyle(start).display : 'absent',
              rmS: rmR ? Math.round(rmR.width) : 0};
    }""")
    assert dims["sumH"] >= 40, f"折叠头触控高度 {dims['sumH']} 不足 40px"
    # 识别完成后顶部"开始识别"按钮隐藏（结果页底部已有"重新识别/清空并重新上传"）
    assert dims["startDisplay"] == "none", f"识别完成后顶部按钮应隐藏，实际 display={dims['startDisplay']}"
    assert dims["rmS"] >= 32, f"删除按钮 {dims['rmS']} 不足 32px"


# ---------- 5. 重新分析后折叠交互仍有效 ----------
def test_interaction_survives_reanalyze(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    _render(page, server_url, _resp())
    try:
        page.click("#btnRetry")
        page.wait_for_selector(".cost-card__head", timeout=15000)   # 等造价结果出来；细节默认折叠，不能等折叠区内的元素可见
        page.wait_for_timeout(300)
        page.evaluate("document.querySelector('.res-cost-more').open = true")
        s = page.locator("details.cost-detail summary").first
        s.focus()
        page.keyboard.press("Enter")
        assert page.evaluate("document.querySelector('details.cost-detail').open") is True, "重新分析后 Enter 仍有效"
    finally:
        page.close()


# ---------- 6. 历史恢复（已删除：历史功能移除，阶段12） ----------


# ---------- 7. 状态不只依赖颜色（文字标签） ----------
def test_status_has_text_labels(a11y_page):
    # 20261213：「就绪度 L0 资料不足」改为通俗说法「估算依据：…」，写在卡片头部
    head = a11y_page.locator(".cost-card__head").inner_text()
    assert "估算依据" in head, "估算依据有文字说明"
    assert "仅凭照片估算" in head or "实测数据" in head or "勘察数据" in head,         "估算依据必须是用户能看懂的文字，而不是只有内部代号"
    # 「概念性暂估」现在写在金额下方的说明里，不再是一枚单独的标签
    assert "概念性暂估" in a11y_page.locator(".cost-card").inner_text(), "性质有文字说明"
    # 紧急徽章带文字（非纯色块）
    badge = a11y_page.locator(".badge").first.inner_text()
    assert badge.strip(), "紧急徽章必须有文字等级"


# ---------- 8. 长规范名称/长依据不撑破卡片（无横向溢出） ----------
def test_long_text_no_overflow(a11y_page):
    sw = a11y_page.evaluate("document.documentElement.scrollWidth")
    cw = a11y_page.evaluate("document.documentElement.clientWidth")
    assert sw <= cw + 1, f"长文本导致横向溢出 scrollWidth={sw} clientWidth={cw}"


# ---------- 9. 375 小屏长文本不溢出 ----------
def test_mobile_long_text_no_overflow(server_url, browser):
    page = browser.new_page(viewport={"width": 375, "height": 812})
    _render(page, server_url, _resp())
    try:
        sw = page.evaluate("document.documentElement.scrollWidth")
        cw = page.evaluate("document.documentElement.clientWidth")
        assert sw <= cw + 1, f"375 视口长文本溢出 scrollWidth={sw} clientWidth={cw}"
    finally:
        page.close()
