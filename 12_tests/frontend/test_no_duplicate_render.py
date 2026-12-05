# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_no_duplicate_render.py - 阶段1：重复渲染与重复内容问题（前端防重复测试）

测试方法：
- 使用 Playwright 驱动真实浏览器（本机 Chrome）+ 独立测试服务（uvicorn 10031）。
- 网络层 stub /analyze 响应（隔离真实模型 60-230s 调用与输出波动），
  被测对象是"前端渲染逻辑"本身（本阶段整改范围）；
  真实模型链路的冒烟验证由阶段冒烟脚本执行（不做 stub）。
- 图片由 PIL 生成临时 jpg 上传（真实文件读取路径）。

覆盖任务书阶段1新增测试要求：
1. 同一 task 只渲染一次（多次点击只提交一次）
2. 正常分析只显示一张造价卡
3. 自动重试后只显示一张造价卡
4. 重新识别后只显示最新造价卡
5. （历史记录功能已移除）
6. degraded_to_mock 与真实结果不同时显示
7. 多次点击开始识别不会重复提交
"""
from __future__ import annotations

import io
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# server_url / browser 公共 session fixture 定义于本目录 conftest.py

# 与前端 doAnalyze 请求结构一致的 stub 响应（含完整 cost_assessment，造价卡渲染所需字段）
STUB_OUTPUT = {
    "mode": "model_call",
    "model": "stub-model",
    "output": {
        "emergency_screening": {"level": "E2"},
        "hazard_type": {"primary": "崩塌/危岩/落石", "alternatives": ["不稳定斜坡"], "confidence": "中", "dominant_threat": "坡面危岩存在坠落风险"},
        "risk_assessment": {
            "exposure": {"level": "low", "rationale": "未见承灾体"},
            "overall_risk": {"level": "medium"},
            "hazard_likelihood": {"level": "high"},
        },
        "summary": "疑似危岩落石隐患。",
        "immediate_actions": ["设置警戒", "报告当地自然资源部门"],
        "prohibited_actions": ["不要攀爬", "不要自行清危"],
        "geological_conditions": [],
        "cause_chain": [],
        "observations_summary": "",
        "treatment_options": [],
        "cost_assessment": {
            "mode": "no_price",
            "readiness_level": "L0",
            "can_show_numeric_total": False,
            "preliminary_estimate": {"low": 30, "high": 60, "basis": "stub 暂估依据（测试隔离用）"},
            "normative_basis": [{"standard_number": "JTG 3820", "standard_name": "公路工程建设项目投资估算编制办法", "category": "造价依据"}],
            "region": "未知",
            "price_base_date": "",
            "currency": None,
            "cost_complexity": "中等",
            "main_cost_components": ["坡面清危", "主动防护网"],
            "key_cost_drivers": ["坡长坡高", "危岩分布"],
            "quantity_formulas": [],
            "cost_items": [],
            "cost_summary": {"low_total": None, "base_total": None, "high_total": None},
            "missing_for_pricing": ["地区单价"],
            "price_source": None,
            "quota_source": None,
        },
        "normative_references": [],
        "statutory_grade": "not_determinable_from_image",
    },
    "uncertainties": [],
    "data_requests": [],
    "retrieved": [],
}

STUB_OK = {"task_id": "stub-task-1", "status": "model_call", "mode": "model_call", "model": "stub-model",
           "output": STUB_OUTPUT["output"], "uncertainties": [], "data_requests": [], "retrieved": [], "created_at": ""}

STUB_OK2 = json.loads(json.dumps(STUB_OK))
STUB_OK2["output"] = dict(STUB_OK["output"])
STUB_OK2["output"]["cost_assessment"] = dict(STUB_OK["output"]["cost_assessment"])
STUB_OK2["output"]["cost_assessment"]["preliminary_estimate"] = {"low": 80, "high": 150, "basis": "stub 第二次结果（应替换第一次）"}

STUB_DEGRADED = {"task_id": "stub-task-2", "status": "model_call", "mode": "degraded_to_mock", "model": "mock",
                 "output": dict(STUB_OUTPUT["output"], _degraded_from="MiniMax", _degrade_reason="stub 降级测试"),
                 "uncertainties": [], "data_requests": [], "retrieved": [], "created_at": ""}

STUB_HISTORY = {"history": [
    {"id": "h1", "created_at": "2026-08-05T02:00:00", "image_count": 1, "emergency_level": "E2",
     "hazards": ["崩塌/危岩/落石"], "description": "stub 历史"},
]}

STUB_HISTORY_REC = {"id": "h1", "created_at": "2026-08-05T02:00:00", "image_count": 1,
                    "result": STUB_OK}


def _make_img(tmp_path: Path) -> str:
    from PIL import Image
    p = tmp_path / "test_photo.jpg"
    Image.new("RGB", (128, 128), (120, 110, 100)).save(p, "JPEG")
    return str(p)


class AnalyzeStub:
    """拦截 /analyze 的可编程 stub：记录调用次数，可配置返回/错误。"""

    def __init__(self, page):
        self.calls = 0
        self.responses = []
        self._page = page

    def install(self, handler):
        def route(route_, request):
            if request.url.endswith("/analyze"):
                self.calls += 1
                handler(route_)
            else:
                route_.continue_()
        self._page.route("**/analyze", route)


def _open(page, url):
    page.goto(url, wait_until="load", timeout=30000)
    page.wait_for_timeout(800)


def _upload_and_click(page, img_path, clicks=1):
    page.set_input_files("#file", img_path)
    page.wait_for_timeout(600)
    for _ in range(clicks):
        page.click("#start")
        page.wait_for_timeout(120)
    page.wait_for_selector(".res-first", timeout=15000)
    page.wait_for_timeout(400)


# ---------- 1. 正常分析只显示一张造价卡 ----------
def test_normal_analyze_shows_single_cost_card(server_url, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    stub = AnalyzeStub(page)
    stub.install(lambda r: r.fulfill(status=200, content_type="application/json",
                                     body=json.dumps(STUB_OK, ensure_ascii=False)))
    try:
        _open(page, server_url)
        _upload_and_click(page, _make_img(tmp_path))
        assert stub.calls == 1, f"应只提交 1 次 /analyze，实际 {stub.calls}"
        assert page.locator(".cost-card").count() == 1, "正常分析应只显示一张造价卡"
        assert page.locator(".cost-card__amount").count() == 1, "金额摘要应只出现一次"
    finally:
        page.close()


# ---------- 2. 自动重试后只显示一张造价卡 ----------
def test_retry_after_failure_single_cost_card(server_url, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    state_ = {"failed": False}
    stub = AnalyzeStub(page)

    def handler(route_):
        if not state_["failed"]:
            state_["failed"] = True
            route_.fulfill(status=500, content_type="application/json", body='{"detail":"stub 首次失败"}')
        else:
            route_.fulfill(status=200, content_type="application/json",
                           body=json.dumps(STUB_OK, ensure_ascii=False))
    stub.install(handler)
    try:
        _open(page, server_url)
        _upload_and_click(page, _make_img(tmp_path))
        assert stub.calls == 2, f"首败重试应共 2 次请求，实际 {stub.calls}"
        assert page.locator(".cost-card").count() == 1, "自动重试后仍应只显示一张造价卡"
    finally:
        page.close()


# ---------- 3. 重新识别后只显示最新造价卡 ----------
def test_reanalyze_shows_latest_single_cost_card(server_url, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    stub = AnalyzeStub(page)
    stub.install(lambda r: r.fulfill(status=200, content_type="application/json",
                                     body=json.dumps(STUB_OK, ensure_ascii=False)))
    try:
        _open(page, server_url)
        _upload_and_click(page, _make_img(tmp_path))
        assert page.locator(".cost-card").count() == 1

        # 第二次 stub 返回不同金额 → 重新识别
        stub2 = AnalyzeStub(page)
        stub2.install(lambda r: r.fulfill(status=200, content_type="application/json",
                                          body=json.dumps(STUB_OK2, ensure_ascii=False)))
        page.click("#btnRetry")
        page.wait_for_selector(".res-first", timeout=15000)
        page.wait_for_timeout(400)
        assert page.locator(".cost-card").count() == 1, "重新识别后应仍只有一张造价卡"
        amt = page.locator(".cost-card__amount").inner_text()
        assert "暂估约 80" in amt, "应显示最新（第二次）金额，实际: " + amt
        assert "暂估约 30" not in amt, "不应残留第一次金额"
    finally:
        page.close()


# ---------- 4. 历史记录恢复（已删除：历史功能移除，阶段12） ----------


# ---------- 5. degraded_to_mock 与真实结果不同时显示 ----------
def test_degraded_result_not_coexist(server_url, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    stub = AnalyzeStub(page)
    stub.install(lambda r: r.fulfill(status=200, content_type="application/json",
                                     body=json.dumps(STUB_DEGRADED, ensure_ascii=False)))
    try:
        _open(page, server_url)
        _upload_and_click(page, _make_img(tmp_path))
        assert page.locator(".err-box").count() == 1, "降级结果应显示醒目提示（仅一条）"
        assert page.locator(".cost-card").count() == 1, "降级结果也只渲染一张造价卡"
        assert page.locator(".err-box").inner_text().find("降级") >= 0, "提示应标注降级性质"
    finally:
        page.close()


# ---------- 6. 同一 task 只渲染一次（重复点击防抖） ----------
def test_double_click_submits_once(server_url, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    stub = AnalyzeStub(page)

    def slow_handler(route_):
        # 慢响应保持 state.analyzing = true，模拟真实模型 60-230s 场景
        time.sleep(2.0)
        route_.fulfill(status=200, content_type="application/json",
                       body=json.dumps(STUB_OK, ensure_ascii=False))
    stub.install(slow_handler)
    try:
        _open(page, server_url)
        page.set_input_files("#file", _make_img(tmp_path))
        page.wait_for_timeout(600)
        # 同步连续派发 3 次 click（不等待 actionability，全部落在 analyzing 期间），
        # 严格模拟"分析进行中连点"：应只提交 1 次
        page.evaluate("""() => {
          const b = document.getElementById('start');
          b.dispatchEvent(new MouseEvent('click', {bubbles: true}));
          b.dispatchEvent(new MouseEvent('click', {bubbles: true}));
          b.dispatchEvent(new MouseEvent('click', {bubbles: true}));
        }""")
        page.wait_for_selector(".res-first", timeout=15000)
        page.wait_for_timeout(400)
        assert stub.calls == 1, f"分析中连点应只提交 1 次 /analyze，实际 {stub.calls}"
        assert page.locator(".cost-card").count() == 1
    finally:
        page.close()


# ---------- 7. 事件监听器不重复绑定（重新识别后按钮仍单次触发） ----------
def test_no_duplicate_event_binding(server_url, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    stub = AnalyzeStub(page)
    stub.install(lambda r: r.fulfill(status=200, content_type="application/json",
                                     body=json.dumps(STUB_OK, ensure_ascii=False)))
    try:
        _open(page, server_url)
        _upload_and_click(page, _make_img(tmp_path))
        assert stub.calls == 1
        # 再次点击"重新识别"：若事件重复绑定会提交 2 次
        page.click("#btnRetry")
        page.wait_for_selector(".res-first", timeout=15000)
        page.wait_for_timeout(400)
        assert stub.calls == 2, f"重新识别应恰好再提交 1 次（共2次），实际 {stub.calls}"
        assert page.locator(".cost-card").count() == 1
    finally:
        page.close()
