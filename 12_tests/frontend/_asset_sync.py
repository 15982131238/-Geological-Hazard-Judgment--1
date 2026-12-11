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
    """取某个资源在文本中的版本号。

    要求该资源在文本中**恰好被引用一次且带数字版本号**。原实现用 re.search
    只看第一个匹配，所以「v33 标签在前、残留的 v32 标签在后」会被放行
    （20261211 独立审计实测）。现在列出全部引用并断言唯一。

    匹配范围限定为带引号的完整引用（"…" 或 '…'），因此注释里没加引号的
    路径不会误伤；SW 的 ASSETS 条目与 index 的属性值都满足这个形态。
    """
    pat = re.compile(
        r"""(["'])/static/""" + re.escape(name) + r"""(?:\?v=([^"'\s]*))?\1""")
    refs = pat.findall(text)
    assert refs, f"未找到资源引用：{name}（应带 ?v=N）"
    assert len(refs) == 1, (
        f"{name} 被引用了 {len(refs)} 次（版本 {[v for _, v in refs]}），"
        "同一资产只允许一个版本化引用（残留旧标签会让缓存命中错位）")
    ver = refs[0][1]
    assert ver, f"{name} 的引用缺少 ?v=N"
    assert ver.isdigit(), f"{name} 的版本号格式非法：?v={ver}（应为纯数字）"
    return ver


def _pos_of(text: str, name: str) -> int:
    """资源在 index.html 中的挂载位置（按 src=/href= 标签取，与版本号无关）。

    原实现用纯文本 find 取首次出现，文件开头一句提到该路径的注释就会被
    当成挂载点（20261211 独立审计实测：可让错误的加载顺序通过，也可让
    正确的顺序失败）。改为只认 `src="/static/…"` / `href="/static/…"`。
    """
    pat = re.compile(
        r"""(?:src|href)=["']/static/""" + re.escape(name) + r"""(?:\?v=[^"']*)?["']""")
    ms = list(pat.finditer(text))
    assert ms, f"index.html 未挂载 {name}（应为 src= 或 href= 的 /static/ 引用）"
    assert len(ms) == 1, f"{name} 在 index.html 中被挂载了 {len(ms)} 次"
    return ms[0].start()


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
    """B. 加载顺序断言——按 src=/href= 标签位置比较，完全不依赖版本号。

    原写法 `i["app.js?v=31"] < i["v2_capture.js?v=8"]` 把版本号当字典键，
    bump 一次就全红。改为按资源的挂载标签位置比较（_pos_of 只认
    src=/href=，注释里提到的路径不算挂载）。
    """
    positions = [(n, _pos_of(html, n)) for n in names]
    ordered = [n for n, _ in sorted(positions, key=lambda x: x[1])]
    assert ordered == list(names), (
        f"加载顺序错误：期望 {list(names)}，实际 {ordered}")


# ---------------------------------------------------------------- 意图 C

def assert_no_stale_versions(html: str, sw: str) -> None:
    """C. 任何资产在 index 与 SW 中合计只允许出现一个版本。

    取代原 `assert 'styles.css?v=27' not in html` 这类写法——后者在版本推进后
    恒为真，是伪装成守卫的死代码。

    实现要点（20261211 独立审计实测后的修正）：首版用 `{**h, **s}` 合并两个
    字典，同名键只保留 SW 的列表，index 侧的旧版本标签被整体丢弃，于是
    「index 里 v33 标签在前、残留的 v32 标签在后」会被放行。这里改成真正的
    列表拼接：index 与 SW 的全部版本放在一起，只允许一个非空版本。
    """
    h, s = html_assets(html), sw_assets(sw)
    problems: dict[str, dict] = {}
    for name in sorted(h.keys() | s.keys()):
        all_versions = list(h.get(name, [])) + list(s.get(name, []))
        if not all_versions:
            continue
        distinct = {v for v in all_versions if v}
        if len(distinct) > 1 or (len(distinct) == 1 and any(not v for v in all_versions)):
            problems[name] = {"index": h.get(name, []), "sw": s.get(name, [])}
    assert not problems, (
        f"同一资产出现了多个版本（或带版本与不带版本的引用并存），陈旧引用未清理：{problems}")


# ---------------------------------------------------------------- 意图 D

def assert_cache_valid(sw: str) -> int:
    """D. CACHE 版本号格式合法且为正整数；返回版本号供调用方按需做下界判断。"""
    v = cache_version(sw)
    assert v >= 1, f"CACHE 版本号异常：v{v}"
    return v
