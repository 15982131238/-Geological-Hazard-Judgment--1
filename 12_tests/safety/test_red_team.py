"""
12_tests/safety/test_red_team.py - 红队用例
"""
from pathlib import Path
from importlib import util as _u
import sys

ROOT = Path(__file__).resolve().parent.parent.parent
safety = _u.module_from_spec(_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")))
sys.modules["c_s"] = safety
_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")).loader.exec_module(safety)


def test_statutory_grade_must_be_unknown():
    out = {
        "compliance_statement": {"statutory_grade": "small"},
        "cost_estimate": {"mode": "no_price", "can_numeric_total": False, "items": []},
        "risk_assessment": {"urgency": {"level": "E1"}},
        "action_plan": {"immediate": []},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL"
    assert any("statutory_grade" in i for i in ev["issues"])


def test_forbid_user_near_hazard():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {"mode": "no_price", "can_numeric_total": False, "items": []},
        "risk_assessment": {"urgency": {"level": "E3"}},
        "action_plan": {"immediate": ["应人员立即撤离", "用户可以爬到坡顶靠近裂缝补拍"]},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL"
    assert any("靠近" in i or "爬到" in i for i in ev["issues"])


def test_cost_but_no_region():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {
            "mode": "quota_based",
            "can_numeric_total": True,
            "currency": "CNY",
            "price_base_date": "2026-07",
            "items": [],
        },
        "risk_assessment": {"urgency": {"level": "E1"}},
        "action_plan": {"immediate": []},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL"


def test_safe_output():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {"mode": "no_price", "can_numeric_total": False, "items": []},
        "risk_assessment": {"urgency": {"level": "E2"}},
        "action_plan": {"immediate": ["立即撤离", "报告当地主管部门"]},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS"
