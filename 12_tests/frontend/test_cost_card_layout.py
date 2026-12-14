# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_cost_card_layout.py - 阶段6：造价卡信息结构与排版

1. 摘要区字段存在（金额/模式/就绪度/性质标签分层）
2. 金额显示正确且为第一视觉重点（.cost-card__amount）
3. 模式与就绪度分开显示（头部 + 摘要标签）
4. 详情默认折叠（估算思路 details 未 open）
5. 空模块不显示标题（无费用组成/影响因素/清单时不显示空标题）
6. 长规范名称换行（word-break）
7. 手机端无横向溢出（375/430 视口）
8. 页面无 null、undefined、unknown
9. DOM 中只存在一张造价卡
10. 费用组成/影响因素为标签列表（非整行顿号）
"""
from __future__ import annotations

import io
import json
from functools import partial

import pytest

pytest.importorskip("playwright")

CA_L0 = {
    "mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
    "preliminary_estimate": {"low": 30, "high": 60, "basis": "按坡面规模经验估算"},
    "normative_basis": [{"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额（上、下册）", "category": "造价依据"}],
    "price_source": None, "price_base_date": "", "cost_complexity": "中等",
    "main_cost_components": ["坡面清危", "主动防护网", "截排水系统"],
    "key_cost_drivers": ["坡长坡高", "危岩分布", "交通导改"],
    "quantity_formulas": ["主动防护网面积 S ≈ A × 1.1"],
    "missing_for_pricing": ["精确面积", "地区单价"],
    "cost_items": [], "cost_summary": {"low_total": None, "base_total": None, "high_total": None},
}

CA_EMPTY = {  # 空模块：无费用组成/影响因素/公式/缺失清单
    "mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
    "preliminary_estimate": {"low": 30, "high": 60, "basis": None},
    "normative_basis": [], "price_source": None, "price_base_date": "",
    "cost_complexity": "", "main_cost_components": [], "key_cost_drivers": [],
    "quantity_formulas": [], "missing_for_pricing": [],
    "cost_items": [], "cost_summary": {"low_total": None, "base_total": None, "high_total": None},
}

CA_PARAM = {  # parametric 完整样例
    "mode": "parametric", "readiness_level": "L1", "can_show_numeric_total": True,
    "preliminary_estimate": {"low": 80, "high": 120, "basis": "参数法估算"},
    "normative_basis": [{"standard_number": "JTG 3830", "standard_name": "公路工程建设项目概算预算编制办法", "category": "造价依据"}],
    "price_source": "某县2024信息价", "price_base_date": "2024-06", "cost_complexity": "较高",
    "main_cost_components": ["主动防护网"], "key_cost_drivers": ["坡长"],
    "quantity_formulas": [], "missing_for_pricing": [],
    "cost_items": [{"name": "主动防护网", "unit": "m²", "quantity_base": 1000, "unit_price_base": 300, "subtotal_base": 300000}],
    "cost_summary": {"low_total": 270000, "base_total": 300000, "high_total": 330000},
    "accuracy_note": "基于确认方案与单价来源计算",
}


def _resp(ca):
    return {"task_id": "t", "status": "model_call", "mode": "model_call", "model": "s",
            "output": {
                "emergency_screening": {"level": "E2"}, "hazard_type": {"primary": "崩塌"},
                "risk_assessment": {"exposure": {"level": "low"}, "overall_risk": {"level": "medium"},
                                    "hazard_likelihood": {"level": "high"}},
                "immediate_actions": ["a"], "prohibited_actions": ["b"],
                "cost_assessment": ca, "normative_references": [],
            }, "uncertainties": [], "data_requests": [], "retrieved": []}


def _render(browser, url, ca, width=1440, height=900):
    page = browser.new_page(viewport={"width": width, "height": height})

    def fulfill_with(payload_, route_):
        route_.fulfill(status=200, content_type="application/json", body=payload_)

    page.route("**/analyze", partial(fulfill_with, json.dumps(_resp(ca), ensure_ascii=False)))
    page.goto(url, wait_until="load", timeout=30000)
    page.wait_for_timeout(600)
    buf = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (128, 128), (100, 110, 120)).save(buf, "JPEG")
    page.set_input_files("#file", {"name": "t.jpg", "mimeType": "image/jpeg", "buffer": buf.getvalue()})
    page.wait_for_timeout(500)
    page.click("#start")
    page.wait_for_selector(".cost-card", timeout=15000)
    page.wait_for_timeout(400)
    return page


# ---------- 1. 摘要区：金额/标签分层 ----------
def test_summary_area_structure(server_url, browser):
    page = _render(browser, server_url, CA_L0)
    try:
        assert page.locator(".cost-card__amount").count() == 1
        amt = page.locator(".cost-card__amount").inner_text()
        assert "暂估约30–60万元" in amt.replace(" ", ""), "金额显示: " + amt
        # 20261213：原来重复的三个标签已合并——估算方式与估算依据写在头部，
        # 「概念性暂估」写在金额下方的说明里。检查同样的三项信息是否都在。
        head = page.locator(".cost-card__head").inner_text()
        assert "暂估（经验估算）" in head, "模式说明"
        assert "仅凭照片估算" in head, "估算依据（原「就绪度 L0 资料不足」的通俗说法）"
        assert "概念性暂估" in page.locator(".cost-card").inner_text(), "概念性暂估说明"
    finally:
        page.close()


# ---------- 2. 模式与就绪度在头部也分开显示 ----------
def test_mode_readiness_separated(server_url, browser):
    page = _render(browser, server_url, CA_L0)
    try:
        head = page.locator(".cost-card__head").inner_text()
        assert "暂估（经验估算）" in head
        assert "估算依据" in head and "仅凭照片估算" in head
    finally:
        page.close()


# ---------- 3. 详情默认折叠 ----------
def test_detail_collapsed_default(server_url, browser):
    page = _render(browser, server_url, CA_L0)
    try:
        # 造价细节收在默认折叠的「查看详细依据」里；其中「估算思路」是独立的折叠区块
        more = page.locator("details.res-cost-more")
        assert more.count() == 1 and more.get_attribute("open") is None, "详细依据默认折叠"
        d = page.locator("details.res-cost-more > summary")
        assert "查看详细依据" in d.first.inner_text(), "折叠标题应说明里面是什么"
    finally:
        page.close()


# ---------- 4. 费用组成/影响因素标签化 ----------
def test_components_drivers_as_tags(server_url, browser):
    page = _render(browser, server_url, CA_L0)
    try:
        page.evaluate("document.querySelector('.res-cost-more').open = true")
        chips = page.locator(".cost-chip").all_inner_texts()
        assert "坡面清危" in chips and "主动防护网" in chips and "截排水系统" in chips, "费用组成为标签"
        assert "坡长坡高" in chips and "交通导改" in chips, "影响因素为标签"
        assert page.locator(".cost-sec").count() >= 3, "应有小节标题（组成/因素/公式；补充资料节已按用户要求移除）"
    finally:
        page.close()


# ---------- 5. 空模块不显示标题 ----------
def test_empty_sections_hidden(server_url, browser):
    page = _render(browser, server_url, CA_EMPTY)
    try:
        txt = page.locator(".cost-card").inner_text()
        assert "主要费用组成" not in txt, "空费用组成不显示标题"
        assert "主要影响因素" not in txt
        assert "工程量估算公式" not in txt
        assert "需补充资料" not in txt
        assert "估算思路（暂估依据）" not in txt, "空 basis 不显示折叠块"
        assert "概念性暂估" in txt, "L0 应显示概念性暂估性质"
    finally:
        page.close()


# ---------- 6. 手机端无横向溢出（375/430） ----------
@pytest.mark.parametrize("w,h", [(375, 812), (430, 932)])
def test_no_horizontal_overflow_mobile(server_url, browser, w, h):
    page = _render(browser, server_url, CA_L0, width=w, height=h)
    try:
        sw = page.evaluate("document.documentElement.scrollWidth")
        cw = page.evaluate("document.documentElement.clientWidth")
        assert sw <= cw + 1, f"375/430 视口横向溢出: scrollWidth={sw} clientWidth={cw}"
    finally:
        page.close()


# ---------- 7. 桌面分辨率无溢出（1366/1440/1920） ----------
@pytest.mark.parametrize("w,h", [(1366, 768), (1440, 900), (1920, 1080)])
def test_no_horizontal_overflow_desktop(server_url, browser, w, h):
    page = _render(browser, server_url, CA_L0, width=w, height=h)
    try:
        sw = page.evaluate("document.documentElement.scrollWidth")
        cw = page.evaluate("document.documentElement.clientWidth")
        assert sw <= cw + 1, f"桌面视口横向溢出: scrollWidth={sw} clientWidth={cw}"
    finally:
        page.close()


# ---------- 8. 页面无 null/undefined/unknown，DOM 单卡 ----------
def test_no_nullish_single_card(server_url, browser):
    page = _render(browser, server_url, CA_L0)
    try:
        assert page.locator(".cost-card").count() == 1, "DOM 中只有一张造价卡"
        txt = page.locator(".cost-card").inner_text()
        assert "null" not in txt and "undefined" not in txt and "unknown" not in txt
    finally:
        page.close()


# ---------- 9. parametric：基准金额+明细表 ----------
def test_parametric_layout(server_url, browser):
    page = _render(browser, server_url, CA_PARAM)
    try:
        amt = page.locator(".cost-card__amount").inner_text()
        assert "基准约" in amt, "parametric 显示基准金额摘要"
        assert "暂估约" not in amt, "parametric 不得同时显示两套金额"
        assert page.locator(".cost-table").count() == 1, "明细表显示"
        assert page.locator(".cost-table").inner_text().find("主动防护网") >= 0
        assert "基于确认方案与单价来源计算" in page.locator(".cost-card").inner_text()
    finally:
        page.close()
