# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_g3_result_back_button_cleanup.py - G3 收口：⑥结果页冗余返回按钮清理

**变更理由**（删除断言在此登记）：
- ⑥结果页原有两个返回点位记录的入口：顶栏 #resBack（v2_result.js:66，aria-label
  「返回点位」，两个分支常显）与正文底部 #resBackList（原 :130，仅 mine/abandoned
  之外的 box_render 尾段）。两者 onclick 的跳转表达式逐字相同
  `go(point.id ? ('p/' + pid + '/records/' + point.id) : ('p/' + pid + '/map'))`，
  同一路由、同一降级分支（point.id 缺失 → 项目地图），功能完全等价；底部按钮属
  冗余入口，删除后收敛为单一返回出口，与 20_docs/系统使用手册.md:103 只写顶栏
  「← 返回点位」的口径一致。
- 既有 12_tests 对 resBackList / 「返回点位记录」零覆盖（grep 均 exit=1），删除不会
  被任何旧用例抓到；本文件补正向/反向结构断言，防止按钮回流或绑定半删。

**布局不塌陷的把握**（零浏览器静态面，与仓库既有前端测试同口径）：
- #resEdit：class="btn btn--primary map-cta"；.btn 为 display:block;width:100%
  （styles.css:64-67），自身即整宽块。
- #resRerun：class="btn btn--soft map-cta" + 内联 width:100%（v2_result.js:128），
  同样整宽。
- 被删的 #resBackList 是唯一不带 .btn 的按钮（class="btn--soft map-cta"），靠内联
  width:100% 撑宽；styles.css 无 #resBackList 规则、无相邻/兄弟选择器，删除不影响
  余下两个按钮的宽度与堆叠。
"""
from __future__ import annotations

import re
from pathlib import Path

from _asset_sync import assert_cache_valid, assert_registered_both

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """取 `  function <header>...{` 起至同缩进的 `  }` 止（本文件函数均为两空格缩进）。"""
    start = src.index(header)
    m = re.search(re.escape(header) + r".*?\n  \}", src[start:], re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


RESULT = _read("v2_result.js")


def test_bottom_resback_button_and_binding_removed():
    # 按钮 HTML 与 onclick 绑定成对删除：残留任一即失败（半删会抛 TypeError 并被
    # renderResult 的 .catch 吞成「结果加载失败」整页错误卡）
    assert "resBackList" not in RESULT, "冗余按钮 id 不应残留（含 onclick 绑定）"
    assert "返回点位记录" not in RESULT, "冗余按钮文案不应残留"


def test_topbar_resback_retained_with_equivalent_route():
    # 顶栏返回保留：id/aria 与跳转表达式逐字在位
    assert 'id="resBack"' in RESULT and 'aria-label="返回点位"' in RESULT
    assert "$('resBack').onclick = function () {" in RESULT
    route = "('p/' + pid + '/records/' + point.id) : ('p/' + pid + '/map')"
    assert RESULT.count(route) == 1, "返回点位记录的路由表达式应只剩顶栏 resBack 一处"
    # 顶栏在空报告分支之前写入 → 「报告未生成」与「正常结果」两态都常显
    assert RESULT.index('id="resBack"') < RESULT.index("if (!pr || (!pr.emergency_screening")


def test_box_render_has_no_orphan_onclick_bindings():
    # 防半删回归：box_render 内每个按钮绑定（直接 $('id').onclick 或 var x=$('id') 后
    # x.onclick）都必须有同函数内的 id="id" HTML 落点；resBox 是容器（renderResult 建）。
    # 20261213：按钮绑定移入共用的 finishBox（有报告/无报告两种页面共用收尾）。
    # 被 finishBox 绑定的按钮 id：顶栏返回、修改、再次识别、重新识别（无报告页专用）。
    body = _fn_body(RESULT, "function finishBox(pid, taskId, task, h, mine) {")
    box = _fn_body(RESULT, "function box_render(pid, taskId, task, h, mine, abandoned, noReport, canRetry) {")
    draw = _fn_body(RESULT, "function draw(pid, taskId, task) {")
    ops = _fn_body(RESULT, "function resTopOps(mine, abandoned, hasReport) {")
    ids = set(re.findall(r"\$\('([A-Za-z0-9_]+)'\)", body)) - {"resBox"}
    assert ids == {"resBack", "resEdit", "resRerun", "resRetryNow"}, f"finishBox 引用的 id 异常：{sorted(ids)}"
    # 每个被绑定的按钮都必须有对应的 HTML 落点（20261213 起修改/再次识别在标题栏函数
    # resTopOps 里生成）：返回键在 draw() 顶栏，重新识别在 box_render（无报告页专用）
    assert 'id="resBack"' in draw, "顶栏 resBack HTML 应保留在 draw()"
    for bid in ("resEdit", "resRerun"):
        assert f'id="{bid}"' in ops, f"绑定 {bid} 在 resTopOps 内无对应 HTML 落点"
    assert 'id="resRetryNow"' in box, "绑定 resRetryNow 在 box_render 内无对应 HTML 落点"
    # 没有识别结果时标题栏不得出现「修改」（没有内容可改）
    assert "if (!hasReport) return ops;" in ops, "无识别结果时不应生成修改/再次识别"


def test_edit_and_rerun_buttons_keep_full_width_layout():
    # 20261213：修改 / 再次识别从页面底部的整宽按钮移到标题栏右侧。
    # 可点击性由 .res-op 保证：最小高度 44px（触控下限），两个按钮横排、互不挤压。
    assert 'class="res-op" id="resEdit"' in RESULT
    assert 'class="res-op" id="resRerun"' in RESULT
    css = _read("css/v3_result.css")
    op = re.search(r"\.res-op\{([^}]*)\}", css)
    assert op and "min-height:44px" in op.group(1), \
        "标题栏操作按钮最小高度应为 44px（触控下限）"
    shell = _read("styles.css")
    assert "map-topbar__ops{display:flex;gap:6px" in shell, \
        "标题栏操作区应横排并留有间距，两个按钮不互相挤压"
    assert "resBackList" not in shell, "styles.css 不应存在对被删按钮的样式依赖"


def test_version_pins_after_cleanup():
    html = _read("index.html")
    sw = _read("geohazard-sw.js")
    # 只校验「index 与 SW 都注册且版本一致」，版本号真源在 test_sw_asset_sync.py
    assert_registered_both("v2_result.js", html, sw)
    # 20261118 分支C·断言翻转登记：CACHE v48→v49（styles v41→42）为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    # CACHE 版本号具体数值由 test_sw_asset_sync.py 守门；此处只要求格式合法
    assert_cache_valid(sw)   # 只校验 CACHE 格式合法，不锁具体数字
    # 注释链前进到 v43（G1 RCA）；v42 的 G3 收口与 G1 批量/打回修复历史保留；
    # v41 照片区块与 v2_result v5 等已发布历史原文保留
    assert "v43：G1 ⑧批量操作 RCA 修复" in sw
    assert "v44：查询中心底部动作组改随文卡片" in sw
    assert "v42：G3 ⑥结果页删除冗余底部" in sw
    assert "v46：" in sw and "UX 触控热区" in sw, "注释链应前进到 v46（20261117 UX 触控热区）"
    assert "v41：G3 ⑥现场照片区块" in sw and "v2_result v5" in sw
