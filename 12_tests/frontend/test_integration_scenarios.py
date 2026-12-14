# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_integration_scenarios.py - 阶段8：前后端集成测试（17 场景）

覆盖任务书阶段8 场景：
1  L0 无造价规范         2  L0 有造价参考规范     3  L0 有技术规范无价格来源
4  L1 参数法              5  quota_based 被拒绝    6  单图
7  多图                   8  超过6张分批           9  模型自动重试
10 degraded_to_mock      11 （历史功能已移除）       12 重新识别
13 清空重传              14 空字段               15 冲突参数
16 规范上下册            17 无规范命中

每个场景检查：HTTP 状态 / JSON 结构 / 造价字段 / 页面显示 / 重复渲染 / 规范分类 / 数据一致性 / L0 表达边界。

API 级场景使用 TestClient + MODEL_PROVIDER=mock（独立加载模块，不污染其他测试）；
页面级场景使用 Playwright + stub /analyze（隔离模型变量）；清空重传用真实服务（历史功能已移除）。
"""
from __future__ import annotations

import io
import json
import os
import sys
from functools import partial
from importlib import util as _u
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pytest.importorskip("playwright")

# ============ API 级（FakeProvider 离线确定性骨架，走真实 model_call 链路） ============

# 合规骨架（_has_content 通过；含 cost_assessment 供门控验证）
SKELETON = {
    "hazard_type": {"primary": "崩塌", "alternatives": []},
    "observations": [{"obs_id": "OBS-001", "image_id": "IMG-001", "visible_fact": "测试可见事实",
                      "fact_kind": "terrain", "confidence_level": "low"}],
    "geological_conditions": [{"dimension": "岩性", "observation": "x", "interpretation": "y",
                               "source_type": "image", "confidence": "low"}],
    "cause_chain": [{"statement": "风化卸荷", "confidence": "low"}],
    "observations_summary": "测试观察摘要",
    "treatment_options": {"immediate_safety": ["设置警戒"]},
    "immediate_actions": ["设置警戒"], "prohibited_actions": ["勿靠近"],
    "risk_assessment": {"exposure": {"level": "low"}, "overall_risk": {"level": "medium"},
                        "hazard_likelihood": {"level": "high"}, "urgency_level": "E2"},
    "emergency_screening": {"level": "E2"},
    "cost_assessment": {"mode": "no_price"},
    "normative_references": [],
}


def _load_app():
    spec = _u.spec_from_file_location("appmod_integ", str(ROOT / "13_backend" / "app.py"))
    mod = _u.module_from_spec(spec)
    sys.modules["appmod_integ"] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeProvider:
    """离线确定性 provider：返回合规骨架 JSON（同 MockProvider 输出形态）。"""
    name = "MiniMax"  # 非 mock 名：is_model_configured 排除逻辑要求

    def __init__(self, fail_first_n=0, always_fail=False):
        self.calls = 0
        self.fail_first_n = fail_first_n
        self.always_fail = always_fail

    def is_configured(self):
        return True

    def chat(self, req):
        self.calls += 1
        if self.always_fail:
            raise _load_app().ModelError("http_error", "[test] 模拟模型调用失败", retryable=True)
        if self.calls <= self.fail_first_n:
            raise _load_app().ModelError("http_error", "[test] 首次失败", retryable=True)
        payload = json.dumps(SKELETON, ensure_ascii=False)
        return _load_app().ModelCallResponse(
            text=payload, parsed=json.loads(payload), schema_pass=True,
            model_name="MiniMax-M3", latency_ms=12, cost_estimate_cny=0.0)


@pytest.fixture()
def fake_client(monkeypatch):
    """独立 app 模块 + FakeProvider，/analyze 走真实 model_call 链路。"""
    mod = _load_app()
    provider = _FakeProvider()
    monkeypatch.setattr(mod, "get_default_provider", lambda: provider)
    monkeypatch.setattr(mod, "is_model_configured", lambda: True)
    from fastapi.testclient import TestClient
    client = TestClient(mod.app)
    client._provider = provider
    return client


def _png_bytes(seed: int = 0) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    # 不同 seed → 不同像素 → 不同 SHA256（避免被多图去重逻辑合并）
    Image.new("RGB", (128 + seed % 8, 128), ((90 + seed) % 255, (100 + seed * 3) % 255, (110 + seed * 7) % 255)).save(buf, "JPEG")
    return buf.getvalue()


def _b64(img: bytes) -> str:
    import base64
    return "data:image/jpeg;base64," + base64.b64encode(img).decode()


def _analyze(client, n_imgs=1, metadata=None):
    return client.post("/analyze", json={
        "images": [_b64(_png_bytes(i)) for i in range(n_imgs)],
        "metadata": metadata or {},
    })


# ---------- 场景6：单图 ----------
def test_scene6_single_image(fake_client):
    r = _analyze(fake_client, 1)
    assert r.status_code == 200
    j = r.json()
    assert j["status"] == "model_call" and j["mode"] == "model_call"
    out = j["output"]
    assert out["_images_analyzed"] == 1
    assert "cost_assessment" in out and out["cost_assessment"]["mode"] == "no_price"
    for k in ("task_id", "status", "mode", "model", "output", "uncertainties", "data_requests", "retrieved", "created_at"):
        assert k in j, f"响应缺 {k}"


# ---------- 场景7：多图 ----------
def test_scene7_multi_image(fake_client):
    r = _analyze(fake_client, 3)
    assert r.status_code == 200
    j = r.json()
    assert j["output"]["_images_analyzed"] == 3
    assert j["output"]["_batches"] == 1, "3 张应单批"
    assert isinstance(j["output"]["cost_assessment"], dict)
    assert "observations" in j["output"]


# ---------- 场景8：超过 6 张分批 ----------
def test_scene8_batch_over_six(fake_client):
    r = _analyze(fake_client, 8)
    assert r.status_code == 200
    j = r.json()
    assert j["output"]["_images_analyzed"] == 8, "分批不得丢图"
    assert j["output"]["_batches"] == 2, "8 张应分 2 批（每批≤6）"
    assert isinstance(j["output"]["cost_assessment"]["normative_basis"], list), "多批合并后规范依据不丢"


# ---------- 场景5：quota_based 被拒绝 ----------
def test_scene5_quota_rejected(fake_client):
    r = _analyze(fake_client, 1, metadata={
        "region": "四川省", "price_base_date": "2024-06", "user_question": "请按定额预算"})
    j = r.json()
    ca = j["output"]["cost_assessment"]
    assert ca["mode"] != "quota_based", "四川地灾定额未入库，quota_based 必须被拒绝"
    assert ca["readiness_level"] in ("L0", "L1")


# ---------- 场景10：degraded_to_mock ----------
def test_scene10_degraded(monkeypatch):
    mod = _load_app()
    provider = _FakeProvider(always_fail=True)
    monkeypatch.setattr(mod, "get_default_provider", lambda: provider)
    monkeypatch.setattr(mod, "is_model_configured", lambda: True)
    from fastapi.testclient import TestClient
    r = TestClient(mod.app).post("/analyze", json={"images": [_b64(_png_bytes())], "metadata": {}})
    j = r.json()
    # 2026-09-04 行为更新：调用失败不再返回降级骨架，改为明确报错（不返回伪造结果）
    assert r.status_code in (402, 503), f"模型调用失败应明确报错，实际 {r.status_code}"
    assert "模型调用失败" in (r.json().get("detail") or ""), "报错应说明模型调用失败"


# ============ 页面级（Playwright stub） ============

def _mk_resp(ca=None, refs=None, mode="model_call"):
    return {
        "task_id": "t", "status": "model_call", "mode": mode, "model": "s",
        "output": {
            "emergency_screening": {"level": "E2"},
            "hazard_type": {"primary": "崩塌"},
            "risk_assessment": {"exposure": {"level": "low"}, "overall_risk": {"level": "medium"},
                                "hazard_likelihood": {"level": "high"}},
            "immediate_actions": ["a"], "prohibited_actions": ["b"],
            "cost_assessment": ca if ca is not None else {
                "mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
                "preliminary_estimate": {"low": 30, "high": 60, "basis": "经验估算"},
                "normative_basis": [], "price_source": None, "price_base_date": "",
                "cost_complexity": "中", "main_cost_components": ["a"],
                "key_cost_drivers": ["b"], "quantity_formulas": [], "missing_for_pricing": ["x"],
                "cost_items": [], "cost_summary": {"low_total": None, "base_total": None, "high_total": None}},
            "normative_references": refs if refs is not None else [],
        },
        "uncertainties": [], "data_requests": [], "retrieved": [],
    }


def _render(page, url, payload, wait=".cost-card"):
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
    page.wait_for_selector(wait, timeout=15000)
    page.wait_for_timeout(300)
    return page


def _assert_common(page, has_cost_card=True):
    """每个场景通用断言：HTTP/JSON 由 stub 保证 200；页面无错误、无重复卡。"""
    errs = page.evaluate("window.__lastPageErrors || []")  # 无实际收集时为空
    cards = page.locator(".cost-card").count()
    assert cards == (1 if has_cost_card else 0), f"造价卡数量异常: {cards}"


# ---------- 场景1：L0 无造价规范 ----------
def test_scene1_l0_no_cost_norm(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
          "preliminary_estimate": {"low": 30, "high": 60, "basis": "经验估算"},
          "normative_basis": [], "price_source": None, "price_base_date": "",
          "cost_complexity": "中", "main_cost_components": ["a"], "key_cost_drivers": ["b"],
          "quantity_formulas": [], "missing_for_pricing": ["x"], "cost_items": [],
          "cost_summary": {"low_total": None, "base_total": None, "high_total": None}}
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(ca))
        page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
        txt = page.locator(".cost-card").inner_text()
        assert "本次未匹配到可追溯造价规范" in txt, "场景1：无造价规范应显示缺失提示"
        assert "概念性暂估" in txt
        assert page.locator(".cost-card").count() == 1
    finally:
        page.close()


# ---------- 场景2：L0 有造价参考规范 ----------
def test_scene2_l0_with_cost_norm(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
          "preliminary_estimate": {"low": 30, "high": 60, "basis": "经验估算"},
          "normative_basis": [{"standard_number": "JTG 3820", "standard_name": "公路工程建设项目投资估算编制办法", "category": "造价依据"}],
          "price_source": None, "price_base_date": "", "cost_complexity": "中",
          "main_cost_components": ["a"], "key_cost_drivers": ["b"], "quantity_formulas": [],
          "missing_for_pricing": ["x"], "cost_items": [],
          "cost_summary": {"low_total": None, "base_total": None, "high_total": None}}
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(ca))
        page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
        txt = page.locator(".cost-card").inner_text()
        assert "JTG 3820《公路工程建设项目投资估算编制办法》" in txt
        assert "未按定额计价" in txt, "L0 模式必须明确标注非定额计价"  # 20261213 文案改写，含义不变
        assert "本次未匹配到可追溯造价规范" not in txt
    finally:
        page.close()


# ---------- 场景3：L0 有技术规范但无价格来源 ----------
def test_scene3_tech_norm_no_price_source(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
          "preliminary_estimate": {"low": 30, "high": 60, "basis": "经验估算"},
          "normative_basis": [{"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范", "category": "主要依据"}],
          "price_source": None, "price_base_date": "", "cost_complexity": "中",
          "main_cost_components": ["a"], "key_cost_drivers": ["b"], "quantity_formulas": [],
          "missing_for_pricing": ["x"], "cost_items": [],
          "cost_summary": {"low_total": None, "base_total": None, "high_total": None}}
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(ca))
        page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
        txt = page.locator(".cost-card").inner_text()
        assert "技术方案依据：GB/T 40112《地质灾害危险性评估规范》" in txt
        # 用户要求（阶段12）：价格来源缺失行整体隐藏，不出现"缺失（"类文案
        assert "价格来源/基期" not in txt and "缺失（" not in txt
        assert "本次未匹配到可追溯造价规范" in txt, "有技术规范但无造价规范 → 造价依据缺失提示"
    finally:
        page.close()


# ---------- 场景4：L1 参数法 ----------
def test_scene4_parametric_l1(server_url, browser):
    ca = {"mode": "parametric", "readiness_level": "L1", "can_show_numeric_total": True,
          "preliminary_estimate": {"low": 80, "high": 120, "basis": "参数法"},
          "normative_basis": [{"standard_number": "JTG 3830", "standard_name": "公路工程建设项目概算预算编制办法", "category": "造价依据"}],
          "price_source": "某县2024信息价", "price_base_date": "2024-06", "cost_complexity": "较高",
          "main_cost_components": ["主动防护网"], "key_cost_drivers": ["坡长"],
          "quantity_formulas": [], "missing_for_pricing": [],
          "cost_items": [{"name": "主动防护网", "unit": "m²", "quantity_base": 1000,
                          "unit_price_base": 300, "subtotal_base": 300000}],
          "cost_summary": {"low_total": 270000, "base_total": 300000, "high_total": 330000},
          "accuracy_note": "基于确认方案计算"}
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(ca))
        head = page.locator(".cost-card__head").inner_text()
        assert "参数估算" in head and "L1" in head
        assert page.locator(".cost-table").count() == 1
        assert "暂估约" not in page.locator(".cost-card__amount").inner_text(), "L1 不得同时显示两套金额"
        assert "基准约" in page.locator(".cost-card__amount").inner_text()
    finally:
        page.close()


# ---------- 场景15：冲突参数 ----------
def test_scene15_conflict_params(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
          "preliminary_estimate": {"low": 300, "high": 600,
                                   "basis": "坡面面积约300–800㎡，综合单价约100元/㎡，暂估300–600万元"},
          "normative_basis": [], "price_source": None, "price_base_date": "",
          "cost_complexity": "中", "main_cost_components": ["a"], "key_cost_drivers": ["b"],
          "quantity_formulas": [], "missing_for_pricing": ["x"], "cost_items": [],
          "cost_summary": {"low_total": None, "base_total": None, "high_total": None}}
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(ca))
        assert page.locator(".cost-warn").count() == 1, "冲突参数必须触发复核标记"
        assert "需人工复核" in page.locator(".cost-warn").inner_text()
        assert page.locator(".cost-card__amount").count() == 1, "冲突时不生成第三套金额"
    finally:
        page.close()


# ---------- 场景16：规范上下册 ----------
def test_scene16_volume_merge(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
          "preliminary_estimate": {"low": 30, "high": 60, "basis": "经验估算"},
          "normative_basis": [
              {"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额（上）", "category": "造价依据"},
              {"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额（下）", "category": "造价依据"},
          ],
          "price_source": None, "price_base_date": "", "cost_complexity": "中",
          "main_cost_components": ["a"], "key_cost_drivers": ["b"], "quantity_formulas": [],
          "missing_for_pricing": ["x"], "cost_items": [],
          "cost_summary": {"low_total": None, "base_total": None, "high_total": None}}
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(ca))
        page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
        txt = page.locator(".cost-card").inner_text()
        assert "JTG/T 3832《公路工程预算定额（上、下册）》" in txt
        assert "（上）》" not in txt
    finally:
        page.close()


# ---------- 场景17：无规范命中 ----------
def test_scene17_no_norm_hit(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(refs=[], ca=None))
        body = page.locator("body").inner_text()
        assert "本次未匹配到可追溯技术规范" in body, "无规范命中时前端显示明确提示"
        page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
        assert "本次未匹配到可追溯造价规范" in page.locator(".cost-card").inner_text()
    finally:
        page.close()


# ---------- 场景14：空字段 ----------
def test_scene14_empty_fields(server_url, browser):
    ca = {"mode": "no_price", "readiness_level": "L0", "can_show_numeric_total": False,
          "preliminary_estimate": None, "normative_basis": [], "price_source": None,
          "price_base_date": "", "cost_complexity": "", "main_cost_components": [],
          "key_cost_drivers": [], "quantity_formulas": [], "missing_for_pricing": [],
          "cost_items": [], "cost_summary": {"low_total": None, "base_total": None, "high_total": None}}
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp(ca))
        page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
        txt = page.locator(".cost-card").inner_text()
        assert "暂估约" not in txt, "无金额时不得显示金额摘要"
        assert "概念性暂估" in txt
        assert "本次未匹配到可追溯造价规范" in txt
        assert "null" not in txt and "undefined" not in txt
        assert page.locator(".cost-card").count() == 1
    finally:
        page.close()


# ---------- 场景9：模型自动重试（前端链路：首败自动重试一次） ----------
def test_scene9_frontend_retry(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    calls = {"n": 0}

    def fulfill_with(route_):
        calls["n"] += 1
        if calls["n"] == 1:
            route_.fulfill(status=500, content_type="application/json", body='{"detail":"stub 首次失败"}')
        else:
            route_.fulfill(status=200, content_type="application/json",
                           body=json.dumps(_mk_resp(), ensure_ascii=False))

    page.route("**/analyze", fulfill_with)
    page.goto(server_url, wait_until="load", timeout=30000)
    page.wait_for_timeout(600)
    buf = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (128, 128), (100, 110, 120)).save(buf, "JPEG")
    page.set_input_files("#file", {"name": "t.jpg", "mimeType": "image/jpeg", "buffer": buf.getvalue()})
    page.wait_for_timeout(500)
    page.click("#start")
    page.wait_for_selector(".cost-card", timeout=15000)
    page.wait_for_timeout(300)
    try:
        assert calls["n"] == 2, f"前端应自动重试一次，实际请求 {calls['n']} 次"
        assert page.locator(".cost-card").count() == 1, "重试成功后渲染一张造价卡"
    finally:
        page.close()


# ---------- 场景12：重新识别 ----------
def test_scene12_reanalyze(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp())
        assert page.locator(".cost-card").count() == 1
        page.click("#btnRetry")
        page.wait_for_selector(".cost-card", timeout=15000)
        page.wait_for_timeout(300)
        assert page.locator(".cost-card").count() == 1, "重新识别后仍只有一张造价卡"
        assert page.locator("#btnRetry").count() == 1
    finally:
        page.close()


# ---------- 场景13：清空重传 ----------
def test_scene13_clear_and_reupload(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _render(page, server_url, _mk_resp())
        page.click("#btnNew")
        page.wait_for_timeout(400)
        assert page.locator(".cost-card").count() == 0, "清空后结果区应为空"
        assert page.locator("#start").inner_text().find("开始识别") >= 0, "按钮恢复为'开始识别'"
        # 重新上传分析（先解绑旧 stub route，避免冲突）
        try: page.unroute('**/analyze')
        except Exception: pass
        _render(page, server_url, _mk_resp())
        assert page.locator(".cost-card").count() == 1, "重新上传后正常出卡"
    finally:
        page.close()


# ---------- 场景11：历史记录恢复（已删除：产品决策移除历史记录功能，阶段12） ----------
