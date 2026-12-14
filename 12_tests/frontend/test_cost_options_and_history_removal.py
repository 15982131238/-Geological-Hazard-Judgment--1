# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_cost_options_and_history_removal.py - 阶段12验收

用户四项要求：
① A/B/C 三治理方案各自造价范围（分方案表格渲染）
② "需补充资料/缺失（…未提供…）"类清单与说明不再出现
③ 主要费用组成按方案分组排版
④ 历史记录功能移除（无按钮/抽屉/请求）
"""
from __future__ import annotations

import io
import json
from functools import partial

import pytest

pytest.importorskip("playwright")


def _ca(**over):
    ca = {
        "mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
        "preliminary_estimate": {"low": 15, "high": 300, "basis": "分方案估算：A清危+被动网；B主动网+截排水；C锚索框架"},
        "per_option_estimates": [
            {"key": "A", "label": "应急", "low": 15, "high": 30},
            {"key": "B", "label": "常规", "low": 40, "high": 80},
            {"key": "C", "label": "加强", "low": 150, "high": 300},
        ],
        "normative_basis": [{"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额", "category": "造价依据"}],
        "price_source": None, "price_base_date": "",
        "cost_complexity": "中等",
        "main_cost_components": [
            "坡面清危与外运（约500~1500m3，方案A）",
            "坡脚被动防护网（约200~400m，方案A）",
            "坡面主动防护网（约8000~12000m2，方案B）",
            "截排水沟（约800~1200m，方案B）",
            "锚索框架（约20~40孔，方案C）",
            "勘查与设计费（约占总造价8~12%，公共费用）",
        ],
        "key_cost_drivers": ["治理方案选择", "坡面防护面积"],
        "quantity_formulas": ["坡面面积≈坡长400m×坡高25m≈10000m2"],
        "missing_for_pricing": ["地区单价", "审定工程量清单"],
        "cost_items": [], "cost_summary": {"low_total": None, "base_total": None, "high_total": None},
    }
    ca.update(over)
    return ca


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


# ---------- ① 分方案造价范围表格 ----------
def test_per_option_table_renders(server_url, browser):
    page = _render(browser, server_url, _ca())
    try:
        assert page.locator(".cost-opt__table").count() == 1, "应有分方案造价表"
        txt = page.locator(".cost-opt__table").inner_text()
        for kw in ("方案A（应急）", "方案B（常规）", "方案C（加强）", "15", "30", "40", "80", "150", "300"):
            assert kw in txt, f"分方案表缺：{kw}"
    finally:
        page.close()


def test_per_option_absent_no_table(server_url, browser):
    page = _render(browser, server_url, _ca(per_option_estimates=[]))
    try:
        assert page.locator(".cost-opt__table").count() == 0, "无分方案数据时不应渲染空表"
    finally:
        page.close()


# ---------- ② 缺失类清单/说明不出现 ----------
def test_missing_lists_never_shown(server_url, browser):
    page = _render(browser, server_url, _ca())  # 数据里故意带 missing_for_pricing 与空价格来源
    try:
        txt = page.locator(".cost-card").inner_text()
        assert "需补充资料" not in txt, "需补充资料清单不应出现"
        assert "缺失（" not in txt and "未提供" not in txt and "未硬编码" not in txt, "缺失说明文案不应出现"
        assert "价格来源/基期" not in txt, "价格来源缺失时整行隐藏"
    finally:
        page.close()


# ---------- ③ 费用组成按方案分组 ----------
def test_components_grouped_by_option(server_url, browser):
    page = _render(browser, server_url, _ca())
    try:
        page.evaluate("document.querySelector('.res-cost-more').open = true")
        names = page.locator(".cost-optgroup__name").all_inner_texts()
        for kw in ("方案A（应急）", "方案B（常规）", "方案C（加强）", "公共费用"):
            assert kw in names, f"费用组成分组缺：{kw}，实际={names}"
        chips = page.locator(".cost-optgroup .cost-chip").all_inner_texts()
        assert any("坡面清危与外运" in c for c in chips), "分组后条目应去掉方案后缀保留正文"
        assert not any("，方案A）" in c for c in chips), "分组后不应残留方案后缀"
    finally:
        page.close()


# ---------- ④ 历史记录功能移除 ----------
def test_history_ui_removed(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    posted = {"history": 0}
    page.on("request", lambda req: posted.__setitem__("history", posted["history"] + 1)
            if "/history" in req.url else None)

    def fulfill_with(payload_, route_):
        route_.fulfill(status=200, content_type="application/json", body=payload_)

    page.route("**/analyze", partial(fulfill_with, json.dumps(_resp(_ca()), ensure_ascii=False)))
    page.goto(server_url, wait_until="load", timeout=30000)
    page.wait_for_timeout(500)
    try:
        assert page.locator("#btnHistory").count() == 0, "历史按钮应移除"
        assert page.locator("#drawer").count() == 0 and page.locator(".drawer").count() == 0, "历史抽屉应移除"
        assert page.locator("#overlay").count() == 0, "遮罩应移除"
        # 完整分析流程后也不应有 /history 请求
        buf = io.BytesIO()
        from PIL import Image
        Image.new("RGB", (128, 128), (90, 120, 140)).save(buf, "JPEG")
        page.set_input_files("#file", {"name": "h.jpg", "mimeType": "image/jpeg", "buffer": buf.getvalue()})
        page.wait_for_timeout(400)
        page.click("#start")
        page.wait_for_selector(".cost-card", timeout=15000)
        page.wait_for_timeout(600)
        assert posted["history"] == 0, "分析完成后不应再发起 /history 请求"
    finally:
        page.close()
