#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""16_scripts/run_https_lan.py - 局域网 HTTPS 入口（手机真机 GPS 定位验证用）

背景：手机浏览器只对 HTTPS 页面开放定位 API（geolocation），http://192.168.x.x
会被直接禁用。本脚本用自签名证书把同一套后端挂到局域网 HTTPS（默认 10443），
手机连同一 WiFi 访问 https://<本机IP>:10443 即可用真 GPS 定位（浏览器会提示
证书不受信任，属于自签名正常现象，选择「继续访问」即可）。

用法：python 16_scripts/run_https_lan.py
红线：密钥仍走 17_config/.env / ~/.geohazard_env 加载链，不新增任何密钥落点。
证书与私钥仅为本机开发/演示用途，生成于 17_config/ssl_dev/。
"""
import os
import ssl
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "13_backend"))

HOST = "0.0.0.0"
PORT = 10443
SSL_DIR = ROOT / "17_config" / "ssl_dev"
CERT = SSL_DIR / "lan_cert.pem"
KEY = SSL_DIR / "lan_key.pem"


def _ensure_cert() -> None:
    if CERT.exists() and KEY.exists():
        return
    SSL_DIR.mkdir(parents=True, exist_ok=True)
    import subprocess
    openssl = None
    candidates = ["openssl"]
    # Git for Windows 常见安装位（经环境变量拼装，禁止硬编码盘符——可移植性红线）
    for pf in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if pf:
            candidates.append(os.path.join(pf, "Git", "usr", "bin", "openssl.exe"))
            candidates.append(os.path.join(pf, "Git", "mingw64", "bin", "openssl.exe"))
    for cand in candidates:
        try:
            subprocess.run([cand, "version"], capture_output=True, check=True)
            openssl = cand
            break
        except Exception:
            continue
    if not openssl:
        print("未找到 openssl，无法生成自签名证书。请安装 Git for Windows 后重试。")
        sys.exit(1)
    subprocess.run([
        openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(KEY), "-out", str(CERT), "-days", "3650",
        "-subj", "/CN=geohazard-lan",
        "-addext", "subjectAltName=IP:192.168.171.5,IP:127.0.0.1,DNS:localhost",
    ], check=True)
    print(f"自签名证书已生成：{CERT}")


def _load_dotenv_if_present() -> None:
    # 与 run_server.py 同口径：环境变量 > ~/.geohazard_env > 17_config/.env
    candidates = [Path.home() / ".geohazard_env", ROOT / "17_config" / ".env"]
    for p in candidates:
        if not p.exists():
            continue
        for raw in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        break


def main() -> None:
    _load_dotenv_if_present()
    _ensure_cert()

    for rel in ("11_runtime/cache", "11_runtime/data", "11_runtime/logs"):
        (ROOT / rel).mkdir(parents=True, exist_ok=True)

    import uvicorn
    from importlib import util as _u
    spec = _u.spec_from_file_location("app", str(ROOT / "13_backend" / "app.py"))
    app = _u.module_from_spec(spec)
    sys.modules["app"] = app
    spec.loader.exec_module(app)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(CERT), str(KEY))

    print(f"Starting {app.app.title} (HTTPS LAN) on https://0.0.0.0:{PORT}")
    print("手机请访问：https://192.168.171.5:10443 （首次提示证书不受信任 → 继续访问）")
    print(f"  model_configured = {app.is_model_configured()}")
    uvicorn.run(app.app, host=HOST, port=PORT, log_level="info", ssl_certfile=str(CERT), ssl_keyfile=str(KEY))


if __name__ == "__main__":
    main()
