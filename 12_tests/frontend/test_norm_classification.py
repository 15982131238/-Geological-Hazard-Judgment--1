# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_norm_classification.py - 阶段5：规范分类、去重和引用完整性

1. 上下册归并：JTG/T 3832（上）+（下）→ 一条《…》（上、下册）
2. 技术方案依据只含"主要依据"（交叉参考不混入）
3. 交叉参考独立分组且标记
4. 不固定截断为两个（>2 个造价规范全部显示）
5. 同一规范去重
6. unknown 状态不显示为"现行"
7. 无效页码不显示（无"第-页"）
8. 不泄露路径/chunk_id
9. 非公路项目 JTG 规范标记为交叉参考
10. 缺价格来源时明确提示
11. 不出现双括号 / 页面无 null、undefined、unknown
"""
from __future__ import annotations

import io
import json
from functools import partial

import pytest

pytest.importorskip("playwright")

NORM_CA = {
    "mode": "no_price",
    "readiness_level": "L0",
    "can_show_numeric_total": False,
    "preliminary_estimate": {"low": 30, "high": 60, "basis": "经验估算"},
    "normative_basis": [
        {"standard_number": "JTG 3820", "standard_name": "公路工程建设项目投资估算编制办法", "category": "造价依据"},
        {"standard_number": "JTG 3830", "standard_name": "公路工程建设项目概算预算编制办法", "category": "造价依据"},
        {"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额（上）", "category": "造价依据"},
        {"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额（下）", "category": "造价依据"},
        {"standard_number": "JTG/T 3831", "standard_name": "公路工程概算定额（上）", "category": "造价依据"},
        {"standard_number": "JTG/T 3831", "standard_name": "公路工程概算定额（下）", "category": "造价依据"},
        {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范", "category": "主要依据"},
        {"standard_number": "JTG 5120", "standard_name": "公路桥涵养护规范", "category": "交叉参考"},
        {"standard_number": "JGJ 79", "standard_name": "建筑地基处理技术规范", "category": "交叉参考"},
    ],
    "region": "未知", "price_base_date": "未知", "price_source": None,
    "cost_complexity": "中", "main_cost_components": ["a"], "key_cost_drivers": ["b"],
    "quantity_formulas": [], "missing_for_pricing": ["x"],
}

REFS = [
    {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范",
     "applicability": "主要依据", "source_relative_path": "可参考规范库/地灾/GB_T 40112.pdf",
     "chunk_id": "GB40112-CH3-评估程序", "page_number": "第 5 页", "status": "unknown",
     "excerpt": "片段", "confidence": "high"},
    {"standard_number": "JTG 5120", "standard_name": "公路桥涵养护规范",
     "applicability": "交叉参考", "source_relative_path": "可参考规范库/公路/JTG 5120.pdf",
     "chunk_id": "JTG5120-CH2", "page_number": "第 12 页", "status": "现行",
     "excerpt": "片段", "confidence": "medium"},
]


def _resp(ca=NORM_CA, refs=REFS):
    return {
        "task_id": "t", "status": "model_call", "mode": "model_call", "model": "s",
        "output": {
            "emergency_screening": {"level": "E2"},
            "hazard_type": {"primary": "崩塌"},
            "risk_assessment": {"exposure": {"level": "low"}, "overall_risk": {"level": "medium"},
                                "hazard_likelihood": {"level": "high"}},
            "immediate_actions": ["a"], "prohibited_actions": ["b"],
            "cost_assessment": ca, "normative_references": refs,
        },
        "uncertainties": [], "data_requests": [], "retrieved": [],
    }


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
    page.wait_for_selector(".cost-card", timeout=15000)
    page.wait_for_timeout(400)


@pytest.fixture()
def norm_page(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    _render(page, server_url, _resp())
    yield page
    page.close()


# ---------- 1. 上下册归并 ----------
def test_volume_merge_display(norm_page):
    norm_page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
    txt = norm_page.locator(".cost-card").inner_text()
    assert "JTG/T 3832《公路工程预算定额（上、下册）》" in txt, "3832 上下册应归并显示"
    assert "JTG/T 3831《公路工程概算定额（上、下册）》" in txt, "3831 上下册应归并显示"
    assert "（上）》" not in txt and "（下）》" not in txt, "不得残留单独上下册"


# ---------- 2. 技术方案依据只含主要依据 ----------
def test_tech_norms_only_major(norm_page):
    norm_page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
    txt = norm_page.locator(".cost-card").inner_text()
    tech_line = [l for l in txt.splitlines() if "技术方案依据" in l][0]
    assert "GB/T 40112" in tech_line
    assert "JTG 5120" not in tech_line, "交叉参考不得混入技术方案依据"
    assert "JGJ 79" not in tech_line


# ---------- 3. 交叉参考独立分组 ----------
def test_cross_norms_group(norm_page):
    norm_page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
    txt = norm_page.locator(".cost-card").inner_text()
    cross_line = [l for l in txt.splitlines() if "交叉参考" in l]
    assert cross_line, "应存在交叉参考分组"
    assert "JTG 5120" in cross_line[0] and "JGJ 79" in cross_line[0]


# ---------- 4. 不固定截断为两个 ----------
def test_no_fixed_truncation(norm_page):
    # 20261213：计价规范移入默认折叠的「参考的计价规范」区块（它本身又收在
    # 「查看详细依据」里，共两层折叠）。这里把两层都展开，再按列出的规范项数计数——
    # 每项各占一行，不再靠数同一行里的书名号。
    norm_page.evaluate("""() => {
        document.querySelector('.res-cost-more').open = true;
        document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; });
    }""")
    cost_items = norm_page.locator(".cost-basis .cost-detail__body > div").all_inner_texts()
    cost_items = [t for t in cost_items if "《" in t]   # 排除区块顶部的说明文字，只数规范名称
    joined = " ".join(cost_items)
    assert "JTG 3820" in joined and "JTG 3830" in joined
    assert "JTG/T 3832" in joined and "JTG/T 3831" in joined
    assert len(cost_items) == 4, f"6 条造价规范归并后应完整显示 4 项（不截断为 2），实际 {len(cost_items)} 项"


# ---------- 5. 规范来源区：不显示页码/状态/路径/chunk_id ----------
def test_no_page_status_path_leak(norm_page):
    txt = norm_page.locator("body").inner_text()
    assert "第 5 页" not in txt, "不得显示页码"
    assert "第 12 页" not in txt
    assert ".pdf" not in txt, "不得泄露本地路径"
    assert "GB40112-CH3" not in txt, "不得泄露 chunk_id"
    assert "JTG5120-CH2" not in txt
    assert "现行" not in txt, "状态不得显示（unknown 也不得显示为现行）"
    assert "第-页" not in txt


# ---------- 6. 规范来源区显示标准号《名称》+ 分类标签 ----------
def test_norm_refs_display(norm_page):
    body = norm_page.locator("body").inner_text()
    assert "GB/T 40112《地质灾害危险性评估规范》" in body
    assert "主要依据" in body, "分类标签应显示"
    assert "交叉参考" in body


# ---------- 7. 缺价格来源明确提示 ----------
def test_missing_price_source_hint(norm_page):
    """价格来源缺失时：不再显示"缺失（…未硬编码…）"类说明（用户要求，阶段12）。"""
    norm_page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
    txt = norm_page.locator(".cost-card").inner_text()
    assert "缺失（" not in txt
    assert "未硬编码" not in txt
    assert "未提供" not in txt


# ---------- 8. 双括号 / null / undefined / unknown 检查 ----------
def test_no_double_brackets_no_nullish(norm_page):
    norm_page.evaluate("""() => { document.querySelector('.res-cost-more').open = true; document.querySelectorAll('.res-cost-more details').forEach((d) => { d.open = true; }); }""")
    txt = norm_page.locator(".cost-card").inner_text()
    assert "《《" not in txt and "》》" not in txt
    assert "《" in txt and txt.count("《") == txt.count("》"), "书名号应成对"
    assert "null" not in txt and "undefined" not in txt and "unknown" not in txt


# ---------- 9. 纯函数：mergeVolumes（真实 JS 执行） ----------
def test_merge_volumes_function(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(server_url, wait_until="load", timeout=30000)
    page.wait_for_timeout(600)
    try:
        out = page.evaluate("window.__geoCostConsistency.mergeVolumes(["
                            "{standard_number:'JTG/T 3832',standard_name:'公路工程预算定额（上）',category:'造价依据'},"
                            "{standard_number:'JTG/T 3832',standard_name:'公路工程预算定额（下）',category:'造价依据'},"
                            "{standard_number:'GB/T 40112',standard_name:'地质灾害危险性评估规范',category:'主要依据'}])")
        names = [x["standard_name"] for x in out]
        assert "公路工程预算定额（上、下册）" in names, names
        assert len([n for n in names if "公路工程预算定额" in n]) == 1, "上下册应合并为 1 条"
        assert "地质灾害危险性评估规范" in names
    finally:
        page.close()
