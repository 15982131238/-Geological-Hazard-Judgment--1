# -*- coding: utf-8 -*-
"""12_tests/frontend/_asset_sync.py — 静态资源契约的共享断言工具

背景（20261208 Stage 6 收口 → 20261210 结构化重构）：
  历史上各业务测试用「版本号字面量」当断言钥匙，于是每次前端 bump 都要连带
  改十几个毫不相关的测试文件。20261210 审计发现残余 23 处硬编码分布在 6 个
  文件，且混着 4 种完全不同的断言意图——必须按意图拆分，否则「解耦」只是把
  版本号从 A 文件挪到 B 文件。

四种意图与对应断言（全部与具体版本号无关）：
  A. 「资源是否挂载」        → assert_registered_both(name, html, sw)
  B. 「加载顺序是否正确」     → assert_load_order(html, [names...])
  C. 「是否残留陈旧版本引用」 → assert_no_stale_versions(html, sw)
  D. 「CACHE 版本号是否合法」 → cache_version(sw) / assert_cache_valid(sw)

版本号「具体数字」的真源只有一个：test_sw_asset_sync.py。改前端产物时只需动
index.html + geohazard-sw.js 两个文件；漏同步由本模块的断言立刻报错。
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


# ---------------------------------------------------------------- 解析层

def _asset_map(text: str, pattern: re.Pattern) -> dict[str, list[str]]:
    """资源名 → 该名出现过的所有版本号（保留重复，用于检出同资产多版本）。"""
    out: dict[str, list[str]] = {}
    for raw in pattern.findall(text):
        base, _, ver = raw.partition("?v=")
        name = base[len("/static/"):]
        out.setdefault(name, []).append(ver)
    return out


def html_assets(html: str) -> dict[str, list[str]]:
    """index.html 引用的静态资源 → {'v2_map.js': ['32'], ...}（全部版本）。"""
    return _asset_map(html, _HTML_ASSET_RE)


def sw_assets(sw: str) -> dict[str, list[str]]:
    """SW ASSETS 中的静态资源 → {'v2_map.js': ['32'], ...}（全部版本）。"""
    return _asset_map(sw, _SW_ASSET_RE)


def cache_version(sw: str) -> int:
    m = _CACHE_RE.search(sw)
    assert m, "SW 缺少 const CACHE = 'geohazard-vN'"
    return int(m.group(1))


def version_of(text: str, name: str) -> str:
    """取某个资源在文本中的版本号（无 ?v= 时为空串）。"""
    pat = re.compile(re.escape("/static/" + name) + r"(?:\?v=(\d+))?")
    m = pat.search(text)
    assert m, f"未找到资源引用：{name}"
    return m.group(1) or ""


def _pos_of(text: str, name: str) -> int:
    """资源在文本中的首次出现位置（忽略 ?v=N，与版本号无关）。"""
    idx = text.find("/static/" + name)
    assert idx >= 0, f"未找到资源引用：{name}"
    return idx


# ---------------------------------------------------------------- 意图 A

def assert_registered_both(name: str, html: str, sw: str) -> None:
    """A. 资源必须同时注册在 index.html 与 SW ASSETS，且两处版本一致。

    不关心版本号是多少——只关心「两处对得上」（cache-first 下预缓存才命中）。
    """
    hv, sv = version_of(html, name), version_of(sw, name)
    assert hv, f"index.html 未注册 {name}（应带 ?v=N）"
    assert sv, f"SW ASSETS 未注册 {name}（应带 ?v=N）"
    assert hv == sv, (
        f"{name} 版本不一致：index.html ?v={hv} / SW ?v={sv} "
        "（预缓存会错位，改一处必须同步另一处）")


# ---------------------------------------------------------------- 意图 B

def assert_load_order(html: str, names: list[str]) -> None:
    """B. 加载顺序断言——按路径位置比较，完全不依赖版本号。

    原写法 `i["app.js?v=31"] < i["v2_capture.js?v=8"]` 把版本号当字典键，
    bump 一次就全红。改为按资源路径首次出现位置比较。
    """
    positions = [(n, _pos_of(html, n)) for n in names]
    ordered = [n for n, _ in sorted(positions, key=lambda x: x[1])]
    assert ordered == list(names), (
        f"加载顺序错误：期望 {list(names)}，实际 {ordered}")


# ---------------------------------------------------------------- 意图 C

def assert_no_stale_versions(html: str, sw: str) -> None:
    """C. 不得存在「同资产多版本」或「index/SW 版本分叉」。

    取代原 `assert 'styles.css?v=27' not in html` 这类写法——后者在版本推进后
    恒为真（20261210 审计确认 styles.css 已是 v47，该断言永不可能失败），
    是伪装成守卫的死代码。本断言是通用的：任何资产在 index/SW 各只允许一个
    版本，且两侧必须相同。
    """
    h, s = html_assets(html), sw_assets(sw)

    multi = {n: v for n, v in {**h, **s}.items() if len(set(v)) > 1}
    assert not multi, f"同资产出现多个版本（陈旧引用未清理）：{multi}"

    for name, hvers in h.items():
        if not hvers or not hvers[0]:
            continue
        svers = s.get(name)
        if not svers:
            continue  # 未纳入预缓存的资产（如 manifest.json）不追究
        assert hvers[0] == svers[0], (
            f"{name} 版本分叉：index ?v={hvers[0]} / SW ?v={svers[0]}")


# ---------------------------------------------------------------- 意图 D

def assert_cache_valid(sw: str) -> int:
    """D. CACHE 版本号格式合法且为正整数；返回版本号供调用方按需做下界判断。"""
    v = cache_version(sw)
    assert v >= 1, f"CACHE 版本号异常：v{v}"
    return v
