"""
12_tests/professional/test_robust_parse_no_degrade.py - 解析加固·绝不降级测试

背景（用户连续反馈"不要降级"）：模型返回的 JSON 偶发"多余闭括号/碎引号"导致严格解析失败，
旧逻辑两次失败后降级为空骨架。实测样本：模型在 "summary" 值后多打一个 }，造成
`{"image_quality":{...},"summary":"..."},"hazard_type":{...}` 断裂。
整改：①_repair_stray_braces 重配平多余闭括号；②_salvage_partial_output 逐字段打捞；
③解析降级分支改为原文回显（绝不返回空骨架）。
"""
from __future__ import annotations
import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_s = _u.spec_from_file_location("app_parse", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_parse"] = app
_s.loader.exec_module(app)

# 复刻真实故障：summary 值后多打一个 } 的坏 JSON
BROKEN = ('{"image_quality":{"overall":"中等","note":"缺比例尺"},"summary":"坡体强风化泥岩，垮方沿坡向长约400m、'
          '垂向高约25~30m，坡面裂隙密集。"},"hazard_type":{"primary":"滑坡","alternatives":["崩塌"],'
          '"confidence":"medium","dominant_threat":"雨季进一步垮塌"},"geological_conditions":['
          '{"dimension":"岩性","observation":"强风化泥岩夹粉砂质泥岩"},'
          '{"dimension":"裂缝变形","observation":"坡面裂隙密集、错台明显"}]}')

GOOD = '{"image_quality":{"overall":"usable"},"summary":"正常结果","hazard_type":{"primary":"崩塌"}}'


def test_stray_brace_repair_recovers_good_json():
    """多余闭括号修复：坏 JSON 也能恢复为完整对象。"""
    d = app._extract_json_robust(BROKEN)
    assert d, "多余闭括号应被修复"
    assert d["hazard_type"]["primary"] == "滑坡"
    assert d["summary"].startswith("坡体强风化泥岩")
    assert len(d["geological_conditions"]) == 2


def test_salvage_extracts_fields_from_broken():
    """打捞兜底：从坏 JSON 提取灾种/描述/地质条件/成因。"""
    sv = app._salvage_partial_output(BROKEN)
    assert sv.get("hazard_type", {}).get("primary") == "滑坡"
    assert "40" in sv.get("summary", "")
    assert len(sv.get("geological_conditions", [])) >= 2


def test_salvage_returns_empty_on_pure_text():
    """纯文案（无 JSON）→ 打捞返回空，交原文回显分支。"""
    assert app._salvage_partial_output("抱歉，我无法分析这张图片。") == {}


def test_repair_stray_braces_keeps_good_intact():
    """已健康的 JSON 经修复器处理仍可解析、内容不变。"""
    r = app._repair_stray_braces(GOOD)
    assert r is not None and json.loads(r)["hazard_type"]["primary"] == "崩塌"


def test_analyze_salvage_path_no_skeleton(monkeypatch):
    """/analyze：模型返回坏 JSON（多余闭括号）→ 走修复/打捞原路返回 model_call，绝不降级骨架。"""
    class _FakeProv:
        name = "MiniMax"
        def is_configured(self):
            return True
        def chat(self, req):
            # 直接返回坏 JSON 文本（含多余闭括号），schema_pass=False
            return app.ModelCallResponse(text=BROKEN, parsed=None, schema_pass=False,
                                         model_name="MiniMax-M3", latency_ms=50, cost_estimate_cny=0.0)
    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    import base64, io
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (128, 128), (90, 120, 140)).save(buf, "JPEG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    resp = app.analyze(app.ImageInput(images=[b64], metadata={"description": "测试"}))
    assert resp.status == "model_call", f"坏 JSON 也应返回 model_call，实际 {resp.status}/{resp.mode}"
    assert resp.output.get("hazard_type", {}).get("primary") in ("滑坡", "崩塌")
    assert "_degraded_from" not in resp.output, "不得进入降级标记"
    assert "占位骨架" not in str(resp.uncertainties)
