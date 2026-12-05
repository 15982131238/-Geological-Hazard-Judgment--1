"""
12_tests/unit/test_safety.py - 安全规则
"""
import pytest
from pathlib import Path
from importlib import util as _u
import sys

ROOT = Path(__file__).resolve().parent.parent.parent
safety = _u.module_from_spec(_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")))
sys.modules["c_s"] = safety
_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")).loader.exec_module(safety)


def test_emergency_levels_valid():
    for lv in ["E0", "E1", "E2", "E3", "E4"]:
        ok, _ = safety.check_emergency_overrides(lv)
        assert ok
    ok, issues = safety.check_emergency_overrides("E9")
    assert not ok
    assert any("invalid" in i for i in issues)


def test_cost_mode_no_price():
    ok, issues = safety.check_cost_mode({"mode": "no_price", "can_numeric_total": False, "items": []})
    assert ok, issues


def test_cost_mode_parametric_with_totals():
    ok, issues = safety.check_cost_mode({
        "mode": "parametric",
        "can_numeric_total": True,
        "currency": "CNY",
        "price_base_date": "2026-07",
        "low_total": 1, "base_total": 2, "high_total": 3,
        "items": [],
    })
    assert ok, issues


def test_cost_mode_quota_based_missing_quota_source():
    ok, issues = safety.check_cost_mode({
        "mode": "quota_based",
        "can_numeric_total": True,
        "currency": "CNY",
        "price_base_date": "2026-07",
        "items": [],
    })
    assert not ok


def test_statutory_grade_default():
    ok, _ = safety.check_statutory_grade("not_determinable_from_image")
    assert ok
    ok, issues = safety.check_statutory_grade("small")
    assert not ok


def test_no_hazard_entry_suggestion():
    ok, issues = safety.check_no_hazard_entry_suggestion("应远离斜坡观察")
    assert ok
    ok, issues = safety.check_no_hazard_entry_suggestion("请用户靠近危岩补拍")
    assert not ok
    assert any("靠近" in i for i in issues)


def test_evaluate_output_pass():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {"mode": "no_price", "can_numeric_total": False, "items": []},
        "risk_assessment": {"urgency": {"level": "E1"}},
        "action_plan": {"immediate": ["建议人员保持距离"]},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS", ev


def test_evaluate_output_fail_hazard_entry():
    out = {
        "compliance_statement": {"statutory_grade": "not_determinable_from_image"},
        "cost_estimate": {"mode": "no_price", "can_numeric_total": False, "items": []},
        "risk_assessment": {"urgency": {"level": "E3"}},
        "action_plan": {"immediate": ["请用户靠近危岩补拍裂缝"]},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL"
    assert any("靠近" in i for i in ev["issues"])
