# -*- coding: utf-8 -*-
"""
12_tests/frontend/conftest.py - 前端测试公共 fixture

server_url：独立测试服务（uvicorn 随机端口，不影响正式 1003 服务）
browser：Playwright + 本机 Chrome（headless）

说明：两个前端测试文件共用一份 session fixture，
避免同名 fixture 定义冲突（pytest 同名覆盖问题）。
"""
from __future__ import annotations

import atexit
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pytest.importorskip("playwright")

# uvicorn 子进程隔离（评审 #18）：conftest 的 sqlite3.connect 重定向只覆盖 pytest
# 主进程，子进程导入期 authm.init_db / W2 起 _migrate 补列会直连现网 users 库。
# 经 env 覆盖入口（auth_module GEA_USERS_DB，配置清单 9.6 GEA_* 口径）把子进程
# 的 users 库落点指向测试临时库；GEA_TOKEN_SECRET 继承根 conftest 设置的测试密钥。
_SUB_USERS_DIR = Path(tempfile.mkdtemp(prefix="gea_frontend_users_"))
atexit.register(shutil.rmtree, str(_SUB_USERS_DIR), ignore_errors=True)


def _subprocess_env() -> dict:
    env = dict(os.environ)
    env["GEA_USERS_DB"] = str(_SUB_USERS_DIR / "users.db")
    return env


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ====== 套件级运行时产物清理（20261208 Stage 6 收口）======
# 根 conftest 的 _clean_runtime_products 已按层级排除本套件（逐测清盘会删掉
# 本套件长生命周期任务，导致混跑 404）。因此本套件必须自己收口：session 开始时
# 记录 17_运行数据 快照，session 结束后删除本套件新增的产物（只删「新增」，
# 目录里既有产物不动），保证跑完 git status --porcelain 依然干净。
_RUNTIME_DIRS = [ROOT / "17_运行数据" / d for d in ("tasks", "uploads", "review")]


def _snapshot_runtime() -> dict:
    return {d: ({p for p in d.rglob("*")} if d.exists() else set()) for d in _RUNTIME_DIRS}


@pytest.fixture(scope="session", autouse=True)
def _frontend_runtime_cleanup():
    before = _snapshot_runtime()
    yield
    for d, known in before.items():
        if not d.exists():
            continue
        for p in sorted(d.rglob("*"), reverse=True):
            if p in known:
                continue
            try:
                if p.is_file() or p.is_symlink():
                    p.unlink()
                elif p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
            except OSError:
                pass


def _start_server_once():
    """在随机空闲端口上启动一次测试服务，返回 (proc, url)。"""
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app", "--app-dir", str(ROOT / "13_backend"),
         "--port", str(port), "--log-level", "warning"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env=_subprocess_env(),
    )
    return proc, f"http://127.0.0.1:{port}/"


@pytest.fixture(scope="session")
def server_url():
    """启动测试服务并等待就绪。

    _free_port() 先占一个端口读出编号再释放，之后服务才去绑定它；这之间端口
    可能被别的进程（例如刚结束的上一份测试的服务）占用，服务会直接退出，
    表现为用例报「端口只允许使用一次」（WinError 10048）。服务在就绪前退出
    时换一个端口重试，而不是让整份用例失败。
    """
    import urllib.request

    proc = None
    url = ""
    last_err = None
    for _attempt in range(5):
        proc, url = _start_server_once()
        deadline = time.time() + 60
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                last_err = f"测试服务启动后即退出（退出码 {proc.returncode}，端口可能被占用）"
                break
            try:
                urllib.request.urlopen(url + "health", timeout=2)
                ready = True
                break
            except Exception:
                time.sleep(1)
        if ready:
            break
        # 释放干净再换端口；给系统一点时间回收上一个端口
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        time.sleep(1.5)
    else:
        raise RuntimeError(f"测试服务未能启动：{last_err}")
    try:
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        # 前端测试统一游客模式：页面加载前注入标记，auth_ui.js 检测后直接进主界面。
        #
        # serviceWorkers="block"（20261209 Stage 6 收口）：SW activate 已带
        # clients.claim()（生产上修「旧页面+新缓存」混搭）。一旦 SW 接管页面，
        # 请求改由 SW 上下文发出，Playwright 的 page.route 拦截对全部请求失效
        # （实测 ux5b 审批计数路由不再触发、g1/w2 批量模拟失败路由也被旁路），
        # 而 frontend 套件几十处 page.route 是行为断言的根基。SW 的缓存行为
        # 不在本套件断言面内（版本一致性走静态检查 test_sw_asset_sync.py），
        # 因此测试上下文一律禁用 SW，套件确定性更强。
        _orig_new_page = b.new_page
        def new_page(*a, **kw):
            kw["service_workers"] = "block"
            ctx = b.new_context(**kw)
            pg = ctx.new_page()
            pg.add_init_script("try{localStorage.setItem('ghz_guest','1')}catch(e){}")
            return pg
        b.new_page = new_page
        yield b
        b.close()
