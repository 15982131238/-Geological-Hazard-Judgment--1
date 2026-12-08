# -*- coding: utf-8 -*-
"""12_tests/frontend/_asset_sync.py — 静态资源版本校验的共享工具

目的（20261208 Stage 6 收口）：把「版本号具体数字」的真源收敛到
`test_sw_asset_sync.py` 一个文件里。业务测试只应关心
「某个资源是否注册在 index.html 与 SW ASSETS 中，且两处一致」，
不应把 `geohazard-v59` / `?v=2` 这类字面量散布到各业务用例里——
否则每次前端 bump 都要改一堆毫不相关的测试，久了必然漏改或干脆不递增。

本模块只做「与版本号无关」的路径级断言。
"""
from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "14_miniapp" / "static"

_HTML_ASSET_RE = re.compile(r"""(?:src|href)=["'](/static/[^"']+)["']""")
_SW_ASSET_RE = re.compile(r"""["'](/static/[^"']+)["']""")
_CACHE_RE = re.compile(r"""CACHE\s*=\s*["']geohazard-v(\d+)["']""")


def read_asset(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def html_assets(html: str) -> dict[str, str]:
    """index.html 里引用的静态资源 → {'v2_map.js': '30', ...}（同名取首个）。"""
    out: dict[str, str] = {}
    for raw in _HTML_ASSET_RE.findall(html):
        base, _, ver = raw.partition("?v=")
        name = base[len("/static/"):]
        out.setdefault(name, ver)
    return out


def sw_assets(sw: str) -> dict[str, str]:
    """SW ASSETS 数组中的静态资源 → {'v2_map.js': '30', ...}。"""
    out: dict[str, str] = {}
    for raw in _SW_ASSET_RE.findall(sw):
        base, _, ver = raw.partition("?v=")
        name = base[len("/static/"):]
        out.setdefault(name, ver)
    return out


def cache_version(sw: str) -> int:
    m = _CACHE_RE.search(sw)
    assert m, "SW 缺少 const CACHE = 'geohazard-vN'"
    return int(m.group(1))


def version_of(text: str, name: str) -> str:
    """从 index.html 或 SW 文本里取某个资源的版本号字符串（无 ?v= 时为空串）。"""
    pat = re.compile(re.escape("/static/" + name) + r"(?:\?v=(\d+))?")
    m = pat.search(text)
    assert m, f"未找到资源引用：{name}"
    return m.group(1) or ""


def assert_registered_both(name: str, html: str, sw: str) -> None:
    """业务断言：资源必须同时注册在 index.html 与 SW ASSETS，且版本号一致。

    不关心版本号是多少——只关心「两处对得上」（预缓存才命中）。
    版本号格式合法性由 test_sw_asset_sync.py 统一守门。
    """
    hv, sv = version_of(html, name), version_of(sw, name)
    assert hv, f"index.html 未注册 {name}（应带 ?v=N）"
    assert sv, f"SW ASSETS 未注册 {name}（应带 ?v=N）"
    assert hv == sv, (
        f"{name} 版本不一致：index.html ?v={hv} / SW ?v={sv} "
        "（预缓存会错位，改一处必须同步另一处）")
