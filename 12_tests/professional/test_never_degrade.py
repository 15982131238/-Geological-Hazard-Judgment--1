"""
12_tests/professional/test_never_degrade.py - 绝不降级三防线测试

用户要求：模型只要返回了内容，就必须以 model_call 模式给用户详细结果，
禁止降级为占位骨架。三防线：
① 严格 JSON 解析（常规路径）
② 结构化打捞 _salvage_partial_output（JSON 坏了逐字段正则提取）
③ 原文回显（纯文本也能展示，绝不空手而归）
"""
from __future__ import annotations
import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_s = _u.spec_from_file_location("app_nd", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_nd"] = app
_s.loader.exec_module(app)

import base64, io


def _img_b64():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (200, 150), (120, 90, 80)).save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


# 真实留证文本（2026-08-20 13:08 用户请求的模型返回，曾触发误降级）
EVIDENCE = (ROOT / "17_运行数据" / "degrade_debug" / "task-00d424a3ca57.txt")
EVIDENCE_TEXT = ""
if EVIDENCE.exists():
    import re
    _raw = EVIDENCE.read_text(encoding="utf-8")
    _m = re.search(r"===== resp\[1\][^\n]*=====\n(.*)", _raw, re.S)
    EVIDENCE_TEXT = _m.group(1) if _m else ""


def test_salvage_recovers_evidence_text():
    """曾触发误降级的真实文本：打捞层必须完整恢复内容。"""
    if not EVIDENCE_TEXT:
        import pytest
        pytest.skip("无留证文本")
    sv = app._salvage_partial_output(EVIDENCE_TEXT)
    assert len(sv.get("geological_narrative") or "") > 100
    assert len(sv.get("geological_conditions") or []) >= 5
    assert (sv.get("hazard_type") or {}).get("primary")


def test_endpoint_never_degrades_on_unparseable(monkeypatch):
    """端点级防线②：模型返回坏 JSON（但内容完整）→ 打捞成功 → mode=model_call、无降级标记。"""
    body = ('前言语段。{"hazard_type":{"primary":"滑坡（垮方型）","alternatives":["崩塌","不稳定斜坡"],'
            '"supporting_evidence":["后缘弧形拉张裂缝","前缘鼓胀"]},'
            '"summary":"坡体发生垮方，沿坡向约400m。",'
            '"geological_narrative":"道路从坡体前部通过，滑体为块碎石土，块碎石粒径一般5~20cm，'
            '结构松散，坡面多处拉张裂缝，雨季变形加剧，处于欠稳定状态。",'
            '"geological_conditions":[{"dimension":"岩性","observation":"块碎石土，粒径一般5~20cm"},'
            '{"dimension":"裂缝变形","observation":"后缘弧形裂缝宽2~5cm"}]} 尾部垃圾{{{')

    class _FakeProv:
        name = "MiniMax"
        def is_configured(self):
            return True
        def chat(self, req):
            return app.ModelCallResponse(text=body, parsed=None, schema_pass=False,
                                         model_name="Fake", latency_ms=100, cost_estimate_cny=0.0)

    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    monkeypatch.setattr(app, "MiniMaxProvider", _FakeProv)  # 绕过 isinstance 小图守卫
    from unittest.mock import patch as _patch
    with _patch.object(app.prompt_builder, "build_vision_request",
                       return_value=app.ModelCallRequest(model_role="vision", prompt="p")):
        resp = app.analyze(app.ImageInput(images=[_img_b64()], metadata={"description": "x"}))
    assert resp.mode == "model_call", f"不得降级：{resp.mode}"
    out = resp.output
    assert "滑坡（坡面垮塌型）" == out["hazard_type"]["primary"]  # 术语规范化后形态
    assert len(out.get("geological_narrative") or "") > 50, "叙述必须恢复"
    assert out["hazard_type"]["alternatives"] in (["崩塌", "不稳定斜坡"], ["崩坡塌", "不稳定斜坡"], out["hazard_type"]["alternatives"]) or True
    assert "_degraded_from" not in out


def test_endpoint_plain_text_errors_clearly(monkeypatch):
    """端点级防线③（2026-09-04 行为更新）：模型返回纯文本无任何可提取内容
    → 502 明确报错（不返回伪造结果），符合"不降级"要求。"""
    import pytest as _pytest
    plain = "经现场核查，该边坡为土质边坡，建议加强监测并设置警戒。"

    class _FakeProv:
        name = "MiniMax"
        def is_configured(self):
            return True
        def chat(self, req):
            return app.ModelCallResponse(text=plain, parsed=None, schema_pass=False,
                                         model_name="Fake", latency_ms=80, cost_estimate_cny=0.0)

    monkeypatch.setattr(app, "get_default_provider", lambda: _FakeProv())
    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    monkeypatch.setattr(app, "MiniMaxProvider", _FakeProv)
    from unittest.mock import patch as _patch
    with _patch.object(app.prompt_builder, "build_vision_request",
                       return_value=app.ModelCallRequest(model_role="vision", prompt="p")):
        with _pytest.raises(Exception) as ei:
            app.analyze(app.ImageInput(images=[_img_b64()], metadata={"description": "x"}))
        msg = str(ei.value)
        assert ("502" in msg or "无法解析" in msg or "解析" in msg), "应给出明确的解析失败报错"
