# -*- coding: utf-8 -*-
"""12_tests/frontend/test_sw_asset_sync.py — 静态资源版本号单一真源

背景（20261208 Stage 6 收口）：
  把 SW CACHE 从 geohazard-v58 升到 v59、v3_result_enhance.js?v=1 升到 ?v=2 时，
  被迫连带修改 8 个毫不相关的业务测试（它们把版本号字面量写死了）。这说明
  「版本号」的真源被散落到了各业务用例里——后续每次改前端都会引发大面积无意义
  Diff，时间久了必然漏改或干脆不递增版本号。

本文件是版本号的**唯一守门人**，职责三条：
  1. CACHE 版本号格式合法（geohazard-vN）；
  2. index.html 引用的每个带版本号资源，必须逐字出现在 SW ASSETS 中（防漏同步）；
  3. SW ASSETS 不得缓存不存在的文件（防死链）。

业务测试只应断言「资源在不在、两处版本对不对得上」（见 _asset_sync.py），
不再关心具体数字。

改前端产物后的正确操作：只改 index.html + geohazard-sw.js 两个文件。
若漏同步，本文件立刻报错，且不再牵连其他业务测试。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
SW = STATIC / "geohazard-sw.js"
INDEX = STATIC / "index.html"

_CACHE_RE = re.compile(r"""CACHE\s*=\s*["']geohazard-v(\d+)["']""")
_HTML_ASSET_RE = re.compile(r"""(?:src|href)=["'](/static/[^"']+)["']""")
_SW_ASSET_RE = re.compile(r"""["'](/static/[^"']+)["']""")


def _assets(text: str, pattern: re.Pattern) -> set[str]:
    """抽取静态资源引用（保留 ?v=N，用于逐字比对）。"""
    return {m for m in pattern.findall(text) if m.startswith("/static/")}


def test_cache_version_format_is_valid():
    sw = SW.read_text(encoding="utf-8")
    m = _CACHE_RE.search(sw)
    assert m, "SW 必须有 `const CACHE = 'geohazard-vN'`（cache-first 下不改版本号永远不更新）"
    assert int(m.group(1)) >= 1, f"CACHE 版本号异常：{m.group(1)}"


def test_index_html_and_sw_assets_in_sync():
    sw_text = SW.read_text(encoding="utf-8")
    html_text = INDEX.read_text(encoding="utf-8")

    html_assets = _assets(html_text, _HTML_ASSET_RE)
    sw_assets = _assets(sw_text, _SW_ASSET_RE)
    assert html_assets, "index.html 应存在 /static/ 资源引用"
    assert sw_assets, "SW ASSETS 应存在 /static/ 资源引用"

    # 只对「带 ?v=N 的版本化资源」做逐字对账：manifest.json / favicon 等无版本
    # 资源不参与 cache-first 版本命中，不应强制登记（也不应因此报错）。
    html_versioned = {a for a in html_assets if "?v=" in a}
    sw_versioned = {a for a in sw_assets if "?v=" in a}

    # index.html 引用的带版本号资源必须 100% 精确出现在 SW 中
    missing_or_mismatch = html_versioned - sw_versioned
    assert not missing_or_mismatch, (
        "HTML 与 SW 资源版本不一致（漏同步会导致预缓存永远命不中）："
        f"{sorted(missing_or_mismatch)}")

    # 反向：SW 不得缓存 index 从未引用的版本化条目（同文件多版本共存会双份下载）
    stale = sw_versioned - html_versioned
    assert not stale, f"SW 缓存了 index 未引用的旧版本条目：{sorted(stale)}"


def test_sw_assets_have_no_dead_links():
    sw_text = SW.read_text(encoding="utf-8")
    for asset in sorted(_assets(sw_text, _SW_ASSET_RE)):
        rel_path = asset.split("?")[0].lstrip("/")
        target = ROOT / "14_miniapp" / rel_path
        assert target.exists(), f"SW 缓存了不存在的文件（死链）：{asset} → {target}"


@pytest.mark.parametrize("name", [
    "js/v3_result_enhance.js",
    "js/v3_workspace.js",
    "js/v3_field_capture.js",
    "css/v3_result.css",
    "css/v3_capture.css",
    "css/v3_theme.css",
    "css/v3_layout.css",
])
def test_stage2_to_6_assets_are_versioned_and_registered(name):
    """Stage 2~6 交付资产必须在 index 与 SW 双处注册且带 ?v=N（防新增文件漏登记）。"""
    sw_text = SW.read_text(encoding="utf-8")
    html_text = INDEX.read_text(encoding="utf-8")
    needle = "/static/" + name
    assert needle in html_text, f"index.html 未引入 {name}"
    assert needle in sw_text, f"SW ASSETS 未登记 {name}（离线预缓存缺失）"

    hv = re.search(re.escape(needle) + r"\?v=(\d+)", html_text)
    sv = re.search(re.escape(needle) + r"\?v=(\d+)", sw_text)
    assert hv, f"index.html 中 {name} 缺 ?v=N 版本参数"
    assert sv, f"SW ASSETS 中 {name} 缺 ?v=N 版本参数"
    assert hv.group(1) == sv.group(1), (
        f"{name} 版本不一致：index ?v={hv.group(1)} / SW ?v={sv.group(1)}")
