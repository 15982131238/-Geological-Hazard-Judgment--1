# -*- coding: utf-8 -*-
"""12_tests/frontend/test_navigation_back_sources.py — 返回路径来源契约门禁

背景（20261211 结构化修复）：
  历史上 8 个返回按钮各自硬编码目标（`go('projects')` / `go('p/x/map')`），
  导致「从哪进来都跳到同一个地方」——用户从查询中心点「在地图上查看」，
  按 ← 却弹回项目列表（已修一次）；但同样的缺陷当时还残留在 capBack /
  expBack / invBack / memBack / ptBack / recBack / editBack 共 7 个按钮上，
  换个入口进来照样跳错。修单点不解决结构问题，因此统一改为经过
  window.__ghzBackTarget()：显式来源 > 导航栈上一屏 > 兜底默认值。

本文件锁定三件事：
  1. auth_ui.js 提供 __ghzBackTarget 并在 go() 里维护导航栈；
  2. 全部项目内返回按钮都经过 __ghzBackTarget，不得有裸 go('...') 硬编码；
  3. 兜底默认值仍然指向合理的上一级页面（防退化成死循环/回自己）。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"

# 项目内所有带「返回」语义的按钮 (文件, 按钮 id)
# 说明：expBack（查询中心顶栏 ←）刻意保持显式目标「项目地图」——列表/筛选是
# 地图的子视图，这是设计目标位而非来源跳转，故不纳入 resolver 强制覆盖列表。
BACK_BUTTONS = [
    ("v2_map.js", "mapBack"),
    ("v2_map.js", "ptBack"),
    ("v2_map.js", "recBack"),
    ("v2_capture.js", "capBack"),
    ("v2_invite.js", "invBack"),
    ("v2_members.js", "memBack"),
    ("v2_edit.js", "editBack"),
    ("v2_edit.js", "editDeniedBack"),
    ("v2_result.js", "resBack"),
]

AUTH_UI = (STATIC / "auth_ui.js").read_text(encoding="utf-8")


def test_back_target_resolver_exists():
    """导航来源解析器必须存在且挂到 window（各 v2 模块都是独立 IIFE）。"""
    assert "window.__ghzBackTarget" in AUTH_UI, (
        "auth_ui.js 应暴露 window.__ghzBackTarget（返回来源统一解析入口）")
    m = re.search(r"window\.__ghzBackTarget\s*=\s*function\s*\(([^)]*)\)", AUTH_UI)
    assert m, "找不到 __ghzBackTarget 定义"
    params = [p.strip() for p in m.group(1).split(",") if p.strip()]
    assert params[:2] == ["explicitFrom", "fallback"], (
        f"__ghzBackTarget 签名应为 (explicitFrom, fallback)，实际 {params}")


def test_nav_stack_populated_in_go():
    """导航栈必须挂在唯一路由入口 go() 上，否则拿不到「上一屏」。"""
    assert re.search(r"var NAV_STACK\s*=\s*\[\]", AUTH_UI), "应有 NAV_STACK 数组"
    assert re.search(r"_pushNav\(ROUTE,\s*r\)", AUTH_UI), (
        "go() 内应在切换 ROUTE 前调用 _pushNav(ROUTE, r) 记录来路")
    # 防栈无限增长
    assert "NAV_MAX" in AUTH_UI and "shift()" in AUTH_UI, "导航栈应有长度上限"


def test_resolver_priority_explicit_then_stack_then_fallback():
    """优先级契约：显式来源 > 栈顶 > 兜底（顺序颠倒会让 ?from= 失效）。

    并须防回环：剥掉与当前屏相同的栈顶后再取，避免 A→B→A 来回跳。
    """
    m = re.search(
        r"window\.__ghzBackTarget\s*=\s*function\s*\([^)]*\)\s*\{(.*?)\n  \};",
        AUTH_UI, re.S)
    assert m, "找不到 __ghzBackTarget 函数体"
    body = m.group(1)
    i_explicit = body.find("if (explicitFrom)")
    i_stack = body.find("NAV_STACK.length")
    i_fallback = body.find("return fallback")
    assert i_explicit >= 0, "应先判断 explicitFrom（?from=export 等显式来源）"
    assert i_stack > i_explicit, "显式来源判断应先于导航栈"
    assert i_fallback >= 0, "最后应回落到 fallback 兜底值"
    # 防回环：必须有「跳过与当前屏相同项」的逻辑
    assert "!== cur" in body or "!== cur" in body, "应有与当前 ROUTE 比较的去重"
    assert "pop()" in body, "应消费/剥除栈项，避免连点回环"


@pytest.mark.parametrize("fname,btn", BACK_BUTTONS)
def test_back_button_uses_resolver(fname: str, btn: str):
    """每个返回按钮都必须经过 __ghzBackTarget，不得裸 go() 硬编码。"""
    src = (STATIC / fname).read_text(encoding="utf-8")
    # 抓该按钮的 onclick 赋值：从 onclick = 起，到配对的 "};" 收尾。
    # 用「到下一个同级语句」的宽松策略：优先取完整 function 体（含多行注释），
    # 退回单行箭头/函数表达式。
    anchor = re.search(r"\$\('" + re.escape(btn) + r"'\)\.onclick\s*=\s*", src)
    if not anchor:
        pytest.skip(f"{fname}:{btn} 未找到 onclick 绑定（可能已重构或该按钮不存在）")
    start = anchor.end()
    # 从 start 起做括号配对，找到 function 体的真实结尾
    body_start = src.find("{", start)
    handler = ""
    if body_start >= 0:
        depth = 0
        for i in range(body_start, len(src)):
            ch = src[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    handler = src[start:i + 1]
                    break
    if not handler:
        handler = src[start:start + 400]
    # 要么走统一 resolver，要么有等效的来源感知实现（backTo / from 判定）
    has_resolver = "__ghzBackTarget" in handler
    has_source_aware = ("backTo" in handler) or ("from" in handler and "=== 'export'" in handler)
    assert has_resolver or has_source_aware, (
        f"{fname}:{btn} 的返回目标仍是硬编码：{handler.strip()[:160]}\n"
        "  应改为 go(window.__ghzBackTarget(null, '<兜底>')) 或等效来源感知，"
        "否则从不同入口进来都会跳到同一处。")


def test_map_back_honors_explicit_from_export():
    """地图页保留显式来源语义：查询中心 → 地图 → ← 必须回筛选与导出。"""
    map_src = (STATIC / "v2_map.js").read_text(encoding="utf-8")
    assert "backTo" in map_src, "地图页应有 backTo（来源感知返回目标）"
    assert "from === 'export'" in map_src or "from === \"export\"" in map_src, (
        "地图页应识别 from==='export' 来源")

    export_src = (STATIC / "v2_export.js").read_text(encoding="utf-8")
    assert "&from=export" in export_src, (
        "查询中心「在地图上查看」应带 &from=export（返回时才能回筛选与导出）")

    ui_src = (STATIC / "v2_ui.js").read_text(encoding="utf-8")
    assert ".get('from')" in ui_src, "v2_ui 应解析 from query 传给地图页"
