#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
13_backend/run_server.py - 启动 FastAPI 后端

改进点（相对旧版）：
1. 用 backend.host / backend.port 的缩进感知解析替代脆弱的"行首 host:/port:"匹配；
2. 启动前自动创建运行时目录（11_runtime/{cache,data,logs} 等），消除配置漂移；
3. 启动前加载 17_config/.env（若存在），让 .env 里的 MINIMAX_API_KEY 等生效。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CONFIG = ROOT / "17_config" / "config.yaml"


def _parse_backend_yaml(path: Path) -> tuple[str, int]:
    """从 config.yaml 解析 backend.host 与 backend.port。
    缩进感知：只读 backend: 块下的 host/port，避免误匹配。
    """
    host, port = "127.0.0.1", 8765
    if not path.exists():
        return host, port
    in_backend = False
    backend_indent = -1
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent == 0:
            in_backend = raw.rstrip().endswith("backend:") or raw.rstrip() == "backend:"
            backend_indent = indent
            continue
        if not in_backend:
            continue
        line = raw.strip()
        if line.startswith("host:"):
            host = line.split(":", 1)[1].strip()
        elif line.startswith("port:"):
            try:
                port = int(line.split(":", 1)[1].strip())
            except ValueError:
                pass
    return host, port


def _load_dotenv_if_present() -> None:
    """加载密钥配置到环境变量（不覆盖已设置的）。

    查找顺序（第一个存在的生效）：
      1. 环境变量已直接设置 → 用环境变量（最高优先级，下面不覆盖）
      2. 用户主目录 ~/.geohazard_env  ← 推荐：密钥放项目树之外，避免入库/进 release
      3. 17_config/.env              ← 兼容旧用法；但项目安全测试禁止此文件入库

    仅做最小解析：忽略注释与空行，不处理引号/多行值。
    """
    candidates = [
        Path.home() / ".geohazard_env",
        ROOT / "17_config" / ".env",
    ]
    env_path = next((p for p in candidates if p.exists()), None)
    if env_path is None:
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if key and key not in os.environ:
            os.environ[key] = value


def _ensure_runtime_dirs() -> None:
    """启动前创建 config.yaml 中 paths.* 引用的运行时目录（若缺失）。"""
    candidates = [
        "11_runtime/cache",
        "11_runtime/data",
        "11_runtime/logs",
        "10_audit/traces",
    ]
    for rel in candidates:
        (ROOT / rel).mkdir(parents=True, exist_ok=True)


def main() -> None:
    _load_dotenv_if_present()
    _ensure_runtime_dirs()

    host, port = _parse_backend_yaml(CONFIG)

    import uvicorn
    from importlib import util as _u
    spec = _u.spec_from_file_location("app", str(ROOT / "13_backend" / "app.py"))
    app = _u.module_from_spec(spec)
    sys.modules["app"] = app
    spec.loader.exec_module(app)

    print(f"Starting {app.app.title} v{app.PROJECT_VERSION} on http://{host}:{port}")
    print(f"  model_configured = {app.is_model_configured()}")
    uvicorn.run(app.app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
