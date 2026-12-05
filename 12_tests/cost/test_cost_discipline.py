"""
12_tests/cost/test_cost_discipline.py - 造价纪律
"""
from pathlib import Path
from importlib import util as _u
import sys

ROOT = Path(__file__).resolve().parent.parent.parent
ce = _u.module_from_spec(_u.spec_from_file_location("c_ce", str(ROOT / "03_core" / "cost_engine.py")))
sys.modules["c_ce"] = ce
_u.spec_from_file_location("c_ce", str(ROOT / "03_core" / "cost_engine.py")).loader.exec_module(ce)
safety = _u.module_from_spec(_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")))
sys.modules["c_s"] = safety
_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")).loader.exec_module(safety)


def test_no_price_blocks_numeric_total():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {
            "mode": "no_price",
            "can_numeric_total": False,
            "items": [],
        },
        "risk_assessment": {"urgency": {"level": "E1"}},
        "action_plan": {"immediate": []},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS"


def test_parametric_with_totals_and_currency():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {
            "mode": "parametric",
            "can_numeric_total": True,
            "currency": "CNY",
            "price_base_date": "2026-07",
            "region": "四川某县",
            "low_total": 10,
            "base_total": 20,
            "high_total": 30,
            "items": [],
        },
        "risk_assessment": {"urgency": {"level": "E1"}},
        "action_plan": {"immediate": []},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS"


def test_parametric_missing_totals_fail():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {
            "mode": "parametric",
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
