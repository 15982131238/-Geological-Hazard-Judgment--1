# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_map_locate_toggle.py - 地图增强：◎回到定位 + 电子|卫星底图切换

用户走查反馈（2026-10-02）：②③地图挪远后回不到自己位置；高德标准底图看地形地貌
不合适。落地口径（受托代定）：
- ②③两屏地图右下角统一控件：◎ 回到我的定位 + 电子|卫星 切换；
- ◎ 只重定位视图与蓝点，不改选点页图钉坐标（③的主定位按钮职责不变）；
- 卫星=高德 webst style=6，与点位入库 GCJ02 同源（无偏移、免密钥）；
- 天地图地形晕渲预留未实装（需用户注册 tk 密钥）。

验收口径：结构测试（读源码断言）+ 人工浏览器验证（◎飞行回位、切换瓦片域名）。
"""
from __future__ import annotations
import sys
from pathlib import Path

from _asset_sync import assert_registered_both

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def test_a1_map_js_has_satellite_layer_and_locate_control():
    src = (STATIC / "v2_map.js").read_text(encoding="utf-8")
    assert "webst0{s}.is.autonavi.com" in src, "应含高德卫星瓦片源（webst style=6）"
    assert "style=6" in src, "卫星图层应使用 style=6 影像"
    assert "btnLocateMe" in src, "◎回到定位按钮 id 应存在"
    assert "回到我的定位" in src, "◎按钮应有中文标题"
    assert "flyTo" in src, "◎点击应飞行回位（flyTo）"
    assert "卫星" in src and "电子" in src, "应有电子|卫星切换文案"


def test_b1_index_and_sw_versions_synced():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    sw = (STATIC / "geohazard-sw.js").read_text(encoding="utf-8")
    # 版本一致性统一由 test_sw_asset_sync.py 守门
    assert_registered_both("v2_map.js", html, sw)
    # index 与 SW 的 v2_map 版本必须逐字一致（防预缓存错位）
    assert html.split("v2_map.js?")[1].split('"')[0] == sw.split("v2_map.js?")[1].split("'")[0]


def test_c1_satellite_same_datum_no_offset():
    """卫星与电子同用高德 GCJ02 瓦片（webst/webrd 均为 GCJ02），点位不偏移。"""
    src = (STATIC / "v2_map.js").read_text(encoding="utf-8")
    assert "webst0" in src and "webrd0" in src, "两种底图均应来自高德（GCJ02 同源）"
    assert "wgs84ToGcj02" in src, "浏览器定位仍须经 wgs84→GCJ02 转换后上图"
