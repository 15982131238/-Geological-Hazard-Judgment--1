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
    route = "go(point.id ? ('p/' + pid + '/records/' + point.id) : ('p/' + pid + '/map'));"
    assert RESULT.count(route) == 1, "返回点位记录的路由表达式应只剩顶栏 resBack 一处"
    # 顶栏在空报告分支之前写入 → 「报告未生成」与「正常结果」两态都常显
    assert RESULT.index('id="resBack"') < RESULT.index("if (!pr || (!pr.emergency_screening")


def test_box_render_has_no_orphan_onclick_bindings():
    # 防半删回归：box_render 内每个按钮绑定（直接 $('id').onclick 或 var x=$('id') 后
    # x.onclick）都必须有同函数内的 id="id" HTML 落点；resBox 是容器（renderResult 建）。
    body = _fn_body(RESULT, "function box_render(pid, taskId, task, h, mine, abandoned) {")
    draw = _fn_body(RESULT, "function draw(pid, taskId, task) {")
    ids = set(re.findall(r"\$\('([A-Za-z0-9_]+)'\)", body)) - {"resBox"}
    assert ids == {"resBack", "resEdit", "resRerun"}, f"box_render 引用的 id 异常：{sorted(ids)}"
    # resBack 的 HTML 在 draw() 顶栏（两分支共用 h 前缀），resEdit/resRerun 在 box_render
    assert 'id="resBack"' in draw, "顶栏 resBack HTML 应保留在 draw()"
    for bid in ("resEdit", "resRerun"):
        assert f'id="{bid}"' in body, f"绑定 {bid} 在 box_render 内无对应 HTML 落点"


def test_edit_and_rerun_buttons_keep_full_width_layout():
    # 修改 / 再次识别均带 .btn（block + width:100%），且无 CSS 依赖被删按钮
    assert 'class="btn btn--primary map-cta" id="resEdit"' in RESULT
    assert 'class="btn btn--soft map-cta" id="resRerun" style="width:100%"' in RESULT
    css = _read("styles.css")
    btn = re.search(r"\.btn\{([^}]*)\}", css)
    assert btn and "display:block" in btn.group(1) and "width:100%" in btn.group(1), \
        ".btn 应为整宽块，修改/再次识别按钮不依赖相邻元素撑宽"
    assert "resBackList" not in css, "styles.css 不应存在对被删按钮的样式依赖"
    assert ".map-cta{margin-top:0}" in css


def test_version_pins_after_cleanup():
    html = _read("index.html")
    sw = _read("geohazard-sw.js")
    assert 'v2_result.js?v=9' in html, "index.html 应 bump v2_result.js?v=9（删冗余返回按钮）"
    assert "'/static/v2_result.js?v=9'" in sw, "SW ASSETS 应逐字同步 v2_result v6"
    # 20261118 分支C·断言翻转登记：CACHE v48→v49（styles v41→42）为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    assert "const CACHE = 'geohazard-v59';" in sw, "CACHE 应 bump 到 v49（20261118 分支C·UX：顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 42→44）"
    # 注释链前进到 v43（G1 RCA）；v42 的 G3 收口与 G1 批量/打回修复历史保留；
    # v41 照片区块与 v2_result v5 等已发布历史原文保留
    assert "v43：G1 ⑧批量操作 RCA 修复" in sw
    assert "v44：查询中心底部动作组改随文卡片" in sw
    assert "v42：G3 ⑥结果页删除冗余底部" in sw
    assert "v46：" in sw and "UX 触控热区" in sw, "注释链应前进到 v46（20261117 UX 触控热区）"
    assert "v60：" not in sw, "不得残留更晚的中间态（20261208 Stage 6 终审登记：v59 为 Stage 6 终审实机修复 bump（v3_result_enhance js v2——annotations 契约归一化/复核人 None 兜底/留痕卡去重/隐藏显示按钮；v3_stage6_routes 复核人姓名修复）合法 bump，哨兵顺延到 v60；上一轮 v58 为 Stage 6 过程透明流+图文联动 bump）"
    assert "v41：G3 ⑥现场照片区块" in sw and "v2_result v5" in sw
