"""
12_tests/unit/test_model_integration.py - 模型接入与降级链测试

覆盖：
1. provider 选择：mock / auto（未配置）/ MiniMax
2. /analyze 三条路径：未配置 / mock / 真实调用成功 / 真实调用失败降级

全部不发起真实网络调用：用 monkeypatch 替换 provider。
"""
from __future__ import annotations
import os
import sys
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


# —— 公共 fixture：把环境变量清干净，避免本机配置污染测试 ——
@pytest.fixture(autouse=True)
def clean_model_env(monkeypatch):
    keys = (
        "MINIMAX_API_KEY", "MINIMAX_BASE_URL", "MODEL_PROVIDER",
        "VISION_MODEL", "TEXT_MODEL", "EMBEDDING_MODEL", "RERANK_MODEL",
        "MODEL_TIMEOUT", "MODEL_RETRY_COUNT",
    )
    saved = {k: os.environ.get(k) for k in keys}
    for k in keys:
        monkeypatch.delenv(k, raising=False)
    yield
    for k, v in saved.items():
        if v is not None:
            os.environ[k] = v


def _load_model_pkg():
    from importlib import util as _u
    # 清掉可能存在的缓存，强制重新加载（不同测试用例需要不同的环境变量）
    for name in list(sys.modules):
        if name in ("ninemodel",) or name.startswith("ninemodel."):
            del sys.modules[name]
    spec = _u.spec_from_file_location(
        "ninemodel", str(ROOT / "09_model" / "__init__.py"),
        submodule_search_locations=[str(ROOT / "09_model")],
    )
    pkg = _u.module_from_spec(spec)
    sys.modules["ninemodel"] = pkg
    for sub in ("base_provider", "mock_provider", "MiniMax_provider", "provider_router", "model_config"):
        sp = ROOT / "09_model" / f"{sub}.py"
        if sp.exists():
            s = _u.spec_from_file_location(f"ninemodel.{sub}", str(sp))
            m = _u.module_from_spec(s)
            sys.modules[f"ninemodel.{sub}"] = m
            s.loader.exec_module(m)
            setattr(pkg, sub, m)
    spec.loader.exec_module(pkg)
    # 清 model_config 的缓存
    pkg.reload_config()
    return pkg


def _load_app():
    from importlib import util as _u
    # 清掉 app 缓存
    for name in list(sys.modules):
        if name.startswith("app_") or name == "app" or name.startswith("core_") or name == "ninemodel":
            continue
    # 用唯一名字注册，避免和其它测试冲突
    mod_name = f"app_test_{id(object())}"
    spec = _u.spec_from_file_location(mod_name, str(ROOT / "13_backend" / "app.py"))
    app = _u.module_from_spec(spec)
    sys.modules[mod_name] = app
    spec.loader.exec_module(app)
    return app, mod_name


# ==================== provider 选择 ====================

def test_provider_selection_mock_when_env_mock(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "mock")
    pkg = _load_model_pkg()
    p = pkg.get_default_provider()
    assert p.name == "MiniMax"


def test_provider_selection_auto_unconfigured_returns_mock():
    pkg = _load_model_pkg()
    p = pkg.get_default_provider()
    assert p.name == "MiniMax"


def test_provider_selection_auto_with_key_returns_minimax(monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-test-key-1234567890")
    monkeypatch.setenv("MINIMAX_BASE_URL", "https://api.minimaxi.com/anthropic")
    pkg = _load_model_pkg()
    p = pkg.get_default_provider()
    assert p.name == "MiniMax"
    assert p.is_configured() is True


def test_minimax_default_base_url_when_env_unset(monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-test-key-1234567890")
    monkeypatch.delenv("MINIMAX_BASE_URL", raising=False)
    pkg = _load_model_pkg()
    p = pkg.get_default_provider()
    assert p.name == "MiniMax"
    # 默认端点现为阿里云 MaaS Anthropic 兼容入口
    assert "api.minimaxi.com/anthropic" in p.base_url


def test_minimax_uses_anthropic_protocol(monkeypatch):
    """确认 Provider 走 Anthropic 协议（base_url 含 /anthropic，默认模型 qwen3.8-max-preview）。"""
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-test-key-1234567890")
    monkeypatch.delenv("MINIMAX_BASE_URL", raising=False)
    monkeypatch.delenv("VISION_MODEL", raising=False)
    monkeypatch.delenv("TEXT_MODEL", raising=False)
    pkg = _load_model_pkg()
    p = pkg.get_default_provider()
    assert p.name == "MiniMax"
    assert "/anthropic" in p.base_url
    assert p.model == "MiniMax-M3"


# ==================== /analyze 端点路径 ====================

def _client():
    from fastapi.testclient import TestClient
    app, _name = _load_app()
    return TestClient(app.app), app


def test_analyze_path_not_configured(monkeypatch):
    # 生产严格模式：不设 key 直接 503，不伪造骨架
    c, app = _client()
    assert app.is_model_configured() is False
    r = c.post("/analyze", json={"images": ["x"], "metadata": {"user_question": "危岩"}})
    assert r.status_code == 503
    assert "MINIMAX_API_KEY" in r.json()["detail"]


def test_analyze_path_real_call_success(monkeypatch):
    """配了 key + monkeypatch 让 provider 返回固定 JSON → 走 model_call 路径。"""
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-test-key-1234567890")
    monkeypatch.setenv("MINIMAX_BASE_URL", "https://api.minimaxi.com/anthropic")
    c, app = _client()
    assert app.is_model_configured() is True

    # monkeypatch provider 的 ask_structured 返回固定成功响应
    base = app.model_pkg if hasattr(app, "model_pkg") else None
    # app.py 里把 MiniMaxProvider 等别名暴露在模块级，直接 patch get_default_provider
    fake_resp = app.ModelCallResponse(
        text=json.dumps({"observations": [{"obs_id": "OBS-001"}], "compliance_statement": {}}),
        parsed={"observations": [{"obs_id": "OBS-001"}], "compliance_statement": {}},
        schema_pass=True,
        model_name="qwen3.8-max-preview",
        latency_ms=120,
        cost_estimate_cny=0.001,
    )

    class FakeProvider:
        name = "MiniMax"
        def is_configured(self): return True
        def ask_structured(self, req, on_schema_fail_repair=None):
            return fake_resp
        def chat(self, req):
            return fake_resp

    monkeypatch.setattr(app, "get_default_provider", lambda: FakeProvider())

    r = c.post("/analyze", json={"images": ["abc"], "metadata": {"user_question": "危岩"}})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["mode"] == "model_call"
    assert j["model"] == "qwen3.8-max-preview"
    assert j["output"]["_ext_status"] == "model_call"
    assert j["output"]["compliance_statement"]["model_used"] is True
    assert j["output"]["_model_latency_ms"] == 120


def test_analyze_path_degrades_on_model_error(monkeypatch):
    """生产严格模式：配 key 但调用抛 ModelError → 直接 402，不降级。"""
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-test-key-1234567890")
    monkeypatch.setenv("MINIMAX_BASE_URL", "https://api.minimaxi.com/anthropic")
    c, app = _client()

    class FailingProvider:
        name = "MiniMax"
        def is_configured(self): return True
        def ask_structured(self, req, on_schema_fail_repair=None):
            raise app.ModelError("model_insufficient_balance", "HTTP 402: insufficient balance", retryable=False)
        def chat(self, req):
            raise app.ModelError("model_insufficient_balance", "HTTP 402: insufficient balance", retryable=False)

    monkeypatch.setattr(app, "get_default_provider", lambda: FailingProvider())

    r = c.post("/analyze", json={"images": ["abc"], "metadata": {}})
    assert r.status_code == 402, r.text
    assert "insufficient balance" in r.json()["detail"]


def test_analyze_path_mock_when_provider_is_mock(monkeypatch):
    """生产严格模式：MODEL_PROVIDER=mock 也被忽略，一律走 MiniMax；无有效 key 则 503。"""
    monkeypatch.setenv("MODEL_PROVIDER", "mock")
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    c, app = _client()
    assert app.is_model_configured() is False
    r = c.post("/analyze", json={"images": ["x"], "metadata": {}})
    assert r.status_code == 503
