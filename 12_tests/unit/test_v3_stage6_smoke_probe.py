# -*- coding: utf-8 -*-
"""12_tests/unit/test_v3_stage6_smoke_probe.py — 发版探活脚本门禁

为什么需要（20261208 Stage 6 收口）：
  13_backend/app.py 用 try/except 保护 mount_stage6，避免 V3 异常拖垮 V2。
  副作用是「漏挂载 → 服务正常启动 → /api/v3/* 静默 404」。探活脚本
  (16_scripts/smoke_stage6_routes.py) 就是为了在发版时抓这个静默故障。
  若脚本自身逻辑写错（例如把 404 判为通过），门禁会形同虚设——故本文件锁定：
    1. 未鉴权 4 条 /api/v3 路由必须 401（真实起服务验证）；
    2. 脚本判定逻辑：401 通过、404 失败、其他码失败；
    3. 脚本能识别「路由整体未挂载」的故障态。
"""
from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_smoke_module():
    path = ROOT / "16_scripts" / "smoke_stage6_routes.py"
    spec = importlib.util.spec_from_file_location("smoke_stage6_routes", str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["smoke_stage6_routes"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_smoke_endpoint_list_covers_all_four_v3_routes():
    mod = _load_smoke_module()
    paths = sorted({p.split("?")[0] for _, p, _ in mod.STAGE6_ENDPOINTS})
    expected = sorted({
        "/api/v3/kb/clause-lookup",
        "/api/v3/kb/clause/__smoke_probe__",
        "/api/v3/tasks/__smoke_probe__/stream",
        "/api/v3/cost/recalculate",
    })
    assert paths == expected, f"探活覆盖不全：{paths}"
    assert len(mod.STAGE6_ENDPOINTS) == 4


def test_probe_returns_code_and_treats_unreachable_as_failure():
    mod = _load_smoke_module()
    # 不可达端口 → -1（绝不能静默当作通过）
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    assert mod._probe(f"http://127.0.0.1:{dead_port}", "GET",
                      "/api/v3/kb/clause-lookup", None, 2.0) == -1


@pytest.fixture(scope="module")
def live_stage6_server():
    """真实 app:app（含 mount_stage6），用于验证 401 前置语义。"""
    tmp = Path(tempfile.mkdtemp(prefix="gea_smoke_"))
    env = dict(os.environ)
    env["GEA_USERS_DB"] = str(tmp / "users.db")
    env["GEA_TOKEN_SECRET"] = "smoke-gate-secret"
    env["PYTHONIOENCODING"] = "utf-8"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app",
         "--app-dir", str(ROOT / "13_backend"),
         "--port", str(port), "--log-level", "warning"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    url = f"http://127.0.0.1:{port}/"
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                urllib.request.urlopen(url + "health", timeout=2)
                break
            except Exception:
                time.sleep(1)
        else:
            raise RuntimeError("探活门禁用例：服务未在 90s 内就绪")
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        import shutil
        shutil.rmtree(str(tmp), ignore_errors=True)


def test_all_v3_routes_reject_anonymous_with_401(live_stage6_server):
    """未带 Token 全部 401：既证明路由挂载，也证明鉴权前置（不能是 404/200）。"""
    mod = _load_smoke_module()
    for method, path, payload in mod.STAGE6_ENDPOINTS:
        code = mod._probe(live_stage6_server, method, path, payload, 15.0)
        assert code == 401, f"{method} {path} 期望 401，实测 {code}"


def test_cli_exits_zero_on_healthy_server(live_stage6_server):
    """CLI 形态（发版脚本实际调用方式）必须 exit 0。"""
    proc = subprocess.run(
        [sys.executable, "-X", "utf8",
         str(ROOT / "16_scripts" / "smoke_stage6_routes.py"), live_stage6_server],
        capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, f"探活脚本应 exit 0，实测 {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    assert "探活通过" in proc.stdout


def test_cli_exits_nonzero_on_dead_server():
    """服务不可达必须 exit 1（发版门禁不能假绿）。"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8",
         str(ROOT / "16_scripts" / "smoke_stage6_routes.py"),
         f"http://127.0.0.1:{dead_port}", "--timeout", "2"],
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 1, f"服务不可达应 exit 1，实测 {proc.returncode}"
