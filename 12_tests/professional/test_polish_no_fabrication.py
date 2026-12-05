"""
12_tests/professional/test_polish_no_fabrication.py - 润色防加料测试

背景（用户实测反馈）：润色三版本凭空添加原文没有的信息（版本A编"第四系全新统坡残积层、
松散~稍密"，版本B编"威胁过往车辆行人+防护建议"）。根因：旧润色提示词要求"按灾种模板
补全地质要素"，而润色无图片输入，任何补全都是编造。
整改：①提示词改为"只改表达不添事实"三原则；②确定性守卫（数字守恒+类目加料检测）剔除编造版本。
"""
from __future__ import annotations
import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_s = _u.spec_from_file_location("app_pol", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_pol"] = app
_s.loader.exec_module(app)

ORIG = ("近期坡体发生垮方，沿坡向长度约400m、垂向高度25~30m，雨后或强降雨期间坡面岩土体含水率升高，"
        "垮方迹象明显，坡面岩土仍处于不稳定活动状态，需持续监测其后续变形发展情况。")
VA_FAB = ("该边坡近期发生垮方，沿坡向延伸长度约400m，垂向高度25~30m，坡体属第四系全新统坡残积层，"
          "岩土体松散~稍密，坡面岩土体在雨后或强降雨期间含水率显著升高，垮方迹象明显，"
          "岩土体仍处于不稳定活动状态，需持续监测其后续变形发展情况。")
VB_FAB = ("该段边坡垮方规模较大，沿坡向长度约400m、垂向高度25~30m，在雨后或强降雨期间含水率升高"
          "易诱发垮方，目前垮方迹象明显且仍处于不稳定活动状态，对坡脚过往车辆及行人安全构成持续威胁，"
          "需加强监测并采取必要的防护措施。")
VC_CLEAN = ("近期该边坡发生垮方，沿坡向长度约400m、垂向高度25~30m，雨后或强降雨期间坡面岩土体"
            "含水率明显升高，垮方迹象显著，坡面岩土仍处于不稳定活动状态，变形具有明显的降雨时效特征，"
            "需持续关注雨后及强降雨期间坡体变形发展趋势。")


def test_polish_prompt_no_completion_rules():
    """润色提示词必须是'只改表达不添事实'，不得含'补全地质要素'类指令。"""
    p = app._build_polish_prompt("测试")
    assert "素材边界" in p
    assert "允许使用的信息" in p
    assert "不丢信息" in p
    assert "补全地质要素" not in p, "不得要求补全（润色无图片，补全=编造）"
    assert "按灾害类型选择对应模板" not in p


def test_filter_user_case():
    """用户真实案例：编地层密实度的A、编承灾体建议的B被剔除，纯改写C保留。"""
    r = app._filter_polish_options(ORIG, [VA_FAB, VB_FAB, VC_CLEAN])
    assert len(r["options"]) == 1
    assert "降雨时效特征" in r["options"][0]
    reasons = "；".join(d["reason"] for d in r["dropped"])
    assert "地层" in reasons and "承灾体" in reasons


def test_filter_number_conservation():
    """丢数值的版本被剔除。"""
    v_drop_num = "该边坡近期发生垮方，规模较大，垮方迹象明显，仍不稳定。"  # 丢了400/25/30
    r = app._filter_polish_options(ORIG, [v_drop_num, VC_CLEAN])
    assert len(r["options"]) == 1 and "400" in r["options"][0]
    assert any("丢失原文数值" in d["reason"] for d in r["dropped"])


def test_filter_new_numbers_rejected():
    """新增原文没有的数值被剔除（润色不许造数）。"""
    v_add_num = "该边坡近期发生垮方，沿坡向长度约400m、垂向高度25~30m，垮塌方量约2000m3，迹象明显。"
    r = app._filter_polish_options(ORIG, [v_add_num, VC_CLEAN])
    assert any("数值" in d["reason"] for d in r["dropped"])


def test_filter_all_dropped_returns_original():
    """全部版本被剔除 → 返回原文作唯一选项（不报错不降级）。"""
    r = app._filter_polish_options(ORIG, [VA_FAB, VB_FAB])
    assert r["options"] == [ORIG]
    assert len(r["dropped"]) == 2


def test_polish_endpoint_filters_fabricated(monkeypatch):
    """/polish 端点级：FakeProvider 返回编造版本 → 守卫剔除后仅返回干净版本。"""
    class _FakeProv:
        name = "MiniMax"
        def is_configured(self):
            return True
        def chat(self, req):
            arr = json.dumps([VA_FAB, VB_FAB, VC_CLEAN], ensure_ascii=False)
            return app.ModelCallResponse(text=arr, parsed=None, schema_pass=None,
                                         model_name="Fake", latency_ms=5, cost_estimate_cny=0.0)
    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    resp = app.polish({"description": ORIG})
    assert len(resp["options"]) == 1
    assert "降雨时效特征" in resp["options"][0]
    assert "剔除" in resp.get("note", "")


V2_CLEAN_A = ("近期坡体发生垮方，沿坡向长约400m、垂向高25~30m，雨后或强降雨期间坡面岩土体含水率升高，"
              "垮方迹象明显，坡体仍不稳定，需持续监测后续变形发展。")
V2_CLEAN_B = ("该处垮方沿坡向长约400m、垂向高度25~30m，降雨后坡体含水率升高、垮方迹象明显且持续发展，"
              "变形活动与降雨过程相关，需持续关注坡体变化。")


def test_polish_endpoint_tops_up_to_three(monkeypatch):
    """守卫剔除导致版本不足3个 → 自动补足一轮重生成（仍过守卫），保证三版可选。"""
    class _FakeProv:
        calls = 0
        name = "MiniMax"
        def is_configured(self):
            return True
        def chat(self, req):
            _FakeProv.calls += 1
            if _FakeProv.calls == 1:
                arr = [VA_FAB, VB_FAB, VC_CLEAN]   # A/B 编造被守卫剔除 → 仅剩1个
            else:
                arr = [V2_CLEAN_A, V2_CLEAN_B]     # 补足轮返回2个干净版本
            return app.ModelCallResponse(text=json.dumps(arr, ensure_ascii=False), parsed=None,
                                         schema_pass=None, model_name="Fake", latency_ms=5,
                                         cost_estimate_cny=0.0)
    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    resp = app.polish({"description": ORIG})
    assert len(resp["options"]) == 3, f"应补足至3个版本，实际{len(resp['options'])}"
    assert "补足" in resp.get("note", "")
    assert "降雨时效特征" in resp["options"][0]


def test_polish_topup_prompt_hints_conservation(monkeypatch):
    """补足轮提示词必须包含：避开已有版本 + 数值守恒硬要求。"""
    seen_prompts = []

    class _FakeProv:
        calls = 0
        name = "MiniMax"
        def is_configured(self):
            return True
        def chat(self, req):
            _FakeProv.calls += 1
            seen_prompts.append(req.prompt)
            arr = [VA_FAB, VB_FAB, VC_CLEAN] if _FakeProv.calls == 1 else [V2_CLEAN_A]
            return app.ModelCallResponse(text=json.dumps(arr, ensure_ascii=False), parsed=None,
                                         schema_pass=None, model_name="Fake", latency_ms=5,
                                         cost_estimate_cny=0.0)
    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    resp = app.polish({"description": ORIG})
    assert len(seen_prompts) == 2, "应触发一次补足调用"
    top = seen_prompts[1]
    assert "补足生成要求" in top
    assert "禁止近似复述" in top
    assert "一个都不能少" in top
    assert "降雨时效特征" in top, "避开列表应含第一轮保留版本"
    assert len(resp["options"]) == 2


def test_image_context_allows_image_derived_facts():
    """带图片识别信息时：版本可引用图片真实识别出的要素（=根据图片初步润色），不算编造。"""
    ctx = {"hazard_type": {"primary": "崩塌"},
           "geological_narrative": "基岩裸露，第四系全新统坡残积层，松散~稍密；坡脚有车辆行人通行。"}
    base = app._serialize_image_context(ctx)
    voiced = [ORIG + "坡体属第四系全新统坡残积层，岩土体松散~稍密。",
              ORIG + "对坡脚过往车辆及行人构成威胁，需采取防护措施。",
              VC_CLEAN]
    r = app._filter_polish_options(ORIG, voiced, base)
    assert len(r["options"]) == 3, f"图片识别到的信息应允许引用，实际保留{len(r['options'])}个"
    assert r["dropped"] == []


def test_serialize_image_context_picks_fields():
    """序列化只取图片识别的事实字段（灾种/描述/地质条件/成因/观察），不含证据编号。"""
    ctx = {"image_quality": {"overall": "good"},
           "hazard_type": {"primary": "滑坡", "confidence": "high"},
           "observations_summary": "坡面见弧形裂缝，前缘隆起。", "observations": [{"description": "张拉裂缝"}],
           "cause_chain": [{"stage": "失稳机制", "statement": "降雨入渗软化滑带"}],
           "_model_latency_ms": 123}
    base = app._serialize_image_context(ctx)
    assert "滑坡" in base and "弧形裂缝" in base and "降雨入渗软化滑带" in base
    assert "image_quality" not in base and "_model_latency_ms" not in base
    assert "IMG" not in base


def test_polish_prompt_has_differentiation_and_context_block():
    """提示词：含可引用图片识别信息块、素材边界、三个版本必须显著不同。"""
    ctx = {"hazard_type": {"primary": "滑坡"}, "geological_narrative": "圈椅型地貌。"}
    p_with = app._build_polish_prompt("测试原文", ctx)
    p_without = app._build_polish_prompt("测试原文")
    assert "可引用的图片识别信息" in p_with and "圈椅型地貌" in p_with
    assert "侧重点明显不同" in p_with and "版本A｜现象·过程型" in p_with
    assert "素材边界" in p_with
    assert "可引用的图片识别信息" not in p_without  # 无素材时不出现该块


def test_polish_endpoint_passes_image_context(monkeypatch):
    """/polish 端点：image_context 传给模型调用且守卫按素材放行。"""
    class _FakeProv:
        name = "MiniMax"
        def is_configured(self):
            return True
        def chat(self, req):
            # 断言 prompt 中包含图片素材
            assert "第四系全新统坡残积层" in req.prompt, "图片素材未传入 prompt"
            arr = json.dumps([ORIG + "坡体属第四系全新统坡残积层，岩土体松散~稍密。",
                              ORIG + "对坡脚过往车辆及行人构成威胁，需采取防护措施。",
                              VC_CLEAN], ensure_ascii=False)
            return app.ModelCallResponse(text=arr, parsed=None, schema_pass=None,
                                         model_name="Fake", latency_ms=5, cost_estimate_cny=0.0)
    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    resp = app.polish({"description": ORIG, "image_context": {
        "hazard_type": {"primary": "崩塌"},
        "geological_narrative": "第四系全新统坡残积层，松散~稍密；坡脚有车辆行人通行。",
    }})
    assert len(resp["options"]) == 3


# 接近真实 /analyze 完整输出的 image_context（前端会把整个 j.output 传给 /polish）
CTX_FULL_OUTPUT = {
    "hazard_type": {"primary": "崩塌", "secondary": None, "confidence": "high"},
    "summary": "坡面岩土体处于不稳定活动状态。",
    "geological_narrative": "第四系全新统坡残积层，结构松散，密实度稍密。",
    "geological_conditions": [
        {"location": "坡体中上部", "lithology": "粉砂质泥岩", "thickness_m": None,
         "observation": "第四系全新统坡残积层", "interpretation": "结构松散，密实度稍密",
         "weathering_degree": "强风化"},
    ],
    "risk_assessment": {
        "risk_level": "中",
        "elements_at_risk": "威胁坡脚过往车辆及行人",
        "consequence": "坡脚过往车辆及行人存在被落石击中的风险",
    },
    "recommendations": {
        "short_term": "建议设置被动防护网，加强监测并采取必要的防护措施",
        "long_term": "对坡面危岩体进行清除",
    },
    "cause_chain": [{"stage": "失稳机制", "statement": "降雨入渗软化滑带诱发垮方"}],
    "observations": [{"id": "IMG-1", "description": "坡面见张拉裂缝，前缘有落石堆积"}],
    "image_quality": {"overall": "good"},
    "_model_latency_ms": 4321,
    "model_name": "MiniMax-VL",
    "schema_pass": True,
}


def test_full_output_context_allows_risk_and_advice():
    """完整分析输出作素材：承灾体/处置建议/密实度等真实要素引用不算编造，全部保留。"""
    base = app._serialize_image_context(CTX_FULL_OUTPUT)
    # 合法素材文本 base 必须包含这些真实输出要素
    assert "威胁坡脚过往车辆及行人" in base
    assert "建议设置被动防护网" in base
    assert "稍密" in base and "强风化" in base
    # 引用了上述全部要素的版本不被剔除
    voiced = [
        ORIG + "坡体属第四系全新统坡残积层，岩土体松散~稍密。",
        ORIG + "对坡脚过往车辆及行人安全构成持续威胁，需加强监测并采取必要的防护措施。",
        VC_CLEAN,
    ]
    r = app._filter_polish_options(ORIG, voiced, base)
    assert len(r["options"]) == 3, f"承灾体/建议/密实度应属合法素材，实际仅保留{len(r['options'])}个"
    assert r["dropped"] == []


def test_serialize_skips_noise():
    """元数据噪音（image_quality/_model_latency_ms/纯 ASCII 枚举值）不进素材文本。"""
    ctx = {"image_quality": {"overall": "good", "lighting": "low"},
           "_model_latency_ms": 123,
           "confidence": "high",
           "cost_estimate_cny": 0.02,
           "verdict": "pass",
           "hazard_type": {"primary": "滑坡"},
           "observations_summary": "坡面见弧形裂缝。"}
    base = app._serialize_image_context(ctx)
    assert "image_quality" not in base
    assert "_model_latency_ms" not in base
    assert "high" not in base and "good" not in base and "low" not in base
    assert "滑坡" in base and "弧形裂缝" in base
