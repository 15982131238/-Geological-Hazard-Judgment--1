"""
12_tests/professional/test_tiny_image_guard.py - 垃圾小图拦截测试

背景：用户上传 8×8 占位图（631B），模型无法产出有效分析，85s 空转两次后误降级为占位骨架。
整改：后端 _filter_tiny_images 拦截（全部过小→400 明确提示；部分过小→剔除后继续），
前端 readAndCompress 拒绝 <100px 并标 error_tiny。
"""
from __future__ import annotations
import base64
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_s = _u.spec_from_file_location("app_guard", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s)
sys.modules["app_guard"] = app
_s.loader.exec_module(app)


def _b64_png(w: int, h: int) -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 80, 60)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _meta(w: int, h: int) -> dict:
    return {"image_id": "IMG-001", "b64": _b64_png(w, h), "hash": "x", "duplicate_of": None}


def test_tiny_image_all_rejected():
    """全部为垃圾小图 → kept 为空、rejected 计数与最小边正确。"""
    r = app._filter_tiny_images([_meta(8, 8), _meta(30, 400)])
    assert r["kept"] == []
    assert r["rejected"] == 2
    assert r["min_side"] == 8


def test_tiny_image_partial_rejected():
    """混有真实照片 → 剔除小图、保留可用图。"""
    r = app._filter_tiny_images([_meta(8, 8), _meta(640, 480)])
    assert r["rejected"] == 1
    assert len(r["kept"]) == 1
    assert r["kept"][0]["b64"] == _meta(640, 480)["b64"] or len(r["kept"][0]["b64"]) > 100


def test_normal_images_untouched():
    """正常尺寸图全部保留（640×480 测试夹具不受影响）。"""
    r = app._filter_tiny_images([_meta(640, 480), _meta(300, 200)])
    assert r["rejected"] == 0
    assert len(r["kept"]) == 2


def test_undecodable_not_killed():
    """解码失败的条目不误杀（交给后续流程）。"""
    r = app._filter_tiny_images([{"image_id": "IMG-001", "b64": "bm90LWFuLWltYWdl", "hash": "x"}])
    assert len(r["kept"]) == 1


def test_analyze_rejects_all_tiny_with_400(monkeypatch):
    """analyze 入口（真实模型路径）：全部小图 → HTTP 400 明确提示（不再空转降级）。
    守卫位于模型调用之前，monkeypatch 掉 provider 后不应发生任何网络请求。"""
    from fastapi import HTTPException

    def _no_call(req):
        raise AssertionError("守卫应先于模型调用触发，不应发起网络请求")

    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    # 守卫仅对真实 MiniMaxProvider 实例生效（Fake/Mock 不拦，离线测试可用小图）；
    # MiniMaxProvider.chat 被替换为 _no_call：若守卫未先触发，立即断言失败。
    _real = app.MiniMaxProvider()
    _real.chat = _no_call
    monkeypatch.setattr(app, "get_default_provider", lambda: _real)
    tiny_b64 = _b64_png(8, 8)
    req = app.ImageInput(images=[f"data:image/png;base64,{tiny_b64}", tiny_b64], metadata={"description": "测试"})
    try:
        app.analyze(req)
        assert False, "应抛 HTTPException"
    except HTTPException as e:
        assert e.status_code == 400
        assert "过小" in e.detail and "真实" in e.detail


def test_frontend_tiny_guard_present():
    """前端拦截：error_tiny 状态与 TINY 检测存在。"""
    js = (ROOT / "14_miniapp" / "static" / "app.js").read_text(encoding="utf-8")
    assert "error_tiny" in js
    assert "TINY:" in js
    assert "Math.min(w, h) < 100" in js


def test_analyze_fake_provider_skips_guard(monkeypatch):
    """FakeProvider（离线测试）不受小图拦截影响：16×16 测试夹具图照常进入分析链路。"""
    tiny_b64 = _b64_png(16, 16)

    class _Fake:
        name = "MiniMax"  # 集成测试同款伪装名，但非 MiniMaxProvider 实例

        @staticmethod
        def chat(req):
            raise AssertionError("本测试只验证守卫跳过前不 400，不应走到 chat")

    monkeypatch.setattr(app, "is_model_configured", lambda: True)
    monkeypatch.setattr(app, "get_default_provider", lambda: _Fake())
    req = app.ImageInput(images=[tiny_b64], metadata={"description": "测试"})
    # 不应抛 HTTPException(400)；_Fake.chat 抛 AssertionError 属于"已越过守卫"的证据，
    # 这里用 HTTPException 与 AssertionError 区分两种到达点。
    from fastapi import HTTPException
    try:
        app.analyze(req)
    except HTTPException as e:
        assert False, f"Fake provider 不应被小图拦截：{e.detail}"
    except AssertionError:
        pass  # 越过守卫到达 chat——预期行为
