# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_l0_expression_boundary.py - 阶段4：L0 虚假精确度和表达边界

L0/no_price 模式必须：
1. 不显示"正式预算"（作为成功结论）/ 不显示"定额计价完成"
2. 无比例尺不声称实测面积；未核实参数带假设标记（cost-assume）
3. L0 金额标识为"概念性暂估，非正式预算"
4. 缺地区/基期不能进入 parametric；缺定额不能进入 quota_based
5. 提示文字不重复；不出现"暂估依据：暂估区间："
6. 不显示"未知/unknown"（P2 修复）
7. L0 不显示设计参数公式（锚杆长度/桩深/锚索吨位）（P5 修复）
8. 详细暂估依据默认折叠（details 未 open）
9. 页面无 undefined/null
"""
from __future__ import annotations

import io
import json

import pytest

pytest.importorskip("playwright")

# L0 样例：basis 含设计参数公式 + 价格来源/基期为"未知"（验证 P2/P5）
L0_CA = {
    "mode": "no_price",
    "readiness_level": "L0",
    "can_show_numeric_total": False,
    "preliminary_estimate": {
        "low": 30, "high": 60,
        "basis": "按坡长约30–50m、坡高约10–15m经验估算；"
                 "锚杆工程量 N = 锚杆排数 × 锚杆列数 × 单根长度；"
                 "综合单价约300–500元/㎡，暂估30–60万元，非正式预算。",
    },
    "normative_basis": [{"standard_number": "JTG 3820", "standard_name": "公路工程建设项目投资估算编制办法", "category": "造价依据"}],
    "region": "未知",
    "price_base_date": "未知",
    "price_source": None,
    "currency": None,
    "cost_complexity": "中等",
    "main_cost_components": ["坡面清危", "主动防护网", "截排水系统"],
    "key_cost_drivers": ["坡长坡高", "锚杆/锚索长度与吨位", "危岩分布"],
    "quantity_formulas": [
        "主动防护网面积 S ≈ A × 1.1（含搭接）",
        "锚杆工程量 N = 锚杆排数 × 锚杆列数 × 单根长度",
        "截排水沟长度 L_d = 坡顶长度 + 坡面分级长度",
    ],
    "cost_items": [],
    "cost_summary": {"low_total": None, "base_total": None, "high_total": None},
    "missing_for_pricing": ["精确面积", "地区单价"],
    "quantity_basis": None,
    "quota_source": None,
    "accuracy_note": "概念性暂估说明",
    "human_review_status": "pending",
}


def _resp_with(ca):
    return {
        "task_id": "t", "status": "model_call", "mode": "model_call", "model": "s",
        "output": {
            "emergency_screening": {"level": "E2"},
            "hazard_type": {"primary": "崩塌"},
            "risk_assessment": {"exposure": {"level": "low"}, "overall_risk": {"level": "medium"},
                                "hazard_likelihood": {"level": "high"}},
            "immediate_actions": ["a"], "prohibited_actions": ["b"],
            "cost_assessment": ca, "normative_references": [],
        },
        "uncertainties": [], "data_requests": [], "retrieved": [],
    }


def _render(page, url, payload):
    from functools import partial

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
    page.wait_for_selector(".cost-card", timeout=15000)
    page.wait_for_timeout(400)


@pytest.fixture()
def l0_page(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    _render(page, server_url, _resp_with(L0_CA))
    yield page
    page.close()


# ---------- 1. L0 不宣称正式预算 / 定额计价完成 ----------
def test_l0_no_formal_budget_claims(l0_page):
    txt = l0_page.locator(".cost-card").inner_text()
    assert "概念性暂估" in txt, "应明确标注概念性暂估性质"
    assert "定额计价完成" not in txt
    assert "正式估算成果" not in txt
    # 不得把 L0 结果标为正式预算：不出现"为正式预算"（"非正式预算"除外）
    assert "为正式预算" not in txt.replace("非正式预算", "")


# ---------- 2. L0 金额标识为概念性暂估 ----------
def test_l0_conceptual_estimate_wording(l0_page):
    txt = l0_page.locator(".cost-card").inner_text()
    assert "概念性暂估" in txt


# ---------- 3. 未核实参数带假设标记 ----------
def test_l0_assumption_flag(l0_page):
    txt = l0_page.locator(".cost-card").inner_text()
    assert "图片" not in txt, "造价卡不得出现『图片』字样"
    assert "用户" not in txt, "造价卡不得出现『用户』字样"
    assert "AI" not in txt, "造价卡不得出现『AI』字样"
    assert "概念性暂估" in txt, "仍需保留概念性暂估性质标签"


# ---------- 4. 详细暂估依据默认折叠 ----------
def test_l0_basis_collapsed_by_default(l0_page):
    d = l0_page.locator("details.cost-detail")
    assert d.count() == 1, "暂估依据应使用 details 折叠"
    assert d.first.get_attribute("open") is None, "默认必须折叠（无 open 属性）"
    assert "暂估依据" in d.first.locator("summary").inner_text()


# ---------- 5. P2：不显示"未知/unknown" ----------
def test_no_unknown_string(l0_page):
    txt = l0_page.locator(".cost-card").inner_text()
    assert "unknown" not in txt
    assert "未知" not in txt, "缺失值字符串'未知'不得作为显示内容"
    # 用户要求（阶段12）：价格来源缺失不再显示"缺失（…未提供…）"类说明，整行隐藏
    assert "缺失（" not in txt and "未提供" not in txt and "未硬编码" not in txt


# ---------- 6. P5：L0 不显示设计参数公式 ----------
def test_l0_no_design_param_formulas(l0_page):
    txt = l0_page.locator(".cost-card").inner_text()
    assert "锚杆工程量" not in txt, "L0 不得显示锚杆设计参数公式"
    assert "单根长度" not in txt
    assert "锚杆/锚索长度与吨位" not in txt, "L0 不得显示锚索长度吨位因素"
    # 非设计参数公式保留
    assert "主动防护网面积" in txt
    assert "截排水沟长度" in txt


# ---------- 7. 提示文字不重复 / 无"暂估依据：暂估区间：" ----------
def test_no_duplicated_hint_text(l0_page):
    txt = l0_page.locator(".cost-card").inner_text()
    assert "暂估依据：暂估区间：" not in txt
    assert "暂估依据" in txt.replace("暂估依据：暂估区间：", "")
    # 摘要行只出现一次
    assert l0_page.locator(".cost-card__amount").count() == 1


# ---------- 8. 缺地区/基期/定额 不能升级模式 ----------
def test_l0_cannot_upgrade_modes(server_url, browser):
    # 只有图片+暂估 → 页面必须显示"暂估（经验估算）"而非"参数估算/定额预算"
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    _render(page, server_url, _resp_with(L0_CA))
    try:
        head = page.locator(".cost-card__head").inner_text()
        assert "暂估（经验估算）" in head
        assert "参数估算" not in head.replace("暂估（经验估算）", "")
        assert "定额预算" not in head
    finally:
        page.close()


# ---------- 9. 页面无 undefined / null / NaN ----------
def test_no_undefined_null_nan(l0_page):
    txt = l0_page.locator(".cost-card").inner_text()
    assert "undefined" not in txt
    assert "null" not in txt
    assert "NaN" not in txt


# ---------- 10. 纯函数：缺失字符串识别 / 设计参数过滤（真实 JS 执行） ----------
def test_missing_str_and_design_filter_functions(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(server_url, wait_until="load", timeout=30000)
    page.wait_for_timeout(600)
    try:
        assert page.evaluate("window.__geoCostConsistency.isMissingStr('未知')") is True
        assert page.evaluate("window.__geoCostConsistency.isMissingStr('unknown')") is True
        assert page.evaluate("window.__geoCostConsistency.isMissingStr('None')") is True
        assert page.evaluate("window.__geoCostConsistency.isMissingStr('')") is True
        assert page.evaluate("window.__geoCostConsistency.isMissingStr('2024-06')") is False
        assert page.evaluate("window.__geoCostConsistency.isMissingStr(null)") is True
        f = page.evaluate("window.__geoCostConsistency.filterDesignParams(['锚杆工程量 N = 锚杆排数 × 锚杆列数 × 单根长度'])")
        assert f == [], f"设计参数公式应被过滤，实际 {f}"
        f2 = page.evaluate("window.__geoCostConsistency.filterDesignParams(['主动防护网面积 S ≈ A × 1.1'])")
        assert f2 == ["主动防护网面积 S ≈ A × 1.1"], "非设计参数公式应保留"
    finally:
        page.close()
