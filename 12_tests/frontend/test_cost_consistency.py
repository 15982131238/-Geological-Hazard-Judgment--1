# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_cost_consistency.py - 阶段3：造价参数与金额一致性校验

测试方法：Playwright 真实浏览器（本机 Chrome）+ 独立测试服务 10031。
- 纯函数（parseNumRange/numToWan/validateCostConsistency）在页面真实 JS 环境
  通过 window.__geoCostConsistency 测试钩子调用（真实执行，非 Python 复刻）。
- 页面渲染标记：stub /analyze 返回 一致/冲突 响应 → 检查"需人工复核"标记。

覆盖任务书阶段3测试要求：
面积范围前后一致 / 单价范围前后一致 / 金额范围前后一致 / 冲突参数触发复核 /
不生成第三套数字 / low≤high / low≤base≤high / 空参数不参与错误计算 /
万元、元、平方米单位换算正确 / 波浪号、短横线、中文单位解析不造成错误。
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pytest.importorskip("playwright")


@pytest.fixture()
def hook(server_url, browser):
    """打开页面并返回可直接调用纯函数的钩子对象。"""
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(server_url, wait_until="load", timeout=30000)
    page.wait_for_timeout(600)
    yield {
        "page": page,
        "call": lambda fn, arg=None: page.evaluate(
            "([fn, arg]) => window.__geoCostConsistency[fn](arg)",
            [fn, arg]),
        "close": page.close,
    }


# ---------- 1. 区间解析：波浪号/短横线/中文连字符/单值 ----------
def test_parse_num_range_variants(hook):
    assert hook["call"]("parseNumRange", "30~60") == {"low": 30, "high": 60}
    assert hook["call"]("parseNumRange", "30-60") == {"low": 30, "high": 60}
    assert hook["call"]("parseNumRange", "30－60") == {"low": 30, "high": 60}
    assert hook["call"]("parseNumRange", "30至60") == {"low": 30, "high": 60}
    assert hook["call"]("parseNumRange", "45") == {"low": 45, "high": 45}
    assert hook["call"]("parseNumRange", None) is None
    assert hook["call"]("parseNumRange", "") is None
    assert hook["call"]("parseNumRange", "约30-60万") == {"low": 30, "high": 60}


# ---------- 2. 单位换算：万元/元/无单位 ----------
def test_num_to_wan_units(hook):
    assert hook["call"]("numToWan", "30万元") == 30
    assert hook["call"]("numToWan", "30万") == 30
    assert hook["call"]("numToWan", "300000元") == 30
    assert hook["call"]("numToWan", 45) == 45
    assert hook["call"]("numToWan", None) is None
    assert hook["call"]("numToWan", "abc") is None


# ---------- 3. 金额范围一致（low ≤ high）----------
def test_low_le_high_consistent(hook):
    ca = {"mode": "no_price", "preliminary_estimate": {"low": 30, "high": 60, "basis": "面积约300–800㎡，单价约300–500元/㎡"}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is True, v["reasons"]


# ---------- 4. low > high 触发复核 ----------
def test_low_gt_high_conflict(hook):
    ca = {"mode": "no_price", "preliminary_estimate": {"low": 80, "high": 60, "basis": "x"}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is False
    assert any("低值大于高值" in r for r in v["reasons"])


# ---------- 5. parametric low≤base≤high 冲突触发复核 ----------
def test_parametric_summary_order_conflict(hook):
    ca = {"mode": "parametric", "preliminary_estimate": {"low": 30, "high": 60, "basis": "x"},
          "cost_summary": {"low_total": 300, "base_total": 200, "high_total": 350}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is False
    assert any("低值≤基准≤高值" in r for r in v["reasons"])


# ---------- 6. 同一次结果出现多套面积参数 → 复核 ----------
def test_multiple_area_params_conflict(hook):
    ca = {"mode": "no_price",
          "preliminary_estimate": {"low": 30, "high": 60,
                                   "basis": "面积约300–800㎡，另按面积约1200–1500㎡估算"}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is False
    assert any("多套不一致区间" in r for r in v["reasons"])


# ---------- 7. 面积×单价 与 金额数量级不一致 → 复核 ----------
def test_area_price_amount_magnitude_conflict(hook):
    # 面积300–800㎡ × 单价100元/㎡ = 3–8万；金额写 300–600万 → 偏差>10倍
    ca = {"mode": "no_price",
          "preliminary_estimate": {"low": 300, "high": 600,
                                   "basis": "坡面面积约300–800㎡，综合单价约100元/㎡，治理暂估300–600万元"}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is False
    assert any("数量级不一致" in r for r in v["reasons"])


# ---------- 8. 面积×单价 与 金额对应 → 一致（不误报） ----------
def test_area_price_amount_magnitude_ok(hook):
    # 面积300–800㎡ × 单价300–500元/㎡ = 9–40万；金额 15–50万 → 数量级对应
    ca = {"mode": "no_price",
          "preliminary_estimate": {"low": 15, "high": 50,
                                   "basis": "坡面面积约300–800㎡，综合单价约300–500元/㎡，暂估15–50万元"}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is True, v["reasons"]


# ---------- 9. 空参数不参与错误计算 ----------
def test_empty_params_no_false_positive(hook):
    ca = {"mode": "no_price", "preliminary_estimate": {"low": 30, "high": 60, "basis": "文字说明无结构化参数"}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is True, v["reasons"]
    assert hook["call"]("validateCostConsistency", {})["consistent"] is True
    assert hook["call"]("validateCostConsistency", None)["consistent"] is True


# ---------- 10. 不生成第三套数字（校验函数只返回原因，不产出新金额） ----------
def test_no_third_set_of_numbers(hook):
    ca = {"mode": "no_price", "preliminary_estimate": {"low": 80, "high": 60, "basis": "x"},
          "cost_summary": {"low_total": None, "base_total": None, "high_total": None}}
    v = hook["call"]("validateCostConsistency", ca)
    assert v["consistent"] is False
    keys = set(v.keys())
    assert keys == {"consistent", "reasons"}, "校验函数不得产出第三套数字"
    assert not any(isinstance(x, (int, float)) and x not in (True, False) for x in v["reasons"])


# ---------- 11. 页面渲染：冲突响应显示"需人工复核"标记 ----------
def _page_render(server_url, browser, ca_body):
    from playwright.sync_api import sync_playwright  # noqa
    page = browser.new_page(viewport={"width": 1440, "height": 900})

    def handler(route_):
        route_.fulfill(status=200, content_type="application/json",
                       body=json.dumps({"task_id": "t", "status": "model_call", "mode": "model_call",
                                        "model": "s", "output": {
                                            "emergency_screening": {"level": "E2"},
                                            "hazard_type": {"primary": "崩塌"},
                                            "risk_assessment": {"exposure": {"level": "low"},
                                                                 "overall_risk": {"level": "medium"},
                                                                 "hazard_likelihood": {"level": "high"}},
                                            "immediate_actions": ["a"], "prohibited_actions": ["b"],
                                            "cost_assessment": ca_body,
                                            "normative_references": [],
                                        }, "uncertainties": [], "data_requests": [], "retrieved": []},
                                       ensure_ascii=False))
    page.route("**/analyze", handler)
    page.goto(server_url, wait_until="load", timeout=30000)
    page.wait_for_timeout(600)
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (128, 128), (100, 110, 120)).save(buf, "JPEG")
    page.set_input_files("#file", {"name": "t.jpg", "mimeType": "image/jpeg", "buffer": buf.getvalue()})
    page.wait_for_timeout(500)
    page.click("#start")
    page.wait_for_selector(".cost-card", timeout=15000)
    page.wait_for_timeout(400)
    return page


def test_page_shows_review_flag_on_conflict(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0",
          "preliminary_estimate": {"low": 300, "high": 600,
                                   "basis": "坡面面积约300–800㎡，综合单价约100元/㎡，暂估300–600万元"},
          "normative_basis": [], "price_source": None, "price_base_date": "",
          "cost_complexity": "中", "main_cost_components": ["a"], "key_cost_drivers": ["b"],
          "quantity_formulas": [], "missing_for_pricing": ["x"]}
    page = _page_render(server_url, browser, ca)
    try:
        warn = page.locator(".cost-warn")
        assert warn.count() == 1, "冲突响应必须显示'需人工复核'标记"
        assert "需人工复核" in warn.inner_text()
        assert "数量级不一致" in warn.inner_text()
        # 金额仍显示结构化数据（不生成第三套），标记为追加提示
        assert page.locator(".cost-card__amount").count() == 1
    finally:
        page.close()


def test_page_no_flag_when_consistent(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0",
          "preliminary_estimate": {"low": 15, "high": 50,
                                   "basis": "坡面面积约300–800㎡，综合单价约300–500元/㎡，暂估15–50万元"},
          "normative_basis": [], "price_source": None, "price_base_date": "",
          "cost_complexity": "中", "main_cost_components": ["a"], "key_cost_drivers": ["b"],
          "quantity_formulas": [], "missing_for_pricing": ["x"]}
    page = _page_render(server_url, browser, ca)
    try:
        assert page.locator(".cost-warn").count() == 0, "一致响应不得显示复核标记"
        assert page.locator(".cost-card__amount").count() == 1
    finally:
        page.close()
