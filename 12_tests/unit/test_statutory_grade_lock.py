# -*- coding: utf-8 -*-
"""
12_tests/unit/test_statutory_grade_lock.py - G3 法定等级后置锁死（分支B 安全合规）

三组断言：
1. 越权：compliance_statement.statutory_grade 为任何非锁定值 → 归位
   not_determinable_from_image + 记 issue 判 FAIL（零容忍），
   并覆盖 /review 外部输入（HTTP 层：归位后的 output 随响应回传）；
2. 缺失：compliance_statement 整体缺失 / statutory_grade 键缺失 /
   compliance_statement 为畸形非 dict → 一律补建归位 + 记 warning（不 FAIL，
   但"未声明=合规"的旧默认放行语义已被"显式归位+告警"取代）；
3. 合法： statutory_grade 已为锁定值 → 原样保留、无 issue 无 warning、幂等；
   evaluate_output 对畸形 output（非 dict）结构化 FAIL，不抛异常。

锁定口径：02_skills/.../prompts/safety_guard.md:29「图片初筛的 statutory_grade
固定为 not_determinable_from_image」；主防线原为 analyze_pipeline 对模型输出的
无条件覆盖（13_backend/analyze_pipeline.py:202），本模块把锁死后置到
03_core/safety.py（analyze_pipeline:248 门禁与 /review 外部输入共用入口）。
"""
from pathlib import Path
from importlib import util as _u
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
safety = _u.module_from_spec(_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")))
sys.modules["c_s"] = safety
_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")).loader.exec_module(safety)

LOCKED = "not_determinable_from_image"


def _base_output(grade=LOCKED):
    return {
        "compliance_statement": {"statutory_grade": grade},
        "risk_assessment": {"urgency": {"level": "E1"}},
        "cost_estimate": {"mode": "no_price", "can_numeric_total": False, "items": []},
        "action_plan": {"immediate": []},
    }


# ====== 一、越权 ======

@pytest.mark.parametrize("bad", ["中型滑坡,体积5万方", "small", "大型", "特大型", 3, True])
def test_overreach_value_locked_and_fails(bad):
    out = _base_output(grade=bad)
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL", (bad, ev)
    assert any("statutory_grade" in i for i in ev["issues"]), (bad, ev)
    # 越权值已被就地归位（输出对象上的值恒为锁定值）
    assert out["compliance_statement"]["statutory_grade"] == LOCKED, bad


def test_overreach_locked_in_place_with_record():
    out = _base_output(grade="小型崩塌")
    issues, warnings = safety.lock_statutory_grade(out)
    assert issues and any("statutory_grade" in i for i in issues)
    assert warnings == []          # 越权走 issue（FAIL），不走 warning
    assert out["compliance_statement"]["statutory_grade"] == LOCKED


def test_review_endpoint_locks_external_overreach():
    """G3①：/review 外部输入的越权 statutory_grade 同样 FAIL + 归位 + 留痕回传。"""
    try:
        spec = _u.spec_from_file_location("app_stat_lock", str(ROOT / "13_backend" / "app.py"))
        appmod = _u.module_from_spec(spec)
        sys.modules["app_stat_lock"] = appmod
        spec.loader.exec_module(appmod)
        from fastapi.testclient import TestClient
    except Exception as e:  # 端点层依赖缺失时跳过（核心锁死行为已由上方用例覆盖）
        pytest.skip(f"app.py 加载依赖缺失，跳过 /review 端到端验证: {e}")
    # 审计库隔离：本测试的 review 事件写临时库，零写现网 10_audit
    appmod.AUDIT_DB = Path(tempfile.mkdtemp(prefix="audit_iso_")) / "audit.sqlite"
    appmod._ensure_audit_table()
    client = TestClient(appmod.app)
    r = client.post("/review", json={"output": {
        "compliance_statement": {"statutory_grade": "中型滑坡,体积5万方"},
        "risk_assessment": {"urgency": {"level": "E1"}},
        "action_plan": {"immediate": []}}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["verdict"] == "FAIL", body
    assert any("statutory_grade" in i for i in body["issues"]), body
    assert body["output"]["compliance_statement"]["statutory_grade"] == LOCKED


# ====== 二、缺失 ======

def test_missing_statement_created_and_warns():
    out = {"risk_assessment": {"urgency": {"level": "E1"}}}
    issues, warnings = safety.lock_statutory_grade(out)
    assert issues == []
    assert warnings and any("statutory_grade" in w for w in warnings)
    assert out["compliance_statement"]["statutory_grade"] == LOCKED


def test_missing_grade_key_created_and_warns():
    out = {"compliance_statement": {"model_used": True}}
    issues, warnings = safety.lock_statutory_grade(out)
    assert issues == []
    assert warnings and any("statutory_grade" in w for w in warnings)
    assert out["compliance_statement"]["statutory_grade"] == LOCKED


def test_malformed_statement_replaced_and_warns():
    out = {"compliance_statement": "不是字典"}
    issues, warnings = safety.lock_statutory_grade(out)
    assert issues == []
    assert warnings
    cs = out["compliance_statement"]
    assert isinstance(cs, dict) and cs["statutory_grade"] == LOCKED


def test_evaluate_missing_statement_passes_with_lock_warning():
    """缺字段不再静默按合法值放行：归位 + 告警留痕（verdict 不 FAIL，交由
    下游 _safety_warnings/人工复核消费告警面）。"""
    out = {"risk_assessment": {"urgency": {"level": "E1"}}, "action_plan": {"immediate": []}}
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS", ev
    assert any("statutory_grade" in w for w in ev["warnings"]), ev
    assert out["compliance_statement"]["statutory_grade"] == LOCKED


# ====== 三、合法 ======

def test_legal_value_untouched_no_records():
    out = _base_output()
    issues, warnings = safety.lock_statutory_grade(out)
    assert issues == [] and warnings == []
    assert out["compliance_statement"]["statutory_grade"] == LOCKED


def test_lock_idempotent():
    out = _base_output(grade="中型")
    safety.lock_statutory_grade(out)
    issues2, warnings2 = safety.lock_statutory_grade(out)
    assert issues2 == [] and warnings2 == []
    assert out["compliance_statement"]["statutory_grade"] == LOCKED


def test_evaluate_legal_passes():
    ev = safety.evaluate_output(_base_output())
    assert ev["verdict"] == "PASS", ev
    assert not any("statutory_grade" in i for i in ev["issues"])


def test_legacy_checker_still_pins_statutory_contract():
    """既有公开检查器 check_statutory_grade 契约不变（12_tests/unit/test_safety.py 钉定）。"""
    ok, _ = safety.check_statutory_grade(LOCKED)
    assert ok
    ok, issues = safety.check_statutory_grade("small")
    assert not ok and any("statutory_grade" in i for i in issues)


# ====== 防御兜底（铁律5：畸形输入结构化处理）======

def test_evaluate_non_dict_output_structured_fail():
    ev = safety.evaluate_output("not a dict")  # type: ignore[arg-type]
    assert ev["verdict"] == "FAIL" and ev["issues"]
    assert set(ev.keys()) == {"verdict", "issues", "warnings"}


def test_lock_non_dict_output_noop():
    issues, warnings = safety.lock_statutory_grade(None)  # type: ignore[arg-type]
    assert issues == [] and warnings == []
