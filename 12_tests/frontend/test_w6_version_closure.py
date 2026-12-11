# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w6_version_closure.py - W6 回归收口：SW/?v= 版本闭环双向对账（读文件即判定）

W6 收口的持久化断言。此前各工单的结构测试只做 **index→ASSETS 单向**核对（W2/W3/W4/W5
四个文件各自验过），收不住另一类失效模式：ASSETS 残留旧版本条目（cache-first 下永远
命不中 index 的版本化请求，预缓存形同虚设且装满旧资源）。本文件补：
- **反向逐字对账**：geohazard-sw.js ASSETS 中每个带 ?v= 的条目必须逐字出现在
  index.html（双向集合相等=版本收口闭环，工单验收 3）
- 无版本 ASSETS 条目（背景图/图标）必须真实落盘且字节>0——install 阶段 addAll 对
  缺失文件整体失败，PWA 离线兜底全灭（D9 前提）
- CACHE 名越过工单基线：geohazard-v\\d+ 且版本号 ≥5（工单基线 v4 为 W1 前值，只许
  前进不许回退）；index 不得残留 W1 前值版本（styles v27/auth_ui v13）
- 新文件无 wx. 小程序 API 残留（工单验收 2；wgs84.js:5 注释引用 wx.getLocation 属
  文档说明——剔除注释行后判定，与 CDN 色值同款口径）

版本号字面值不锁定（W1-W6 每轮 bump，按「以代码现状为准核对完整性」口径——逐字
一致性是收口不变量，具体数字随评审修复自然前进）。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


# ====== 版本收口闭环：index ↔ ASSETS 双向逐字一致 ======

def test_sw_assets_bidirectional_verbatim_closure():
    html = _read("index.html")
    sw = _read("geohazard-sw.js")
    index_refs = set(re.findall(r'(?:src|href)="(/static/[^"]+\?v=\d+)"', html))
    sw_refs = set(re.findall(r"'(/static/[^']+\?v=\d+)'", sw))
    assert index_refs, "index.html 应存在版本化静态引用"
    assert sw_refs, "SW ASSETS 应存在带版本条目"
    # 正向（各工单已测，收口复述）：index 每个引用都在 ASSETS
    missing_in_sw = index_refs - sw_refs
    assert not missing_in_sw, f"index 引用未入 SW 预缓存：{sorted(missing_in_sw)}"
    # 反向（W6 收口新增）：ASSETS 每个带版本条目都逐字对应 index 当前引用——
    # 残留旧版本条目 = 预缓存命中不了任何请求 + CACHE 版本虚高
    stale_in_sw = sw_refs - index_refs
    assert not stale_in_sw, f"SW ASSETS 残留 index 已不存在的旧版本条目：{sorted(stale_in_sw)}"
    # 数量一致（W6 评审 #6：不锁字面值，两侧相等即闭环——新增版本化文件无需手改此数）
    assert (len(index_refs) == len(sw_refs),
            f"版本化引用数应两侧相等：index={len(index_refs)} sw={len(sw_refs)}")
    # 工单点名资产全部在册（leaflet 库 + 国测局算法 + 全部 v2 屏）
    for path in ("/static/assets/leaflet/leaflet.js?v=", "/static/assets/leaflet/leaflet.css?v=",
                 "/static/levels.js?v=", "/static/wgs84.js?v="):
        assert any(r.startswith(path) for r in sw_refs), f"工单点名资产缺 {path}*"
    assert sum(1 for r in sw_refs if "/v2_" in r) == 8, \
        "8 个 v2_* 屏/调度文件（map/capture/result/edit/export/ui/members/invite）应全部在册"


def test_sw_unversioned_assets_exist_on_disk():
    """install 阶段 addAll 对缺失文件整体失败：无版本条目必须真实落盘。"""
    sw = _read("geohazard-sw.js")
    unversioned = re.findall(r"'(/static/[^'?]+)'", sw)
    assert unversioned, "ASSETS 应含无版本条目（背景图/图标）"
    for path in unversioned:
        f = STATIC / Path(path).relative_to("/static")
        assert f.is_file() and f.stat().st_size > 0, f"SW 预缓存目标缺失：{path}"


def test_cache_version_beyond_w1_baseline_and_no_stale_refs():
    sw = _read("geohazard-sw.js")
    html = _read("index.html")
    m = re.search(r"const CACHE = 'geohazard-v(\d+)'", sw)
    assert m, "CACHE 名应为 geohazard-vN 形态"
    assert int(m.group(1)) >= 5, \
        f"CACHE 版本号应越过工单基线 v4（W1 前值），当前 v{m.group(1)}"
    # 20261211 结构化修复：原断言为 `assert 'styles.css?v=27' not in html`——
    # styles.css 早已是 v47、auth_ui 是 v28，该条件恒为真，是伪装成守卫的死代码
    # （永远不可能失败，也永远检不出「陈旧版本引用」这个真实风险）。
    # 换成通用断言：任何资产在 index/SW 各只允许一个版本，且两侧必须相同。
    from _asset_sync import assert_no_stale_versions
    assert_no_stale_versions(html, sw)


def test_no_wx_miniprogram_api_in_code_lines():
    """工单验收 2：新文件无 wx. 小程序 API 残留（代码行口径；wgs84.js:5 头注释
    「对应小程序 wx.getLocation 的语义」属文档说明，剔除注释行后判定）。"""
    for f in sorted(STATIC.glob("*.js")):
        code_only = "\n".join(l for l in f.read_text(encoding="utf-8", errors="ignore").splitlines()
            if not l.strip().startswith(("//", "/*", "*")))
        assert not re.search(r"\bwx\.", code_only), \
            f"{f.name} 代码行残留 wx. 小程序 API（web 版不得依赖小程序运行时）"
