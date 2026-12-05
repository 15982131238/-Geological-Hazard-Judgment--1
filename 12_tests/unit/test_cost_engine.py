"""
12_tests/unit/test_cost_engine.py - 造价三模式
"""
from pathlib import Path
from importlib import util as _u
import sys

ROOT = Path(__file__).resolve().parent.parent.parent
ce = _u.module_from_spec(_u.spec_from_file_location("c_ce", str(ROOT / "03_core" / "cost_engine.py")))
sys.modules["c_ce"] = ce
_u.spec_from_file_location("c_ce", str(ROOT / "03_core" / "cost_engine.py")).loader.exec_module(ce)


def test_no_price():
    r = ce.build_cost_estimate("no_price", [], can_numeric_total=False)
    assert r["low_total"] is None
    assert r["base_total"] is None


def test_parametric_with_totals():
    items = [
        {"name": "截排水沟", "unit": "m", "quantity_low": 100, "quantity_base": 120, "quantity_high": 150,
         "unit_price": {"low": 800, "base": 1000, "high": 1300}},
    ]
    r = ce.build_cost_estimate("parametric", items, can_numeric_total=True, currency="CNY", price_base_date="2026-07")
    assert r["low_total"] == 800 * 100
    assert r["base_total"] == 1000 * 120
    assert r["high_total"] == 1300 * 150


def test_invalid_mode():
    try:
        ce.build_cost_estimate("invalid", [])
    except ce.CostEngineError:
        return
    assert False, "should raise"


def test_quota_based_requires_source():
    items = []
    r = ce.build_cost_estimate("quota_based", items, can_numeric_total=False, quota_source=None)
    assert r["quota_source"] is None
    assert r["mode"] == "quota_based"
