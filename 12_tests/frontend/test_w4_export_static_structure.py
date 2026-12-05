# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w4_export_static_structure.py - W4 ⑧筛选与导出 静态结构补充断言

与 test_web_export_screen.py（Playwright 结构/端到端下载 + HTTP 同参一致性）互补：
本文件零浏览器、零出网，读 v2_export.js 静态源码即判定，补足实现方代码断言之外的
结构面：
- 四筛选控件的取数与降级：点位下拉含废弃点「（已废弃）」标（其历史记录仍可筛可导，
  定稿 L114）、判别人下拉无显示名回退（含已退出/被移除判别人，record_routes.py:222-231）、
  空标签/候选集失败降级文案
- buildQuery 时间预设的日历日口径：today/month/custom 三分支均从 ST.today（服务端
  server_today）派生、tag 按重复参数 OR；自定义 date input 以 server_today 预填
- 命中数：同参 limit=1 读 total、server_today 首响缓存（!ST.today 条件）
- 超限 400 的双重判定（status===400 或 detail 含 上限/收窄）→ 收窄文案；防重入
  （ST.busy + disabled + finally 复位，同 projSave/btnCreate 口径）
- fetchBlob 错误语义：AbortController 超时、err.status/detail 同 app.js api() 口径、
  Content-Disposition filename*/filename 双源解析、Blob URL 回收
- styles.css exp-* 类（含选中态 exp-chip--on）

Blob 取舍核心（createObjectURL 在位/无 window.open/server_today 基准/buildQuery 复用/
收窄文案/文件名双源）由实现方 test_export_code_assertions 覆盖，此处不重复。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== 四筛选控件：取数面与降级 ======

def test_export_filters_dataface_and_degraded_copy():
    src = _read("v2_export.js")
    render = _fn_body(src, "function renderExport(main, pid) {")
    # 四控件 + 命中数 + 导出按钮的容器骨架
    for eid in ("expPoint", "expOwner", "expTags", "expTime", "expCustom",
                "expCount", "expBtn", "expMsg"):
        assert f'id="{eid}"' in render, f"⑧屏缺 #{eid}"
    # 时间四预设（radio 单选，全部为默认勾选）
    for val in ('value="" checked', 'value="today"', 'value="month"', 'value="custom"'):
        assert f'name="expPreset" {val}' in render, f"时间预设缺 {val}"
    # 点位下拉含废弃点标记（其历史记录仍可筛可导，定稿 L114「记录保留可查」）
    pts = _fn_body(src, "function renderExport(main, pid) {")
    assert "p.status === 'abandoned' ? '（已废弃）' : ''" in pts
    assert "'/api/v2/projects/' + pid + '/points'" in pts
    # 判别人下拉：显示名缺失回退（已退出/被移除判别人仍可筛，record_routes.py:222-231）
    assert "ow.owner_name || ('用户' + ow.user_id)" in src
    assert "'/api/v2/projects/' + pid + '/records/options'" in src
    # 空标签与候选集失败降级（筛选功能不因候选集挂而不可用）
    assert "（本项目暂无标签）" in src
    assert ("候选集加载失败" in src and "仍可按点位/时间筛选" not in src,
            "候选集失败不承诺可筛（W4 评审 #13：对非成员有误导）")
    # 标签勾选联动命中数（exp-chip--on 选中态 → refreshCount）
    assert "exp-chip--on" in src and "refreshCount();" in src


# ====== buildQuery：同参拼接与日历日口径 ======

def test_export_buildquery_calendar_day_source():
    src = _read("v2_export.js")
    q = _fn_body(src, "function buildQuery() {")
    # tag 多值 = 重复参数（精确匹配 OR）
    assert "q.append('tag', t);" in q
    # 三预设均以 ST.today（服务端 server_today）派生，不出现设备本地日历日
    assert "q.set('date_from', ST.today); q.set('date_to', ST.today);" in q, "今日预设"
    assert ("q.set('date_from', ST.today.slice(0, 7) + '-01'); q.set('date_to', ST.today);" in q,
            "本月预设（W4 评审：无 today 不发参，防 '-01' 400）")
    assert "q.set('date_from', ST.from);" in q and "q.set('date_to', ST.to);" in q, "自定义区间"
    # 自定义 date input 以服务端今日预填（不取设备本地日历日）
    render = _fn_body(src, "function renderExport(main, pid) {")
    assert "if (!$('expFrom').value) $('expFrom').value = ST.today;" in render
    assert "if (!$('expTo').value) $('expTo').value = ST.today;" in render
    # server_today 首响缓存（预设基准只认第一次响应，避免各算一套）
    rc = _fn_body(src, "function refreshCount() {")
    assert "q.set('limit', '1');" in rc, "命中数应同参 limit=1 读 total"
    assert "if (r && r.server_today && !ST.today) {" in rc
    assert "'符合条件：' + ((r && r.total) || 0) + ' 条记录'" in rc
    assert "服务端今日：" in rc


# ====== 导出动作：超限判定/防重入/Blob 生命周期 ======

def test_export_over_limit_and_reentry_guards():
    src = _read("v2_export.js")
    do = _fn_body(src, "function doExport() {")
    # 防重入（同 projSave/btnCreate 口径）：busy 门 + disabled 置位 + finally 复位
    assert "if (ST.busy) return;" in do and "ST.busy = true;" in do
    assert "btn.disabled = true; btn.textContent = '导出中…';" in do
    fin = re.search(r"\.finally\(function \(\) \{.*?\}\);", src, re.S)
    assert fin and "ST.busy = false;" in fin.group(0), "导出结束必须复位 busy/disabled"
    # 超限双重判定（后端 400 或 detail 含 上限/收窄）→ 收窄文案
    assert ("st === 400 && (d.indexOf('narrow') >= 0 || d.indexOf('上限') >= 0 || d.indexOf('收窄') >= 0)" in do,
            "收窄判定按 detail 关键词（W4 评审 #1：一切 400 一刀切会误报 from>to）")
    assert "记录过多，请收窄筛选范围后导出" in do
    # 导出与命中数共用同参（buildQuery 复用≥2 由实现方测，此处锚导出侧拼接路径）
    assert "records/export.xlsx?' + q.toString()" in do


def test_export_fetchblob_error_semantics_and_blob_lifecycle():
    src = _read("v2_export.js")
    fb = _fn_body(src, "function fetchBlob(path) {")
    # 带 Bearer 的原生 fetch（app.js api() 强制 r.json() 不能用于下载流）
    assert "headers: { 'Authorization': 'Bearer ' + (window.__ghzToken || '') }" in fb
    # 错误语义与 app.js api() 同款：err.status/detail（超限文案判定的取数面）
    assert "err.status = res.status; err.detail = j.detail || '';" in fb
    assert "var m = /filename\\*=UTF-8''([^;]+)/i.exec(cd);" in fb, "文件名应优先 filename* UTF-8 名"
    assert "decodeURIComponent(m[1])" in fb
    assert '/filename="([^"]+)"/i.exec(cd)' in fb, "ASCII 回退名解析"
    # 超时中断：AbortController + 明示收窄重试
    assert "new AbortController()" in fb and "120000" in fb
    assert "导出超时，请收窄筛选范围后重试" in fb
    # Blob URL 生命周期：点击后延迟回收（setTimeout revokeObjectURL）
    do = _fn_body(src, "function doExport() {")
    assert "URL.createObjectURL(blob)" in do and "a.download = name;" in do
    assert "setTimeout(function () { URL.revokeObjectURL(url); }, 4000);" in do
    # 回退文件名（无 Content-Disposition 时）：records_p{pid}_{stamp}.xlsx
    fb2 = _fn_body(src, "function fallbackName() {")
    assert "'records_p' + ST.pid + '_' +" in fb2 and "'.xlsx'" in fb2


def test_export_styles_classes():
    css = _read("styles.css")
    for cls in (".exp-chips{", ".exp-chip--on{", ".exp-time{", ".exp-time__opt{",
                ".exp-custom{", ".exp-count-card{"):
        assert cls in css, f"styles.css 缺 {cls}"
