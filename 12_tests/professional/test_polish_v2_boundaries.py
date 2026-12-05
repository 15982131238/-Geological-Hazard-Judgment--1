# -*- coding: utf-8 -*-
"""
12_tests/professional/test_polish_v2_boundaries.py - W5 新增 POST /api/v2/polish 边界补强

在 test_minipapp_points_ui.py 两条 polish 用例（401+未配置降级 / 打桩 provider）之外，
把该端点的**成功路径**与其余降级/守卫/载荷边界补齐（验收 #11）：

- 成功路径（现有用例未覆盖）：打桩 provider 返回 3 个长版本（≥30 字，满足
  app.py:_is_broken_fragment 防截断下限）且数值守恒 → options 恰为 3 个模型版本、
  无 note、模型调用恰一次（无补足轮）。既有用例的版本均 <30 字，实际落在
  「模型未返回有效结果」降级分支，并未证明模型版本能到用户面前——本用例补上。
- 降级分支（与 V1 同口径，不得 5xx）：ModelError → 原样返回 + note 润色失败
  （自动重试一次，calls==2）；非 ModelError 异常 → 原样返回；非 JSON/垃圾输出 →
  note 模型未返回有效结果；短碎片版本（<30 字）被防截断守卫丢弃 → 同上；
  provider.name=='mock' → 未配置真实模型（calls==0）
- 防编造守卫（app.py:_filter_polish_options 数字守恒）：某版本丢失原文数值
  → 被剔除、note 含「已自动剔除 N 个」、触发补足轮（calls==2）、options 不足 3
  时 note 含「可确认版本不足3个」
- 复用 app.py 三件套（同一实例，按函数名在 sys.modules 内探测）：计数包装
  _build_polish_prompt/_parse_polish_versions/_filter_polish_options → 三者均被调用
- 载荷/方法/畸形 image_context 边界：坏令牌 401；payload 非对象 422；缺 description
  → {options: [], original: ''}；description 非字符串不 5xx；未知字段忽略；
  GET → 405；image_context 为数字/字符串/数组/畸形 dict → 200 不 500

零出网/不耗模型额度：provider 全部本地打桩（monkeypatch 09_model 包的
get_default_provider），无真实模型调用、无外网；所有 /api/v2 调用带
Authorization: Bearer 头。
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from importlib import util as _u
_app_spec = _u.spec_from_file_location("appmod_w5pol", str(ROOT / "13_backend" / "app.py"))
_app_mod = _u.module_from_spec(_app_spec); sys.modules["appmod_w5pol"] = _app_mod; _app_spec.loader.exec_module(_app_mod)

TEXT = "坡脚岩体破碎，约3米范围掉块，需处理"
# 3 个合格版本：≥30 字（防截断下限）、均保留原文数值 3、不含新地学类目/新建议句式
GOOD_VERSIONS = [
    "坡脚处岩体较为破碎，约3米范围内存在掉块现象，现场需尽快处理并做好周边观察。",
    "约3米范围的坡脚岩体破碎，掉块现象明显，需对坡面进行清理并持续观察，防止进一步破坏。",
    "坡脚岩体破碎且伴有掉块，影响范围约3米，建议安排人员现场复核并保持观察记录。",
]
# 第二个版本丢失原文数值 3 → 必被防编造守卫剔除
BAD_VERSIONS = [GOOD_VERSIONS[0],
                "坡脚处岩体较为破碎，掉块现象明显，现场需尽快处理并做好周边观察。",
                GOOD_VERSIONS[2]]


def _resolve_model_pkg():
    """镜像 app_v2._model_pkg 的解析顺序，取端点实际使用的 09_model 实例
    （避免二次装载或另一测试模块的实例导致打桩落空）。"""
    mod = sys.modules.get("ninemodel")
    if mod is not None and hasattr(mod, "get_default_provider"):
        return mod
    for cand in list(sys.modules.values()):
        d = getattr(cand, "__dict__", None)
        if not isinstance(d, dict):
            continue
        pkg = d.get("model_pkg")
        if pkg is not None and hasattr(pkg, "get_default_provider"):
            return pkg
    raise AssertionError("09_model 未装载（app.py 应已装载）")


def _resolve_helpers_mod():
    """镜像 app_v2._polish_helpers 的解析顺序：首个同时具备三件套的模块 dict。"""
    for mod in list(sys.modules.values()):
        d = getattr(mod, "__dict__", None)
        if not isinstance(d, dict):
            continue
        if all(callable(d.get(k)) for k in ("_build_polish_prompt",
                                            "_filter_polish_options",
                                            "_parse_polish_versions")):
            return mod
    raise AssertionError("润色三件套未装载")


class _Resp:
    def __init__(self, text):
        self.text = text


class _Provider:
    """本地桩 provider（零出网）：可配置 名称/是否已配置/异常/返回文本。
    payload=列表 → 序列化为 JSON 数组；raw=文本 → 原样返回（模拟垃圾/截断输出）。"""

    def __init__(self, name="stub", configured=True, fail=None, payload=None, raw=None):
        self.name, self.configured, self.fail = name, configured, fail
        self.payload, self.raw = payload, raw
        self.calls = 0

    def is_configured(self):
        return self.configured

    def chat(self, req):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        if self.raw is not None:
            return _Resp(self.raw)
        return _Resp(json.dumps(self.payload or [], ensure_ascii=False))


def _stub(monkeypatch, provider):
    pkg = _resolve_model_pkg()
    monkeypatch.setattr(pkg, "get_default_provider", lambda: provider, raising=True)
    return pkg


# ====== 成功路径：模型版本真正到达用户 ======

def test_w5_polish_v2_success_path_returns_model_versions(monkeypatch, auth_headers):
    """3 个合格版本（≥30 字、数值守恒）→ options 恰为模型版本、无 note、恰一次调用。"""
    prov = _Provider(payload=GOOD_VERSIONS)
    _stub(monkeypatch, prov)
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["options"] == GOOD_VERSIONS, body
    assert body["original"] == TEXT, body
    assert "note" not in body, body          # 3 个版本齐备时不应带降级/剔除说明
    assert prov.calls == 1, prov.calls       # 无补足轮


# ====== 降级分支：一律 200 + 原样返回（不 5xx、不失联） ======

def test_w5_polish_v2_degrades_to_original_on_all_failure_modes(monkeypatch, auth_headers):
    """ModelError（重试一次）→ note 润色失败；非 ModelError 异常 → 原样返回；
    垃圾输出/短碎片 → note 模型未返回有效结果；mock provider → 未配置真实模型。"""
    client = TestClient(_app_mod.app)
    pkg = _resolve_model_pkg()
    # ModelError：_call_model 自动重试一次 → calls==2
    prov = _Provider(fail=pkg.ModelError("model_call_failed", "boom"))
    _stub(monkeypatch, prov)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["options"] == [TEXT] and r.json()["original"] == TEXT, r.json()
    assert "润色失败" in r.json()["note"], r.json()
    assert prov.calls == 2, prov.calls
    # 非 ModelError 异常：不重试（calls==1），同样原样返回
    prov = _Provider(fail=RuntimeError("unexpected"))
    _stub(monkeypatch, prov)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["options"] == [TEXT], r.text
    assert "润色失败" in r.json()["note"], r.json()
    assert prov.calls == 1, prov.calls
    # 垃圾输出：解析不出 → 修正后重试仍空 → note 未返回有效结果
    prov = _Provider(raw="这不是JSON")
    _stub(monkeypatch, prov)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["options"] == [TEXT], r.text
    assert "未返回有效结果" in r.json()["note"], r.json()
    assert prov.calls == 2, prov.calls
    # 短碎片版本（<30 字）：防截断守卫 _is_broken_fragment 丢弃 → 同样降级
    prov = _Provider(payload=["坡脚岩体破碎，需处理", "坡脚岩体破碎，需尽快处理"])
    _stub(monkeypatch, prov)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["options"] == [TEXT], r.text
    assert "未返回有效结果" in r.json()["note"], r.json()
    # mock provider：未配置真实模型（不调用模型，calls==0）
    prov = _Provider(name="mock")
    _stub(monkeypatch, prov)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["options"] == [TEXT], r.text
    assert "未配置真实模型" in r.json()["note"], r.json()
    assert prov.calls == 0, prov.calls


# ====== 防编造守卫：丢失原文数值的版本被剔除 + 补足轮 ======

def test_w5_polish_v2_guard_drops_number_losing_version(monkeypatch, auth_headers):
    """某版本丢失原文数值 → 被剔除（note 已自动剔除 N 个）；options 不足 3 →
    触发补足轮（calls==2）且 note 含「可确认版本不足3个」。"""
    prov = _Provider(payload=BAD_VERSIONS)
    _stub(monkeypatch, prov)
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["options"] == [GOOD_VERSIONS[0], GOOD_VERSIONS[2]], body
    assert "已自动剔除 1 个" in body["note"], body
    assert "可确认版本不足3个" in body["note"], body
    assert prov.calls == 2, prov.calls     # 剔除后补足轮


# ====== 复用 app.py 三件套（同一实例） ======

def test_w5_polish_v2_reuses_app_py_guard_helpers(monkeypatch, auth_headers):
    """计数包装三件套（解析/取值/守卫）→ 端点确实经它们实现（不是另写一套），
    且成功路径结果不变。"""
    prov = _Provider(payload=GOOD_VERSIONS)
    _stub(monkeypatch, prov)
    mod = _resolve_helpers_mod()
    counters = {"_build_polish_prompt": 0, "_parse_polish_versions": 0,
                "_filter_polish_options": 0}
    for name in counters:
        original = getattr(mod, name)

        def _wrap(*a, _name=name, _orig=original, **kw):
            counters[_name] += 1
            return _orig(*a, **kw)

        monkeypatch.setattr(mod, name, _wrap, raising=True)
    client = TestClient(_app_mod.app)
    r = client.post("/api/v2/polish", json={"description": TEXT}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["options"] == GOOD_VERSIONS, r.text
    assert all(v >= 1 for v in counters.values()), counters


# ====== 载荷 / 方法 / 畸形 image_context ======

def test_w5_polish_v2_payload_and_image_context_boundaries(monkeypatch, auth_headers):
    """坏令牌 401；非对象 payload 422；缺 description → 空出参；description 非字符串
    不 5xx；未知字段忽略；GET 405；image_context 数字/字符串/数组/畸形 dict →
    200 不 500（出参仍为模型版本或原样返回）。"""
    client = TestClient(_app_mod.app)
    bad = {"Authorization": "Bearer not-a-valid-token"}
    assert client.post("/api/v2/polish", json={"description": TEXT},
                       headers=bad).status_code == 401
    assert client.post("/api/v2/polish", json=[1, 2], headers=auth_headers).status_code == 422
    r = client.post("/api/v2/polish", json={"description": "   "}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"options": [], "original": ""}, r.text
    # 未配置模型（本地桩）下测其余载荷：非字符串 description 视为文本、未知字段忽略
    _stub(monkeypatch, _Provider(configured=False))
    r = client.post("/api/v2/polish", json={"description": 123}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["original"] == "123", r.text
    r = client.post("/api/v2/polish", json={"description": TEXT, "unknown": 1},
                    headers=auth_headers)
    assert r.status_code == 200 and r.json()["original"] == TEXT, r.text
    assert client.get("/api/v2/polish", headers=auth_headers).status_code == 405
    # 畸形 image_context 逐一不 5xx
    _stub(monkeypatch, _Provider(payload=GOOD_VERSIONS))
    for ctx in (12345, "str", [1, 2], {"observations": "bad"}, {"hazard_type": "x"},
                {"hazard_type": {"primary": "危岩"}}):
        r = client.post("/api/v2/polish",
                        json={"description": TEXT, "image_context": ctx},
                        headers=auth_headers)
        assert r.status_code == 200, (ctx, r.status_code, r.text)
        assert r.json()["options"], (ctx, r.json())
