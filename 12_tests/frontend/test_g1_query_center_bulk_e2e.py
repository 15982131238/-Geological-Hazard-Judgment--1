# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_g1_query_center_bulk_e2e.py - G1 ⑧查询中心批量交互端到端

真实后端 + Playwright（与 test_w2_del_query_center.py 同口径；复用其造数/登录
helpers，避免两套注册审批流程漂移）：

1. 勾选不触发行跳转：点行复选框后 location.hash 仍停在 #p/{pid}/export；
   行内删除按钮在位；全选/取消全选文案与「导出所选(N)/删除所选(N)」计数联动；
   部分选中时 #expSelAll 呈 indeterminate；点行本体仍直达⑥结果页。
2. 「导出所选(N)」走 task_ids 选择集模式：只导出勾选行（2/3），表头 14 列
   （13 + 末列「备注」），下载后按钮恢复「导出所选(2)」。
3. 单行删除（confirmBox 二次确认）→ 行消失、命中数降为 2；批量删除剩余 2 条
   → 列表空态、命中数 0；后端 /records 确认 task_id 已消失。
"""
from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")
pytest.importorskip("openpyxl")

from openpyxl import load_workbook

from test_w2_del_query_center import (  # noqa: E402 - pytest 同目录导入
    USER_PASS, _add_record, _http, _login_ui, _seed_with_member,
)


def _goto_export(page, server_url: str, pid: int) -> None:
    page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/export",
              wait_until="load", timeout=30000)
    page.wait_for_selector("#expPoint", timeout=20000)


def _seed_records(server_url: str, n: int) -> tuple[dict, list[str]]:
    seed = _seed_with_member(server_url)
    ids = [_add_record(server_url, seed, seed["pt"]["id"], seed["tok_a"]) for _ in range(n)]
    return seed, ids


def test_g1_checkbox_stop_propagation_and_select_all(server_url, browser):
    seed, _ = _seed_records(server_url, 2)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 2", timeout=20000)

        row = page.locator(".exp-row").first
        assert row.locator(".exp-ck").count() == 1, "每行应有复选框"
        assert row.locator(".exp-row__del").count() == 1, "每行应有删除按钮"
        assert page.locator("#expSelExport").inner_text().strip() == "导出所选(0)"
        assert page.locator("#expSelDelete").inner_text().strip() == "删除所选(0)"
        assert page.locator("#expSelExport").is_disabled()
        assert page.locator("#expSelDelete").is_disabled()

        # 点 label 命中区（真实触控路径，非直接点 input）：不触发整行跳转
        # （复选框 stopPropagation + 行级 closest 守卫）
        row.locator(".exp-row__ck").click(position={"x": 2, "y": 2})
        page.wait_for_timeout(250)
        assert page.evaluate("location.hash") == f"#p/{pid}/export", \
            "勾选复选框不得跳转到⑥结果页"
        assert row.locator(".exp-ck").is_checked(), "点 label 命中区应勾选复选框"
        assert page.locator("#expSelExport").inner_text().strip() == "导出所选(1)"
        assert page.locator("#expSelDelete").inner_text().strip() == "删除所选(1)"
        assert page.locator(".exp-row--on").count() == 1, "选中行应有高亮"

        # 全选 → 两条；文案变「取消全选」
        page.locator("#expSelAll").check()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(2)'", timeout=8000)
        assert page.locator("#expSelAllText").inner_text().strip() == "取消全选"
        assert page.locator(".exp-row--on").count() == 2

        # 取消一条 → 部分选中 indeterminate，按钮计数回 1
        page.locator(".exp-row .exp-ck").first.uncheck()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(1)'", timeout=8000)
        assert page.evaluate("document.getElementById('expSelAll').indeterminate") is True
        assert page.locator("#expSelAllText").inner_text().strip() == "全选"

        # 再点全选（indeterminate → 全选）
        page.locator("#expSelAll").click()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(2)'", timeout=8000)

        # 改变筛选清空选择集（选择集走 task_ids，不看筛选；不清会导出屏幕外旧选择）
        page.wait_for_selector("#expTags button[data-t]", timeout=15000)
        page.click("#expTags button[data-t='坡脚']")
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(0)'", timeout=15000)
        assert page.locator("#expSelExport").is_disabled()
        assert page.locator("#expSelAll").is_checked() is False
        assert page.locator(".exp-row--on").count() == 0

        # 点行本体（meta 区）仍直达⑥（既有 G4 链路不回归）
        tid = page.locator(".exp-row").first.get_attribute("data-task-id")
        page.locator(".exp-row").first.locator(".exp-row__meta").click()
        # 20261127：行点击带 from=export（结果页「←」据此回查询中心）
        page.wait_for_function(
            f"location.hash.indexOf('#p/{pid}/result/{tid}') === 0", timeout=15000)
    finally:
        page.close()


def test_g1_selected_export_contains_only_checked_rows(server_url, browser):
    seed, _ = _seed_records(server_url, 3)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 3", timeout=20000)

        page.locator(".exp-row .exp-ck").nth(0).check()
        page.locator(".exp-row .exp-ck").nth(1).check()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(2)'", timeout=8000)

        with page.expect_download(timeout=30000) as dl:
            page.click("#expSelExport")
        download = dl.value
        assert download.suggested_filename.endswith(".xlsx")
        wb = load_workbook(io.BytesIO(Path(download.path()).read_bytes()))
        ws = wb.active
        headers = [c.value for c in ws[1]]
        assert len(headers) == 14 and headers[-1] == "备注", \
            f"选择集导出应为 13 列 + 末列「备注」：{headers}"
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        assert len(rows) == 2, f"只勾选 2 条应导出 2 行：{len(rows)}"
        # 下载结束按钮恢复为所选计数
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(2)'", timeout=8000)
    finally:
        page.close()


def test_g1_select_all_covers_unloaded_hits_beyond_list_limit(server_url, browser):
    """列表只渲染前 50 条：全选必须按当前筛选分批拉全 55 个 task_id，
    并在信息条明示「已选全部 55 条命中（含未加载）」（不能只选屏幕 50 条）。"""
    seed, _ = _seed_records(server_url, 55)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('55 条') >= 0", timeout=30000)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 50", timeout=30000)
        assert "仅显示前 50 条（共 55 条）" in page.inner_text("#expResults")

        page.locator("#expSelAll").check()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(55)'", timeout=30000)
        assert "已选全部 55 条命中（含未加载）" in page.inner_text("#expSelInfo")
        assert page.locator(".exp-row--on").count() == 50, "可见的 50 行应全部勾选"
        assert page.locator("#expSelAllText").inner_text().strip() == "取消全选"

        # RCA #11：全选 55 条必须真正导出 55 行（14 列含现场照片，文件名带 _selected_）
        with page.expect_download(timeout=60000) as dl:
            page.click("#expSelExport")
        download = dl.value
        assert "_selected_" in download.suggested_filename, \
            f"选择集导出文件名应带 _selected_：{download.suggested_filename}"
        wb = load_workbook(io.BytesIO(Path(download.path()).read_bytes()))
        ws = wb.active
        headers = [c.value for c in ws[1]]
        assert len(headers) == 14 and headers[-1] == "备注", \
            f"选择集导出应为 13 列 + 现场照片：{headers}"
        assert len(list(ws.iter_rows(min_row=2, values_only=True))) == 55, \
            "全选 55 条应导出 55 行（不能只有屏幕上的 50 行）"
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(55)'", timeout=8000)

        # 取消一条可见行：54/55，隐藏的 5 条仍在选择集里
        page.locator(".exp-row .exp-ck").first.uncheck()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(54)'", timeout=8000)
        assert "已选 54 条（共 55 条命中）" in page.inner_text("#expSelInfo")
        assert page.evaluate("document.getElementById('expSelAll').indeterminate") is True
    finally:
        page.close()


def test_g1_slow_records_filter_change_cannot_select_old_rows(server_url, browser):
    """打回回归：筛选变化后 /records 响应延迟 2.5s（弱网窗口）。

    断言旧行立即被加载占位替换；窗口内脚本尝试点旧行复选框/删除所选，均不得
    写 ST.sel 或打开删除确认；新列表到达后选择集仍为 0，筛选外记录未被删除。
    """
    seed = _seed_with_member(server_url)
    pid, pt = seed["pid"], seed["pt"]
    # 1 条「裂缝」（筛选外）+ 2 条「坡脚」（筛选后应只剩这 2 条）
    outside = _add_record(server_url, seed, pt["id"], seed["tok_a"])
    _http(server_url, "PATCH", f"/api/v2/analysis-tasks/{outside}/record",
          token=seed["tok_a"], payload={"tags": ["裂缝"]})
    _add_record(server_url, seed, pt["id"], seed["tok_a"])
    _add_record(server_url, seed, pt["id"], seed["tok_a"])

    page = browser.new_page(viewport={"width": 1440, "height": 900})
    delay = {"on": False}

    def slow_records(route):
        if delay["on"]:
            time.sleep(2.5)   # 延迟列表/命中数响应，稳定拉出弱网窗口
        route.continue_()

    try:
        page.route(re.compile(r".*/api/v2/projects/\d+/records\?.*"), slow_records)
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_selector("#expTags button[data-t='坡脚']", timeout=20000)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 3", timeout=20000)
        # 勾选筛选外的「裂缝」记录（旧 task_id）
        # 20261127 用户反馈翻转：展示标签去「#」前缀（#裂缝 → 裂缝）
        outside_row = page.locator(".exp-row", has_text="裂缝").first
        assert outside_row.count() == 1
        outside_row.locator(".exp-ck").check()
        assert page.locator("#expSelExport").inner_text().strip() == "导出所选(1)"

        delay["on"] = True
        page.evaluate("""() => {
          window.__ghzRaceProbe = {};
          var chip = document.querySelector("#expTags button[data-t='坡脚']");
          if (chip) chip.click();
          setTimeout(function () {
            window.__ghzRaceProbe.rows = document.querySelectorAll('.exp-row').length;
            window.__ghzRaceProbe.exportText = document.getElementById('expSelExport').innerText;
            var ck = document.querySelector('.exp-row .exp-ck');
            if (ck) ck.click();   // 若旧行仍在，尝试把旧 task_id 写进选择集
            window.__ghzRaceProbe.exportTextAfterCk = document.getElementById('expSelExport').innerText;
            var del = document.getElementById('expSelDelete');
            if (del) del.click();   // 若按钮被污染为可用，会打开确认框
            window.__ghzRaceProbe.confirm = !!document.getElementById('ghzConfirmBox');
            var ok = document.querySelector('#ghzConfirmBox button');
            if (ok) ok.click();   // 打回复现路径：确认后删除筛选外记录
          }, 400);
        }""")

        # 延迟窗口内：旧行已被加载占位替换，脚本点不到旧复选框，删除按钮仍置灰
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 2", timeout=30000)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('2 条') >= 0", timeout=20000)
        probe = page.evaluate("window.__ghzRaceProbe")
        assert probe["rows"] == 0, f"筛选变化后旧行必须立即清空，实际 {probe}"
        assert probe["exportText"] == "导出所选(0)"
        assert probe["exportTextAfterCk"] == "导出所选(0)", "旧行复选框不得写选择集"
        assert probe["confirm"] is False, "旧行点击不得打开删除确认"
        assert page.locator("#ghzConfirmBox").count() == 0
        assert page.locator("#expSelExport").inner_text().strip() == "导出所选(0)"
        assert page.locator("#expSelExport").is_disabled()
        assert page.locator(".exp-row--on").count() == 0
        # 筛选外记录仍在（未被旧任务 id 删除）
        got = _http(server_url, "GET", f"/api/v2/projects/{pid}/records?limit=50",
                    token=seed["tok_a"])
        assert got.get("total") == 3, f"筛选外记录不得被删除：{got}"
        assert outside in {r["task_id"] for r in got.get("records", [])}
    finally:
        page.close()


def _fake_record(i: int) -> dict:
    return {"task_id": f"ts_fake{i:04d}", "point_id": 1, "point_code": f"P-{i:03d}",
            "point_name": "", "owner_name": "测试", "created_at": "2026-11-16T10:00:00",
            "tags": [], "urgency": "E2", "hazard": "危岩", "summary_text": ""}


def test_g1_truncation_copy_tiers_501_and_5001(server_url, browser):
    """打回修复：501 命中时提示可走筛选导出；5001 命中时不再承诺全选或筛选导出。"""
    seed = _seed_with_member(server_url)
    pid = seed["pid"]
    state = {"total": 501}
    page = browser.new_page(viewport={"width": 1440, "height": 900})

    def fake_records(route):
        total = state["total"]
        recs = [] if "limit=1" in route.request.url else [_fake_record(i) for i in range(50)]
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"total": total, "excluded_no_point": 0,
                                       "server_today": "2026-11-16", "records": recs}))

    try:
        page.route(re.compile(r".*/api/v2/projects/\d+/records\?.*"), fake_records)
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('501 条') >= 0", timeout=20000)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 50", timeout=20000)
        text = page.inner_text("#expResults")
        assert "仅显示前 50 条（共 501 条）" in text
        assert "超过单次勾选上限 500 条" in text
        assert "勾选「全选」可批量导出/删除全部命中" not in text, "501 命中不得承诺全选"
        assert "按当前筛选导出全部" in text, "501≤5000 可走筛选导出"
        assert page.locator("#expSelAll").is_disabled()
        info = page.inner_text("#expSelInfo")
        assert "超过单次勾选上限 500 条" in info and "导出 Excel" in info

        # 5001：截断提示与信息条都不得再承诺全选/筛选导出
        state["total"] = 5001
        # 同 URL 的 goto 不会触发 hash 路由重绘；必须真正 reload 让 ⑧ 重新拉取
        page.reload(wait_until="load", timeout=30000)
        page.wait_for_selector("#expPoint", timeout=20000)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('5001 条') >= 0", timeout=20000)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 50", timeout=20000)
        text2 = page.inner_text("#expResults")
        assert "仅显示前 50 条（共 5001 条）" in text2
        assert "超过筛选导出上限 5000 条" in text2
        assert "按当前筛选导出全部" not in text2, "5001 命中不得承诺筛选导出全部"
        info2 = page.inner_text("#expSelInfo")
        assert "超过筛选导出上限 5000 条" in info2
        assert "按当前筛选导出全部" not in info2
        assert page.locator("#expSelAll").is_disabled()
    finally:
        page.close()


def test_g1_list_failure_clears_selection_and_blocks_invisible_delete(server_url, browser):
    """RCA #3：已选 2 条后删第 3 行，列表刷新 GET 返回 500——按钮必须立即置灰，
    点击不弹确认框，已选的 2 条仍在后端（不得硬删不可见选择）。"""
    seed, _ = _seed_records(server_url, 3)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    fail = {"on": False}

    def fail_list(route):
        if fail["on"] and route.request.method == "GET" and "limit=50" in route.request.url:
            route.fulfill(status=500, content_type="application/json",
                          body=json.dumps({"detail": "list boom"}))
        else:
            route.continue_()

    try:
        page.route(re.compile(r".*/api/v2/projects/\d+/records\?.*"), fail_list)
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 3", timeout=20000)
        page.locator(".exp-row .exp-ck").nth(0).check()
        page.locator(".exp-row .exp-ck").nth(1).check()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(2)'", timeout=8000)
        selected = {page.locator(".exp-row").nth(0).get_attribute("data-task-id"),
                    page.locator(".exp-row").nth(1).get_attribute("data-task-id")}
        third_tid = page.locator(".exp-row").nth(2).get_attribute("data-task-id")

        fail["on"] = True
        page.locator(".exp-row").nth(2).locator(".exp-row__del").click()
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_function(
            "document.getElementById('expResults').innerText.indexOf('结果列表加载失败') >= 0",
            timeout=20000)
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(0)'", timeout=8000)
        assert page.locator("#expSelExport").is_disabled()
        assert page.locator("#expSelDelete").is_disabled()
        page.evaluate("document.getElementById('expSelDelete').click()")
        page.wait_for_timeout(300)
        assert page.locator("#ghzConfirmBox").count() == 0, "列表失败后不得再弹删除确认"

        got = _http(server_url, "GET", f"/api/v2/projects/{pid}/records?limit=50",
                    token=seed["tok_a"])
        ids = {r["task_id"] for r in got.get("records", [])}
        assert got.get("total") == 2 and selected <= ids, f"不可见选择不得被删除：{got}"
        assert third_tid not in ids
    finally:
        page.close()


def test_g1_select_all_pending_blocks_row_selection_changes(server_url, browser):
    """RCA #4：全选分批拉取在途时行复选框必须 disabled，程序化 change 也不得写
    ST.sel；拉取完成后选择集仍为全部 55 条，不出现「用户取消被覆盖」。"""
    seed, _ = _seed_records(server_url, 55)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    delay = {"on": False}

    def slow_bulk(route):
        if delay["on"] and route.request.method == "GET" and "limit=200" in route.request.url:
            time.sleep(2.5)
        route.continue_()

    try:
        page.route(re.compile(r".*/api/v2/projects/\d+/records\?.*"), slow_bulk)
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('55 条') >= 0", timeout=30000)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 50", timeout=30000)

        delay["on"] = True
        page.evaluate("""() => {
          window.__ghzBulkProbe = {};
          document.getElementById('expSelAll').click();
          setTimeout(function () {
            var ck = document.querySelector('.exp-row .exp-ck');
            window.__ghzBulkProbe.disabled = ck ? ck.disabled : null;
            window.__ghzBulkProbe.label = document.getElementById('expSelAllText').innerText;
            if (ck) { ck.checked = true; ck.dispatchEvent(new Event('change', {bubbles: true})); }
            window.__ghzBulkProbe.exportText = document.getElementById('expSelExport').innerText;
            window.__ghzBulkProbe.checkedAfter = ck ? ck.checked : null;
          }, 300);
        }""")
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(55)'", timeout=30000)
        probe = page.evaluate("window.__ghzBulkProbe")
        assert probe["disabled"] is True, "全选 pending 中行复选框必须禁用"
        assert "全选载入中" in probe["label"]
        assert probe["exportText"] == "导出所选(0)", "pending 中程序化 change 不得写选择集"
        assert probe["checkedAfter"] is False
        assert page.locator("#expSelAllText").inner_text().strip() == "取消全选"
        assert page.locator(".exp-row .exp-ck:checked").count() == 50
    finally:
        page.close()


def test_g1_409_marks_frozen_rows_and_allows_retry(server_url, browser):
    """RCA #4/#5：DELETE 返回 409（detail 含 ts_*）→ 定稿行加徽标、取消勾选、
    禁用删除但**保持可勾选导出**；全选可正常收口为「取消全选」；重试只删其余
    记录，定稿记录仍在后端。"""
    seed, tids = _seed_records(server_url, 3)
    pid = seed["pid"]
    frozen_tid, other_tid = tids[0], tids[1]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    state = {"fail": True}

    def fake_delete(route):
        if route.request.method == "DELETE" and state["fail"]:
            state["fail"] = False
            route.fulfill(status=409, content_type="application/json",
                          body=json.dumps({"detail": f"记录已复核定稿，不可删除：{frozen_tid}",
                                           "code": "frozen", "task_ids": [frozen_tid]}))
        else:
            route.continue_()

    try:
        page.route(re.compile(r".*/api/v2/projects/\d+/records\?task_ids=.*"), fake_delete)
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 3", timeout=20000)
        page.locator(f'.exp-row[data-task-id="{frozen_tid}"] .exp-ck').check()
        page.locator(f'.exp-row[data-task-id="{other_tid}"] .exp-ck').check()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(2)'", timeout=8000)

        page.click("#expSelDelete")
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_selector(f'.exp-row[data-task-id="{frozen_tid}"] .exp-frozen-badge',
                               timeout=20000)
        row = page.locator(f'.exp-row[data-task-id="{frozen_tid}"]')
        assert "已定稿：可导出，不可删" in row.inner_text()
        assert not row.locator(".exp-ck").is_disabled(), "定稿记录必须仍可勾选导出"
        assert not row.locator(".exp-ck").is_checked()
        assert row.locator(".exp-row__del").is_disabled(), "定稿记录删除按钮必须禁用"
        assert page.locator("#expSelDelete").inner_text().strip() == "删除所选(1)"
        msg = page.inner_text("#expBulkMsg")
        assert "整批未删除" in msg and "已取消 1 条定稿记录的勾选" in msg

        # #4：全选包含定稿记录也能收口为「取消全选」，再点清空
        page.locator("#expSelAll").click()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(3)'", timeout=8000)
        assert page.locator("#expSelAllText").inner_text().strip() == "取消全选"
        assert "其中 1 条仅可导出（定稿不可删）" in page.inner_text("#expSelInfo")
        page.locator("#expSelAll").click()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(0)'", timeout=8000)
        assert page.locator("#expSelAllText").inner_text().strip() == "全选"

        # #5：定稿记录可勾选并走「导出所选」下载（1 行、14 列）
        row.locator(".exp-ck").check()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(1)'", timeout=8000)
        with page.expect_download(timeout=30000) as dl:
            page.click("#expSelExport")
        download = dl.value
        assert "_selected_" in download.suggested_filename
        wb = load_workbook(io.BytesIO(Path(download.path()).read_bytes()))
        ws = wb.active
        headers = [c.value for c in ws[1]]
        assert len(headers) == 14 and headers[-1] == "备注"
        assert len(list(ws.iter_rows(min_row=2, values_only=True))) == 1

        # 混合删除：全选 3 条（含定稿）→ 确认框说明 1 条定稿不参与，只删其余 2 条
        page.locator("#expSelAll").click()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(3)'", timeout=8000)
        page.click("#expSelDelete")
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        box_text = page.inner_text("#ghzConfirmBox")
        assert "其中 1 条定稿不参与删除" in box_text and "其余 2 条" in box_text
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 1", timeout=20000)
        assert page.locator(f'.exp-row[data-task-id="{frozen_tid}"]').count() == 1
        assert page.locator(f'.exp-row[data-task-id="{frozen_tid}"] .exp-frozen-badge').count() == 1
        got = _http(server_url, "GET", f"/api/v2/projects/{pid}/records?limit=50",
                    token=seed["tok_a"])
        ids = {r["task_id"] for r in got.get("records", [])}
        assert ids == {frozen_tid}, f"只应保留定稿记录：{got}"
    finally:
        page.close()


def test_g1_records_finalized_field_preloads_frozen_state(server_url, browser):
    """RCA #7（B 侧消费）：/records 行出参带 finalized:true 时，重进⑧即显示
    「已定稿：可导出，不可删」徽标、禁用删除，但复选框保持可用（可导出）。"""
    seed = _seed_with_member(server_url)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})

    def fake_records(route):
        rec = {"task_id": "ts_fin_1", "point_id": 1, "point_code": "P-1", "point_name": "",
               "owner_name": "测试", "created_at": "2026-11-16T10:00:00", "tags": [],
               "urgency": "E2", "hazard": "危岩", "summary_text": "", "finalized": True}
        recs = [] if "limit=1" in route.request.url else [rec]
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"total": 1, "excluded_no_point": 0,
                                       "server_today": "2026-11-16", "records": recs}))

    try:
        page.route(re.compile(r".*/api/v2/projects/\d+/records\?.*"), fake_records)
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 1", timeout=20000)
        row = page.locator('.exp-row[data-task-id="ts_fin_1"]')
        assert "已定稿：可导出，不可删" in row.inner_text()
        assert row.locator(".exp-row__del").is_disabled()
        assert row.locator(".exp-ck").is_enabled(), "定稿记录必须可勾选导出"
        row.locator(".exp-ck").check()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(1)'", timeout=8000)
        page.evaluate("document.getElementById('expSelDelete').click()")
        page.wait_for_timeout(300)
        assert page.locator("#ghzConfirmBox").count() == 0, "全部定稿时不得进入删除确认"
        toast_text = page.inner_text("#toast")
        assert "所选均为定稿记录" in toast_text and "导出所选" in toast_text
    finally:
        page.close()


def test_g1_action_card_in_flow_and_dynamic_main_button(server_url, browser):
    """20261117 用户实测反馈：动作组由 fixed 悬浮改为随文卡片——紧贴结果卡之后、
    文档流定位、无 spacer 占位；有勾选时主按钮改「导出全部筛选结果」，清空后回
    「导出 Excel」（动态文案语义保留）。"""
    seed, _ = _seed_records(server_url, 55)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 390, "height": 844})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 50", timeout=30000)
        page.locator(".exp-row .exp-ck").first.check()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(1)'", timeout=8000)
        # 新契约：文档流卡片（static）、无 spacer、位于结果卡之后（节点文档序）
        assert page.evaluate(
            "getComputedStyle(document.getElementById('expActions')).position") == "static", \
            "动作组须为文档流卡片（position:static），不得再悬浮"
        assert page.evaluate(
            "document.querySelectorAll('.exp-actions__spacer').length") == 0, \
            "不得再存在 spacer 占位（此前造成结果稀少时大片空白）"
        assert page.evaluate(
            "var a=document.getElementById('expActions');"
            "var r=document.getElementById('expResults');"
            "!!(r.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING)"), \
            "动作卡须位于结果卡之后（随文顺序）"
        assert page.locator("#expBtn").inner_text().strip() == "导出全部筛选结果"
        # 20261127 用户反馈翻转：说明小字「导出 Excel 与导出所选均含末列「备注」照片
        # （13 列 + 备注）」已整条删除——断言其不存在，防回流。导出列契约（13 列 + 末列
        # 备注照片）不靠这条 UI 文案守护，而由本文件后段的表头逐字断言守护。
        assert page.locator("#expModeHint").count() == 0, "说明小字已按用户要求移除"
        page.locator(".exp-row .exp-ck").first.uncheck()
        page.wait_for_function(
            "document.getElementById('expBtn').innerText === '导出 Excel'", timeout=8000)
    finally:
        page.close()


def test_g1_single_and_batch_delete_roundtrip(server_url, browser):
    seed, _ = _seed_records(server_url, 3)
    pid = seed["pid"]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _goto_export(page, server_url, pid)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 3", timeout=20000)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('3 条') >= 0", timeout=15000)

        # 单行删除：confirmBox 二次确认 → 行移除 + 命中数/总数刷新
        first = page.locator(".exp-row").first
        tid1 = first.get_attribute("data-task-id")
        first.locator(".exp-row__del").click()
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        assert "已复核定稿的记录不可删除" in page.inner_text("#ghzConfirmBox")
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 2", timeout=20000)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('2 条') >= 0", timeout=15000)
        assert "已删除 1 条记录" in page.inner_text("#expBulkMsg")
        got = _http(server_url, "GET", f"/api/v2/projects/{pid}/records?limit=50",
                    token=seed["tok_a"])
        assert tid1 not in {r["task_id"] for r in got.get("records", [])}, "单删后该任务不应再出现在 /records"

        # 批量删除剩余 2 条：全选 → 删除所选(2) → confirmBox
        page.locator("#expSelAll").check()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(2)'", timeout=8000)
        page.click("#expSelDelete")
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        page.locator("#ghzConfirmBox button").first.click()
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 0", timeout=20000)
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('0 条') >= 0", timeout=15000)
        assert "当前筛选条件下暂无记录" in page.inner_text("#expResults")
        assert "已删除 2 条记录" in page.inner_text("#expBulkMsg")
        left = _http(server_url, "GET", f"/api/v2/projects/{pid}/records?limit=50",
                     token=seed["tok_a"])
        assert left.get("total") == 0 and left.get("records") == []
    finally:
        page.close()
