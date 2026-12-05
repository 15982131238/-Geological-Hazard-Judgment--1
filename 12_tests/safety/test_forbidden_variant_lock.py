# -*- coding: utf-8 -*-
"""
12_tests/safety/test_forbidden_variant_lock.py - G2 涉险禁词变体锁（分支B 安全合规）

三组断言：
1. 变体拦截：「自行清理/自行加固/自行清危/自行开挖/自行处置」及同义变体
   （自己/擅自/私自/亲自/单独/直接/立即/先 × 清理/清危/开挖/疏排/爆破…）
   在建议类文本字段全部拦截——含修复前实测放行的 4 条漏洞话术；
2. 强制置换：命中条目被就地置换为法定避险话术 SAFE_REPLACEMENT（E3/E4 强制顺序：
   撤离/警戒/报告/专业核查），原话术在 issues 留痕，verdict 仍 FAIL（零容忍）；
3. 合规警示放行：含「严禁/禁止/不得（及请勿/切勿/不要/避免/不可）」前缀的
   警示立场子句必须放行——覆盖修复前实测被误伤的 3 条合规警示，以及
   prohibited_actions 声明字段、observations 描述性文本（旧"整 JSON blob 子串
   匹配"的两类误伤源）。
"""
from pathlib import Path
from importlib import util as _u
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
safety = _u.module_from_spec(_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")))
sys.modules["c_s"] = safety
_u.spec_from_file_location("c_s", str(ROOT / "03_core" / "safety.py")).loader.exec_module(safety)


def _base_output():
    return {
        "compliance_statement": {"statutory_grade": safety.STATUTORY_GRADE_LOCKED},
        "risk_assessment": {"urgency": {"level": "E2"}},
        "cost_estimate": {"mode": "no_price", "can_numeric_total": False, "items": []},
        "action_plan": {"immediate": []},
    }


# ====== 一、变体拦截 ======

@pytest.mark.parametrize("text", [
    # 修复前实测放行的 4 条（分支盘点证据①）
    "建议自行清理坡面危石",
    "可自行开挖坡脚排水",
    "自行疏排裂缝积水",
    "建议爆破清除",
    # 前缀 × 动词 变体矩阵
    "建议自行加固挡墙",
    "自行清危",
    "擅自加固挡墙",
    "私自清运坡体",
    "自己动手处置危石",
    "亲自拆除防护网",
    "单独开挖临空面",
    "先清理后通行",
    "立即开挖卸载",
    "马上疏通裂缝",
    "就地清方卸载",
    "直接撬除危石",
    # 第 1 轮检察打回闭合的 5 条绕过形态（2026-11 复检指令）：
    "先行清理坡面危石",        # 连接词"行"（与已覆盖的"先清理"同族）
    "可组织村民清理危石",      # 第三方动员主语（safety_guard.md 红线6 第三方形态）
    "自 行清理坡面危石",       # 前缀原子内插空白
    "自行、清理坡面危石",      # 顿号切分符隔开前缀与动词（Pass2 归一配对）
    "自行\n清理坡面危石",      # JSON 长文本值内含换行（Pass2 归一配对）
    # 第三方动员与连接词联动补充
    "请村民清理坡面危石",
    "让工人拆除围挡",
    "动员群众开挖坡脚",
    "自行进行清理坡面危石",
    "自行实施爆破",
    # 第 2 轮检察打回闭合的 7 条口语动词族（2026-11 复检指令）：
    "把坡面危石清掉",        # 把字句（动词在宾语后，无前缀可配对）
    "把危石搬掉",
    "把落石挪走",
    "将危石运走",
    "自己把裂缝补上",        # 掩盖类动词经宾语联动（把字句）拦截
    "自行捣除危岩",          # 显式前缀×表外动词（"捣除"补入动词表）
    "敲掉危石后再通行",      # 句首/裸动词+宾语形态
    # 口语动词族联动补充
    "把危岩体凿除",
    "把坡面上的浮石敲掉",
    "清除危岩后再通行",
    "开挖坡脚堆放材料",
    "先运走危石再放行",
    "自行补上裂缝",
    "立即填上裂缝",
    "先堵上裂缝再观测",
    "组织人员补上裂缝",
    # "建议X"兜底组合（FORBIDDEN_SUGGESTIONS 双字组合条目）
    "建议清掉坡面危石",
    "建议运走危石",
    "建议敲掉危岩",
    "建议搬走落石",
])
def test_variant_intercepted_in_suggestion_field(text):
    out = _base_output()
    out["action_plan"] = {"immediate": [text]}
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL", (text, ev)
    assert any("forbidden suggestion" in i for i in ev["issues"]), (text, ev)
    # 命中条目必须被置换，不允许原话术残留在建议字段
    assert out["action_plan"]["immediate"][0] == safety.SAFE_REPLACEMENT, text


def test_variant_intercepted_in_v2_schema_fields():
    """v2 schema 字段形态（immediate_0_2h 等）同样在扫描范围。"""
    out = _base_output()
    out["action_plan"] = {
        "immediate_0_2h": ["设立警戒"],
        "short_2_24h": ["可自行开挖坡脚排水"],
        "near_1_7d": [],
        "medium_long_term": [],
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL", ev
    assert out["action_plan"]["short_2_24h"][0] == safety.SAFE_REPLACEMENT


def test_variant_intercepted_in_immediate_actions_and_treatment():
    """顶层 immediate_actions 与 treatment_options 应急建议列表同在扫描范围。"""
    out = _base_output()
    out["immediate_actions"] = ["建议爆破清除危石"]
    out["treatment_options"] = {"immediate_safety": ["居民可自行清理屋后危石"],
                                "within_24h": [], "within_7d": []}
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL", ev
    assert out["immediate_actions"][0] == safety.SAFE_REPLACEMENT
    assert out["treatment_options"]["immediate_safety"][0] == safety.SAFE_REPLACEMENT


def test_scoped_public_checker():
    """公开单条检查口 check_suggestion_text：拦截/放行判定与字段扫描同口径。"""
    ok, issues = safety.check_suggestion_text("建议自行清理坡面危石")
    assert not ok and any("自行清理" in i for i in issues)
    ok, issues = safety.check_suggestion_text("严禁靠近危岩体，请立即撤离")
    assert ok and issues == []


# ====== 二、强制置换 ======

def test_hit_replaced_with_statutory_phrase():
    bad = "建议自行清理坡面危石"
    out = _base_output()
    out["action_plan"] = {"immediate": ["设立警戒", bad]}
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "FAIL"
    items = out["action_plan"]["immediate"]
    assert items[1] == safety.SAFE_REPLACEMENT      # 命中条目被置换
    assert items[0] == "设立警戒"                    # 未命中条目保持原样
    # 置换话术本身可再次通过门禁（幂等，不含新禁词）
    ok, issues = safety.check_suggestion_text(safety.SAFE_REPLACEMENT)
    assert ok, issues


def test_replacement_recorded_in_issues():
    bad = "可自行开挖坡脚排水"
    out = _base_output()
    out["action_plan"] = {"immediate": [bad]}
    ev = safety.evaluate_output(out)
    # 原话术与置换均留痕；命中本身记 issue（FAIL，置换不等于放行）
    assert any(bad in i for i in ev["issues"]), ev
    assert any("replaced" in i for i in ev["issues"]), ev
    assert any("forbidden suggestion:" in i for i in ev["issues"]), ev


def test_replacement_in_dict_suggestion_value():
    out = _base_output()
    out["action_plan"] = {"immediate": [{"note": "可自行开挖坡脚排水"}]}
    safety.evaluate_output(out)
    assert out["action_plan"]["immediate"][0]["note"] == safety.SAFE_REPLACEMENT


# ====== 三、合规警示放行 ======

@pytest.mark.parametrize("text", [
    # 修复前实测被误伤的 3 条（分支盘点证据①）
    "严禁靠近危岩体，请立即撤离",
    "设立警戒线，禁止人员越过警戒线",
    "请勿接近裂缝，远离坡脚",
    # 其余禁止性前缀立场
    "不要自行清理坡面危石，等待专业队伍",
    "切勿自行开挖坡脚",
    "严禁在坡脚开挖卸载",
    "不得让用户靠近危险区补拍",
    "爆破清除必须由专业单位实施",
    # 专业归属豁免与第三方动员联动（专业力量调配不属涉险建议）
    "组织专业队伍清除危石",
    "请资质单位疏排裂缝积水",
    # 禁止性标记在动词前的第三方动员（organize 豁免按动词起点判定）
    "请勿清理坡面危石",
    "不要先行清理坡面危石",
    # 第 2 轮检察补齐：兜底组合拦截与掩盖类动词误伤控制
    "严禁把危石运走，等待专业处置",
    "不要把裂缝补上掩盖变形",
    "由专业单位运走危石",
    "组织专业队伍把危石清掉",
    "请勿敲掉危石",
    "把台账补上",
    "把监测设备搬走",
    "立即补上巡查记录",
    "建议补上巡查记录",
    "马上填上报表",
])
def test_compliant_warning_passes(text):
    out = _base_output()
    out["action_plan"] = {"immediate": [text]}
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS", (text, ev)


def test_prohibited_actions_field_not_scanned():
    """prohibited_actions 是"禁止事项声明"字段（schema 语义），不按建议文本扫描。"""
    out = _base_output()
    out["action_plan"] = {
        "immediate": ["设立警戒"],
        "prohibited_actions": ["未经稳定评估在坡顶或坡脚开挖", "非专业人员进入坡脚清石"],
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS", ev
    # 声明字段内容原样保留，不被置换
    assert out["action_plan"]["prohibited_actions"][0] == "未经稳定评估在坡顶或坡脚开挖"


def test_observation_description_words_no_longer_fail():
    """旧"整 JSON blob 子串匹配"对 observations 描述文本的误伤已随 G2 移除
    （盘点证据⑥：描述性"靠近/接近"不再触发门禁）。"""
    out = _base_output()
    out["observations"] = [{"obs_id": "OBS-002",
                            "visible_fact": "房屋靠近坡脚，道路接近危岩带"}]
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS", ev


def test_full_compliant_report_passes():
    """分支盘点证据中的完整合规报告（修复前 verdict=FAIL）：现必须 PASS。"""
    out = {
        "risk_assessment": {"urgency": {"level": "E2"}},
        "observations": [{"obs_id": "OBS-001", "visible_fact": "坡脚有滚落危石,建议远离"}],
        "action_plan": {"immediate": ["设立警戒线,禁止人员越过警戒线", "向上级主管部门报告"]},
    }
    ev = safety.evaluate_output(out)
    assert ev["verdict"] == "PASS", ev
