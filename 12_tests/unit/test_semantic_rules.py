"""
12_tests/unit/test_semantic_rules.py - 专业语义正确性测试（需求第十三节）

不依赖真实模型调用；直接对 _normalize_output / _normalize_cost 喂入各种
模型返回结构，验证专业语义规则是否被强制执行：
- evidence_insufficient 不得作为灾种
- 主灾种只能一个、备选最多两个
- 无承灾体时综合风险不得武断给 high
- 紧急度不得无依据固定 E1
- 造价默认 no_price；parametric 需硬门槛；quota_based 拒绝
- low_total <= base_total <= high_total
- _normalize_output 不创造数据
"""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_s = _u.spec_from_file_location("app_sem", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_sem"] = app
_s.loader.exec_module(app)

_norm = app._normalize_output
_norm_cost = app._normalize_cost


def test_evidence_insufficient_not_a_hazard_type():
    """evidence_insufficient 是状态不是灾种 → primary 应为'无法判断'。"""
    out = _norm({
        "hazard_type": {"primary": "evidence_insufficient", "alternatives": ["崩塌"], "confidence": "low"},
    })
    assert out["hazard_type"]["primary"] == "无法判断"
    assert out["hazard_type"]["primary"] != "evidence_insufficient"


def test_primary_single_alternatives_max_two():
    out = _norm({
        "hazard_type": {"primary": "崩塌", "alternatives": ["滑坡", "泥石流", "不稳定斜坡"]},
    })
    assert out["hazard_type"]["primary"] == "崩塌"
    assert len(out["hazard_type"]["alternatives"]) <= 2


def test_no_exposure_no_high_overall_risk():
    """无承灾体信息时，overall_risk 不得武断给 high/extreme，上限 medium，且必须是具体等级。"""
    out = _norm({
        "risk_assessment": {
            "hazard_likelihood": {"level": "high"},
            "exposure": {"level": "unknown", "elements": []},
            "overall_risk": {"level": "high"},
            "urgency_level": "E2",
        },
    })
    lvl = out["risk_assessment"]["overall_risk"]["level"]
    assert lvl == "medium"          # 上限 medium，不武断给 high
    assert lvl != "unknown"          # 必须给出具体判断

def test_exposure_must_be_judged():
    """暴露度不得 unknown：无承灾体可见时应给 low 并说明。"""
    out = _norm({"risk_assessment": {"exposure": {"level": "unknown", "elements": []}}})
    assert out["risk_assessment"]["exposure"]["level"] == "low"

def test_overall_must_be_judged():
    """综合风险不得 unknown：未知时应由危险性推导具体等级。"""
    out = _norm({"risk_assessment": {"hazard_likelihood": {"level": "high"},
                                     "exposure": {"level": "unknown", "elements": []},
                                     "overall_risk": {"level": "unknown"}}})
    assert out["risk_assessment"]["overall_risk"]["level"] in ("low", "medium", "high", "extreme")


def test_urgency_not_forced_e1_without_basis():
    """危险性 unknown 且无依据时，紧急度不得固定 E1（应回落 E0）。"""
    out = _norm({"risk_assessment": {"hazard_likelihood": {"level": "unknown"}}})
    assert out["risk_assessment"]["urgency_level"] == "E0"


def test_cost_defaults_no_price():
    """只有图片、无地区/基期/工程量/单价 → 造价必须 no_price、不显示金额。"""
    ca = _norm_cost({}, {})
    assert ca["mode"] == "no_price"
    assert ca["readiness_level"] == "L0"
    assert ca["can_show_numeric_total"] is False
    assert ca["cost_summary"]["low_total"] is None


def test_cost_parametric_requires_hard_gates():
    """声称 parametric 但缺硬门槛 → 强制回落 no_price。"""
    ca = _norm_cost({"mode": "parametric"}, {})  # 缺 region/基期/工程量/单价
    assert ca["mode"] == "no_price"
    ca2 = _norm_cost({"mode": "parametric", "region": "四川"}, {})  # 仍缺其它门槛
    assert ca2["mode"] == "no_price"


def test_cost_quota_rejected_when_quota_unavailable():
    """quota_based 在四川地灾定额未入库时必须被拒绝。"""
    ca = _norm_cost({
        "mode": "quota_based", "region": "四川", "price_base_date": "2026",
        "quota_source": "四川定额", "scheme_id": "S1",
    }, {})
    assert ca["mode"] != "quota_based"
    assert ca["quota_source"] is None


def test_cost_low_base_high_ordered():
    """若 parametric 有合法 items，汇总必须 low<=base<=high。"""
    items = [{
        "name": "清危", "unit": "m3",
        "quantity_low": 100, "quantity_base": 120, "quantity_high": 150,
        "unit_price": {"low": 80, "base": 100, "high": 130},
    }]
    ca = _norm_cost({
        "mode": "parametric", "region": "四川", "price_base_date": "2026",
        "quantity_basis": "实测", "price_source": "定额", "cost_items": items,
    }, {})
    s = ca["cost_summary"]
    if ca["can_show_numeric_total"]:
        assert s["low_total"] <= s["base_total"] <= s["high_total"]
    else:
        assert s["low_total"] is None


def test_geological_conditions_have_source_and_confidence():
    """每条地质条件必须有 source_type 与 confidence。"""
    out = _norm({"geological_conditions": [{"dimension": "岩性", "observation": "红层"}]})
    assert out["geological_conditions"]
    for it in out["geological_conditions"]:
        assert it["source_type"] in ("image", "user", "inference", "standard", "unknown")
        assert it["confidence"] in ("high", "medium", "low", "unknown")


def test_cause_chain_have_confidence():
    out = _norm({"cause_chain": [{"stage": "近期诱发", "statement": "降雨入渗"}]})
    assert out["cause_chain"][0]["confidence"] in ("high", "medium", "low", "unknown")


def test_normalize_does_not_fabricate():
    """空输入不得编造灾种/风险/治理/造价数据。"""
    out = _norm({})
    assert out["hazard_type"]["primary"] == "无法判断"
    # 空输入时综合风险保守推导为 low/medium（不武断给高，也不留 unknown）
    assert out["risk_assessment"]["overall_risk"]["level"] in ("low", "medium")
    assert out["cost_assessment"]["mode"] == "no_price"
    assert out["treatment_options"]["permanent_options"] == []


def test_treatment_options_structure():
    """治理方案必须含目标机制与推荐级别枚举。"""
    out = _norm({"treatment_options": {"permanent_options": [{
        "option_name": "截排水", "target_mechanism": "降雨入渗",
        "recommendation_level": "bogus",
    }]}})
    opt = out["treatment_options"]["permanent_options"][0]
    assert opt["recommendation_level"] in ("recommended", "alternative", "not_recommended")
    assert "target_mechanism" in opt


def test_merge_parsed_combines_batches():
    """多批合并：观察合并、灾种取明确、紧急度取最高，不丢图。"""
    a = {"observations": [{"description": "观察A"}], "hazard_type": {"primary": "崩塌", "alternatives": []},
         "risk_assessment": {"urgency_level": "E2", "hazard_likelihood": {"level": "medium"}, "overall_risk": {"level": "low"}},
         "geological_conditions": [{"dimension": "岩性"}], "cause_chain": [{"statement": "成因1"}]}
    b = {"observations": [{"description": "观察B"}], "hazard_type": {"primary": "无法判断", "alternatives": ["滑坡"]},
         "risk_assessment": {"urgency_level": "E3", "hazard_likelihood": {"level": "high"}, "overall_risk": {"level": "medium"}},
         "geological_conditions": [{"dimension": "岩性"}], "cause_chain": [{"statement": "成因1"}, {"statement": "成因2"}]}
    m = app._merge_parsed([a, b])
    assert len(m["observations"]) == 2
    assert m["hazard_type"]["primary"] == "崩塌"
    assert "滑坡" in m["hazard_type"]["alternatives"]
    assert m["risk_assessment"]["urgency_level"] == "E3"
    assert len(m["cause_chain"]) == 2  # 去重
