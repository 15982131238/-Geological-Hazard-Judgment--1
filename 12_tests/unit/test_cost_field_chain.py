# -*- coding: utf-8 -*-
"""
12_tests/unit/test_cost_field_chain.py - 阶段2：造价字段与数据链路

验证造价字段从模型输出 → normalize → 多图merge → /analyze 响应 全链路不丢失：
1. 全部造价字段经过 _normalize_cost 不丢失
2. normative_basis 由 whole.normative_references 重建（不依赖 ca 自带）
3. normative_basis 经过多图 _merge_parsed 不丢失（合并去重）
4. no_price 模式仍保留有效参考依据
5. mock 骨架与真实输出字段路径一致（同一 normalize 链）
6. 空数组 / null 不引起异常且字段有默认
7. 不创造原响应中不存在的数据（缺失不生成金额）
8. 字段缺失时有明确状态（mode=no_price / readiness=L0 / price_source=None）
"""
from __future__ import annotations

import sys
from importlib import util as _u
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_app_spec = _u.spec_from_file_location("appmod_fc", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec)
sys.modules["appmod_fc"] = _app_mod
_app_spec.loader.exec_module(_app_mod)

_normalize_cost = _app_mod._normalize_cost
_merge_parsed = _app_mod._merge_parsed
_normalize_output = _app_mod._normalize_output

# 完整造价字段（_normalize_cost 输出的全部键）
COST_KEYS = {
    "mode", "readiness_level", "can_show_numeric_total", "preliminary_estimate",
    "normative_basis", "region", "price_base_date", "currency", "cost_complexity",
    "main_cost_components", "quantity_formulas", "key_cost_drivers", "cost_items",
    "cost_summary", "included_items", "excluded_items", "missing_for_pricing",
    "missing_information", "quantity_basis", "price_source", "quota_source",
    "accuracy_note", "human_review_status", "per_option_estimates"}


def _full_ca() -> dict:
    return {
        "mode": "parametric",
        "readiness_level": "L1",
        "preliminary_estimate": {"low": 100, "high": 200, "basis": "测试依据"},
        "region": "四川省某县",
        "price_base_date": "2024-06",
        "currency": "CNY",
        "cost_complexity": "较高",
        "main_cost_components": ["坡面清危", "主动防护网"],
        "quantity_formulas": ["A=L×H"],
        "key_cost_drivers": ["坡长", "坡高"],
        "cost_items": [
            {"name": "主动防护网", "unit": "m²", "quantity_base": 1000,
             "unit_price_base": 300, "subtotal_base": 300000},
        ],
        "cost_summary": {"low_total": 270000, "base_total": 300000, "high_total": 330000},
        "included_items": ["清理"],
        "excluded_items": ["征地"],
        "missing_for_pricing": ["精确面积"],
        "missing_information": ["精确面积"],
        "quantity_basis": "基于坡面尺寸估算",
        "price_source": "某县 2024 材料信息价",
        "quota_source": None,
        "accuracy_note": "测试说明",
        "human_review_status": "pending",
    }


def _whole_with_norms() -> dict:
    return {
        "normative_references": [
            {"standard_number": "JTG 3830", "standard_name": "公路工程建设项目概算预算编制办法",
             "source_relative_path": "x", "chunk_id": "c1", "page_number": "p1",
             "status": "现行", "excerpt": "e", "confidence": "high"},
            {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范",
             "source_relative_path": "x", "chunk_id": "c2", "page_number": "p2",
             "status": "现行", "excerpt": "e", "confidence": "high"},
            {"standard_number": "JTG 5120", "standard_name": "公路桥涵养护规范",
             "source_relative_path": "x", "chunk_id": "c3", "page_number": "p3",
             "status": "现行", "excerpt": "e", "confidence": "medium"},
        ],
        "metadata": {},
    }


# ---------- 1. 全部造价字段经过 normalize 不丢失 ----------
def test_normalize_cost_preserves_all_fields():
    ca = _full_ca()
    out = _normalize_cost(ca, _whole_with_norms())
    assert set(out.keys()) == COST_KEYS, f"缺失键: {COST_KEYS - set(out.keys())}"
    # 值保留
    assert out["preliminary_estimate"]["low"] == 100
    assert out["preliminary_estimate"]["high"] == 200
    assert out["preliminary_estimate"]["basis"] == "测试依据"
    assert out["main_cost_components"] == ["坡面清危", "主动防护网"]
    assert out["key_cost_drivers"] == ["坡长", "坡高"]
    assert out["quantity_formulas"] == ["A=L×H"]
    # 用户要求：不再输出需补充资料类清单 → 固定清空（per_option_estimates 为新增字段透传）
    assert out["missing_for_pricing"] == []
    assert out["missing_information"] == []
    assert isinstance(out["per_option_estimates"], list)
    assert out["cost_items"][0]["quantity_base"] == 1000
    assert out["region"] == "四川省某县"
    assert out["price_base_date"] == "2024-06"
    assert out["price_source"] == "某县 2024 材料信息价"


# ---------- 2. normative_basis 由 whole 重建（不依赖 ca 自带字段） ----------
def test_normative_basis_rebuilt_from_whole_references():
    ca = {"mode": "no_price", "preliminary_estimate": None}  # ca 内无 normative_basis
    out = _normalize_cost(ca, _whole_with_norms())
    nums = [b["standard_number"] for b in out["normative_basis"]]
    assert "JTG 3830" in nums, "造价规范应从 whole.normative_references 提取"
    assert "GB/T 40112" in nums
    assert "JTG 5120" in nums
    cats = {b["standard_number"]: b["category"] for b in out["normative_basis"]}
    assert cats["JTG 3830"] == "造价依据"
    assert cats["GB/T 40112"] == "主要依据"
    assert cats["JTG 5120"] == "交叉参考"


# ---------- 3. normative_basis 经过多图 merge 不丢失 ----------
def test_merge_preserves_normative_basis():
    p1 = {
        "observations": [{"obs_id": "O1"}],
        "hazard_type": {"primary": "崩塌"},
        "normative_references": [
            {"standard_number": "JTG 3830", "standard_name": "公路工程建设项目概算预算编制办法",
             "chunk_id": "c1"},
            {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范",
             "chunk_id": "c2"},
        ],
        "cost_assessment": {"mode": "no_price", "preliminary_estimate": None},
    }
    p2 = {
        "observations": [{"obs_id": "O2"}],
        "hazard_type": {"primary": "无法判断"},
        "normative_references": [
            {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范",
             "chunk_id": "c2"},  # 与 p1 重复
            {"standard_number": "JTG/T 3832", "standard_name": "公路工程预算定额（上）",
             "chunk_id": "c4"},
        ],
        "cost_assessment": {"mode": "no_price", "preliminary_estimate": None},
    }
    merged = _merge_parsed([p1, p2])
    out = _normalize_output(merged)
    ca = out["cost_assessment"]
    nums = {b["standard_number"] for b in ca["normative_basis"]}
    assert "JTG 3830" in nums, "第一批规范不丢"
    assert "GB/T 40112" in nums, "重复规范去重后仍保留"
    assert "JTG/T 3832" in nums, "第二批新增规范不丢"
    # 前端"技术方案依据/计价定额依据"分组所需字段完整
    for b in ca["normative_basis"]:
        assert "standard_number" in b and "standard_name" in b and "category" in b


# ---------- 4. no_price 模式仍保留有效参考依据 ----------
def test_no_price_keeps_valid_references():
    ca = {"mode": "no_price", "preliminary_estimate": None}
    out = _normalize_cost(ca, _whole_with_norms())
    assert out["mode"] == "no_price"
    assert out["readiness_level"] == "L0"
    assert out["normative_basis"], "no_price 模式必须保留可追溯规范依据（前端计价/定额依据行）"


# ---------- 5. mock 骨架与真实输出字段路径一致 ----------
def test_mock_skeleton_same_field_paths():
    mock_out = _app_mod._build_mock_skeleton_output()
    norm = _normalize_output(mock_out)
    ca = norm["cost_assessment"]
    assert set(ca.keys()) == COST_KEYS, f"mock 骨架造价字段与真实不一致: {COST_KEYS - set(ca.keys())}"
    # 前端读取的关键子路径
    assert ca["preliminary_estimate"] is None or "low" in ca["preliminary_estimate"]
    assert "mode" in ca and "readiness_level" in ca


# ---------- 6. 空数组 / null 不引起异常且字段有默认 ----------
def test_empty_null_no_crash():
    ca = None
    out = _normalize_cost(ca, {})
    assert out["mode"] == "no_price"
    assert out["readiness_level"] == "L0"
    assert isinstance(out["main_cost_components"], list)
    assert isinstance(out["key_cost_drivers"], list)
    assert out["cost_items"] == []
    assert out["preliminary_estimate"] is None

    ca = {"mode": None, "main_cost_components": "not-a-list", "key_cost_drivers": None,
          "missing_for_pricing": "str", "cost_items": "bad"}
    out = _normalize_cost(ca, {})
    assert isinstance(out["main_cost_components"], list)
    assert isinstance(out["key_cost_drivers"], list)
    assert out["missing_for_pricing"] == []
    assert out["cost_items"] == []


# ---------- 7. 不创造原响应中不存在的数据 ----------
def test_no_fabricated_numbers():
    ca = {"mode": "no_price", "preliminary_estimate": None}
    out = _normalize_cost(ca, {})
    assert out["preliminary_estimate"] is None, "缺失暂估时不得创造金额"
    assert out["cost_summary"] == {"low_total": None, "base_total": None, "high_total": None}
    assert out["can_show_numeric_total"] is False
    assert out["currency"] is None


# ---------- 8. 字段缺失时有明确状态 ----------
def test_missing_fields_have_clear_state():
    out = _normalize_cost({}, {})
    assert out["mode"] == "no_price", "无任何造价依据时不得升格 parametric"
    assert out["readiness_level"] == "L0"
    assert out["price_source"] is None, "缺失价格来源应显式 None（前端显示缺失提示）"
    assert out["quota_source"] is None
    assert out["can_show_numeric_total"] is False
    # 只有地区+基期+工程量+单价来源+明细齐全才允许 parametric（硬门槛）
    ca = _full_ca()
    out = _normalize_cost(ca, _whole_with_norms())
    assert out["mode"] == "parametric"
    assert out["readiness_level"] == "L1"
    assert out["can_show_numeric_total"] is True
    assert out["cost_summary"]["low_total"] <= out["cost_summary"]["base_total"] <= out["cost_summary"]["high_total"]
