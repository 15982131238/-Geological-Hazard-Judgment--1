# -*- coding: utf-8 -*-
"""16_scripts/smoke_stage6_routes.py — 发版冒烟：Stage 6 /api/v3 路由探活

背景（20261208 Stage 6 收口）：
  13_backend/app.py 用 try/except 保护 mount_stage6(app)，防止 V3 异常拖垮 V2，
  这个设计是对的。但副作用是：万一线上环境漏装依赖或路径变化，服务会正常启动，
  仅日志里打一行 WARNING，而所有 /api/v3/* 静默返回 404——线上功能整体消失但
  健康检查依然 OK。

本脚本做一条极轻的探活断言：**未带 Token** 请求 /api/v3/kb/clause-lookup，
必须返回 401（鉴权前置），绝不能是 404（路由未挂载）。

为什么用 401 而不是 200：401 证明「路由存在且鉴权生效」两件事同时成立；
200 会要求带 Token，404 则正是要抓的故障态。

用法：
    python 16_scripts/smoke_stage6_routes.py                 # 默认 http://127.0.0.1:8000
    python 16_scripts/smoke_stage6_routes.py http://host:port
    python 16_scripts/smoke_stage6_routes.py --base-url http://127.0.0.1:1003

退出码：0 = 通过；1 = 路由未挂载或服务不可达（可直接用于 CI/发版门禁）。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

# Stage 6 全部 4 条 /api/v3 路由：(method, path, payload)
STAGE6_ENDPOINTS = [
    ("GET", "/api/v3/kb/clause-lookup?q=GB/T%2040112", None),
    ("GET", "/api/v3/kb/clause/__smoke_probe__", None),
    ("GET", "/api/v3/tasks/__smoke_probe__/stream", None),
    ("POST", "/api/v3/cost/recalculate", {"field_parameters": {}}),
]


def _probe(base_url: str, method: str, path: str, payload: dict | None,
           timeout: float) -> int:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base_url.rstrip("/") + path, method=method, data=body,
        headers={"Content-Type": "application/json"} if payload is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception as exc:  # noqa: BLE001 - 连接失败要如实报告，不能当通过
        print(f"  [ERR] {method} {path} -> {type(exc).__name__}: {exc}")
        return -1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage 6 /api/v3 路由发版探活")
    parser.add_argument("base_url", nargs="?", default="http://127.0.0.1:8000",
                        help="服务基地址（默认 http://127.0.0.1:8000）")
    parser.add_argument("--base-url", dest="base_url_opt", default=None,
                        help="同位置参数，显式命名形式")
    parser.add_argument("--timeout", type=float, default=10.0, help="单请求超时秒数")
    args = parser.parse_args(argv)
    base_url = args.base_url_opt or args.base_url

    print(f"Stage 6 路由探活：{base_url}")
    failures: list[str] = []
    for method, path, payload in STAGE6_ENDPOINTS:
        code = _probe(base_url, method, path, payload, args.timeout)
        ok = code == 401
        mark = "OK  " if ok else "FAIL"
        print(f"  [{mark}] {method:4s} {path} -> HTTP {code} (期望 401)")
        if not ok:
            if code == 404:
                failures.append(f"{method} {path}: 路由未挂载（404）——"
                                "检查 mount_stage6 是否被 app.py 的 try/except 吞掉")
            elif code == -1:
                failures.append(f"{method} {path}: 服务不可达")
            else:
                failures.append(f"{method} {path}: 期望 401，实测 {code}（鉴权可能被绕过）")

    if failures:
        print("\n探活失败：")
        for f in failures:
            print("  - " + f)
        return 1

    print(f"\n全部 {len(STAGE6_ENDPOINTS)} 条 /api/v3 路由探活通过（401 前置，无静默 404）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
