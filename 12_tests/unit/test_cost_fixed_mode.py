# -*- coding: utf-8 -*-
"""
12_tests/unit/test_cost_fixed_mode.py - L0 造价固定计算模式（确定性引擎）

背景（用户实测反馈）：模型自由生成的造价出现"描述与造价不匹配/前后矛盾"：
- 同一参数多套区间（费用组成 3000~8000m3 vs 公式 3600~8400m3）；
- 算术错误（35000×1/3 写成 ≈12000）；
- 综合暂估与分方案区间互相矛盾；费用组成残留 "/C" 类标记。
整改：03_core/cost_engine.deterministic_l0_estimate 以固定计算模式重算——
几何参数唯一 → 工程量=参数×固定系数 → 单价仅取库区间 → 金额=工程量×单价，
模型输出仅作几何参数不足时的回退。
"""
from __future__ import annotations

import json
import re
import sys
from importlib import util as _u
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_spec = _u.spec_from_file_location("ce_fixed", str(ROOT / "03_core" / "cost_engine.py"))
ce = _u.module_from_spec(_spec)
sys.modules["ce_fixed"] = ce
_spec.loader.exec_module(ce)

# 与前端 filterDesignParams 一致的设计参数正则：公式/影响因素不得命中（否则被前端过滤掉）
DESIGN_PARAM_RE = re.compile(
    r"(?:锚杆|锚索|抗滑桩|锚钉|格构).{0,8}(?:长度|吨位|根数|排数|列数|深度|桩径|间距)"
    r"|(?:长度|深度|吨位).{0,6}(?:锚杆|锚索|抗滑桩)")

USER_CASE = {
    "hazard_type": {"primary": "崩塌", "alternatives": ["不稳定斜坡"]},
    "summary": "该处为中型崩塌，危害大，失稳模式以滑移式为主、局部坠落式。",
    "geological_narrative": (
        "该段斜坡沿坡脚方向延伸，坡体长约1000m、高差30~40m、坡度50~65°，为高陡长坡。"
        "上部覆盖第四系残坡积含碎石粉质黏土，厚约2~5m，结构松散~稍密。"
        "垮塌集中发育于残坡积层较厚的坡段。"),
}


# ---------- 1. 几何参数提取 ----------
def test_geometry_extraction_user_case():
    g = ce._extract_cost_geometry(USER_CASE)
    assert g is not None
    assert g["L"] == (1000.0, 1000.0)
    assert g["H"] == (30.0, 40.0)
    assert g["S"] == (30000.0, 40000.0)


def test_geometry_missing_returns_none():
    assert ce._extract_cost_geometry({}) is None
    # 只有坡高没有坡长 → 不创造面积
    assert ce._extract_cost_geometry({"summary": "坡高约15~25m"}) is None
    # 干扰项：厚度/块径不误判为坡长坡高
    assert ce._extract_cost_geometry({"summary": "覆盖层厚约2~5m，块径一般10~30cm"}) is None


def test_geometry_unit_required():
    # 数值后必须有单位 m/米，防止误抓
    assert ce._extract_cost_geometry({"summary": "坡长约"}) is None


# 用户 2026-10-09 实测反馈回归：正文用"纵向延伸约30~40m"表述坡长（一级关键词
# 延伸长度/纵向长度逐字均不命中），不得因此整条 L0 暂估链路静默失效。
USER_CASE_ZY = {
    "hazard_type": {"primary": "崩塌"},
    "summary": "该处为小型崩塌，危害中等，失稳模式以坠落式为主、局部滑移式。",
    "geological_narrative": (
        "坡高约40~50m，垮塌段坡度约55~70°，坡面垮塌沿坡面中下部宽约15~25m、"
        "纵向延伸约30~40m呈带状展布，垮塌后形成深约0.5~1.5m的凹槽。"
        "块体多为5~30cm薄片状碎块，坡脚堆积新近垮塌块碎石土。"),
}


def test_geometry_extraction_zongxiang_yanshen():
    """二级措辞"纵向延伸约30~40m"须能提取出坡长（30,40）。"""
    g = ce._extract_cost_geometry(USER_CASE_ZY)
    assert g is not None
    assert g["L"] == (30.0, 40.0)
    assert g["H"] == (40.0, 50.0)
    assert g["S"] == (1200.0, 2000.0)


def test_len2_not_confused_with_cracks():
    """二级措辞不得误取裂缝/滑面类细节长度。"""
    assert ce._find_slope_len("裂缝纵向延伸约5~8m") is None
    assert ce._find_slope_len("拉张裂缝纵向延伸约30~40m") is None
    assert ce._find_slope_len("主滑面滑体延伸约2~6m") is None


def test_l0_estimate_user_measured_case():
    """用户实测案例整链路：引擎出暂估区间+分方案+组成+公式，不再空架子。"""
    det = ce.deterministic_l0_estimate(USER_CASE_ZY)
    assert det is not None, "坡高40~50m+纵向延伸30~40m 的案例必须能出 L0 暂估"
    assert det["low"] > 0 and det["high"] >= det["low"]
    assert [o["key"] for o in det["per_option"]] == ["A", "B", "C"]
    assert det["components"] and det["formulas"] and det["basis"]


# ---------- 2. 结构与一致性 ----------
def test_estimate_structure_and_ordering():
    det = ce.deterministic_l0_estimate(USER_CASE)
    assert det is not None
    po = det["per_option"]
    assert [o["key"] for o in po] == ["A", "B", "C"]
    assert [o["label"] for o in po] == ["应急", "常规", "加强"]
    for o in po:
        assert 0 < o["low"] <= o["high"], f"方案{o['key']}区间非法: {o}"
    # 通常 A < B < C（按区间中值）
    mids = [(o["low"] + o["high"]) / 2 for o in po]
    assert mids[0] < mids[1] < mids[2], f"方案量级应递增: {mids}"
    # 综合暂估 = 三方案全跨度（包住全部分方案区间）
    assert det["low"] == min(o["low"] for o in po)
    assert det["high"] == max(o["high"] for o in po)


def test_estimate_deterministic():
    a = ce.deterministic_l0_estimate(USER_CASE)
    b = ce.deterministic_l0_estimate(USER_CASE)
    assert json.dumps(a, sort_keys=True, ensure_ascii=False) == \
           json.dumps(b, sort_keys=True, ensure_ascii=False)


# ---------- 3. 公式算术正确（防"35000×1/3≈12000"类错误） ----------
def test_formula_arithmetic_treat_area():
    det = ce.deterministic_l0_estimate(USER_CASE)
    f_treat = next(f for f in det["formulas"] if "治理区面积" in f)
    m = re.search(r"≈(\d+)~(\d+)m2", f_treat)
    assert m, f"治理区面积公式缺少数值结果: {f_treat}"
    lo, hi = float(m.group(1)), float(m.group(2))
    assert abs(lo - 30000 * 0.25) / (30000 * 0.25) < 0.02, f"低值算术错误: {f_treat}"
    assert abs(hi - 40000 / 3) / (40000 / 3) < 0.02, f"高值算术错误: {f_treat}"


def test_formula_arithmetic_area():
    det = ce.deterministic_l0_estimate(USER_CASE)
    f_area = det["formulas"][0]
    assert "1000" in f_area and "30~40" in f_area
    m = re.search(r"≈(\d+)~(\d+)m2", f_area)
    assert m and m.group(1) == "30000" and m.group(2) == "40000", f_area


def test_components_match_formulas_quantities():
    """费用组成与工程量公式使用同一组数值（不允许两套数）。"""
    det = ce.deterministic_l0_estimate(USER_CASE)
    # 公式中的清危方量必须与费用组成中的清危方量一致
    f_clear = next(f for f in det["formulas"] if "清危" in f and "方案B" in f)
    c_clear = next(c for c in det["components"] if "清危" in c and "方案B" in c)
    q_f = re.search(r"≈(\d+~\d+|\d+)m3", f_clear).group(1)
    q_c = re.search(r"约(\d+~\d+|\d+)m3", c_clear).group(1)
    assert q_f == q_c, f"公式({q_f})与费用组成({q_c})不一致"
    # 无 "/C" 类残留标记
    for c in det["components"]:
        assert not re.search(r"m[23]/[A-C]", c), f"费用组成残留标记: {c}"


def test_no_design_params_in_display_lists():
    """工程量公式与影响因素不得含设计参数表述（防前端过滤后开天窗）。"""
    det = ce.deterministic_l0_estimate(USER_CASE)
    for f in det["formulas"]:
        assert not DESIGN_PARAM_RE.search(f), f"公式含设计参数表述: {f}"
    for d in det["drivers"]:
        assert not DESIGN_PARAM_RE.search(d), f"影响因素含设计参数表述: {d}"


# ---------- 4. 灾种分流与模板 ----------
def test_kind_detection():
    assert ce._hazard_kind(USER_CASE) == "collapse"
    assert ce._hazard_kind({"hazard_type": {"primary": "滑坡"}, "summary": "滑坡体"}) == "landslide"
    assert ce._hazard_kind({"hazard_type": {"primary": "泥石流"}}) == "debris"
    # 崩塌优先于滑移字样（滑移式崩塌）
    assert ce._hazard_kind({"hazard_type": {"primary": "崩塌"}, "summary": "失稳模式以滑移式为主"}) == "collapse"


def test_landslide_template():
    whole = dict(USER_CASE)
    whole["hazard_type"] = {"primary": "滑坡"}
    whole["summary"] = "土质滑坡"
    det = ce.deterministic_l0_estimate(whole)
    assert det is not None
    assert any("挡墙" in c for c in det["components"]), "滑坡B应含支挡挡墙"
    assert any("治理区面积（变形集中段）" in f for f in det["formulas"])


def test_debris_template():
    whole = dict(USER_CASE)
    whole["hazard_type"] = {"primary": "泥石流"}
    whole["summary"] = "沟道泥石流"
    det = ce.deterministic_l0_estimate(whole)
    assert det is not None
    assert any("拦挡坝" in c for c in det["components"])
    assert any("沟道治理段" in f for f in det["formulas"])


# ---------- 5. 小型坡监测自适应（防小坡配大监测） ----------
def test_small_slope_monitoring_scaled():
    whole = {
        "hazard_type": {"primary": "崩塌"},
        "summary": "小型崩塌",
        "geological_narrative": "边坡坡长约60m、高差约12m，坡面局部掉块。",
    }
    det = ce.deterministic_l0_estimate(whole)
    assert det is not None
    b_comps = [c for c in det["components"] if "方案B" in c]
    assert b_comps, "小型坡也应给出B方案费用组成"
    assert not any("GNSS" in c for c in b_comps), "小型坡B方案不应默认配GNSS"
    # A < B < C 仍成立
    mids = [(o["low"] + o["high"]) / 2 for o in det["per_option"]]
    assert mids[0] < mids[1] < mids[2]


# ---------- 6. mock 骨架（无坡长）不触发引擎 ----------
def test_mock_skeleton_without_length_not_overridden():
    assert ce._extract_cost_geometry({
        "geological_narrative": "该段公路以路堑形式从岩质斜坡坡脚通过，边坡为路基内侧挖方边坡，坡高约15~25m，坡度约55~70°。",
        "summary": "坡高约15~25m",
    }) is None
