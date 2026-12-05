"""
12_tests/unit/test_overhaul_v16.py - 本轮整改（v16）语义与数据链路测试

覆盖（后端可测部分）：
- 规范适用性分类（主要依据/交叉参考/造价依据）
- 公路规范默认交叉参考，不作地灾主要依据
- 技术规范不冒充造价定额
- normative_basis 经 normalize 不丢、经多图 merge 不丢
- no_price 仍显示 normative_basis
- quota_based 地方定额缺失时拒绝
- 规范去重（同标准号一次）
- 空页码保留为空（前端不显示"第-页"）
"""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_s = _u.spec_from_file_location("app_ov", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_ov"] = app
_s.loader.exec_module(app)

_norm = app._normalize_output
_merge = app._merge_parsed
_cls = app._classify_norm


def test_classify_cost_norm():
    assert _cls("JTG 3830", "公路工程建设项目概算预算编制办法") == "造价依据"
    assert _cls("JTG/T 3832", "公路工程预算定额") == "造价依据"


def test_classify_geo_norm_major():
    assert _cls("GB/T 40112", "地质灾害危险性评估规范") == "主要依据"
    assert _cls("DZ/T 0261", "滑坡崩塌泥石流灾害调查规范") == "主要依据"


def test_classify_highway_cross():
    # 公路技术规范默认交叉参考，不作地灾主要依据
    assert _cls("JTG/T 3610", "公路路基施工技术规范") == "交叉参考"
    assert _cls("JTG D81", "公路交通安全设施设计规范") == "交叉参考"


def test_technical_norm_not_cost_quota():
    # 技术规范不能被当成造价定额
    assert _cls("GB/T 32864", "滑坡防治工程勘查规范") != "造价依据"


def test_norm_dedup_same_number():
    out = _norm({"normative_references": [
        {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范"},
        {"standard_number": "GB/T 40112", "standard_name": "地质灾害危险性评估规范"},
    ]})
    nums = [r["standard_number"] for r in out["normative_references"]]
    assert nums.count("GB/T 40112") == 1


def test_empty_page_stays_empty():
    out = _norm({"normative_references": [
        {"standard_number": "GB/T 40112", "standard_name": "x", "page_number": ""},
    ]})
    assert out["normative_references"][0]["page_number"] in ("", None)


def test_no_price_still_shows_normative_basis():
    out = _norm({
        "cost_assessment": {"mode": "no_price"},
        "normative_references": [
            {"standard_number": "JTG 3830", "standard_name": "概算预算编制办法"},
        ],
    })
    ca = out["cost_assessment"]
    assert ca["mode"] == "no_price"
    assert any(b["standard_number"] == "JTG 3830" for b in ca["normative_basis"])


def test_normative_basis_preserved_after_merge():
    a = {"normative_references": [{"standard_number": "JTG 3830", "standard_name": "概算预算编制办法"}],
         "cost_assessment": {"mode": "no_price"}}
    b = {"normative_references": [{"standard_number": "JTG 3830", "standard_name": "概算预算编制办法"}],
         "cost_assessment": {"mode": "no_price"}}
    merged = _merge([a, b])
    out = _norm(merged)
    nums = [x["standard_number"] for x in out["normative_references"]]
    assert nums.count("JTG 3830") == 1  # merge 去重不丢
    assert any(b["standard_number"] == "JTG 3830" for b in out["cost_assessment"]["normative_basis"])


def test_quota_rejected_without_local_quota():
    ca = app._normalize_cost({
        "mode": "quota_based", "region": "四川", "price_base_date": "2026",
        "quota_source": "某定额", "scheme_id": "S1",
    }, {})
    assert ca["mode"] != "quota_based"
    assert ca["quota_source"] is None
