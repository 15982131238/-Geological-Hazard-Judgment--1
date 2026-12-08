# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_g1_query_center_bulk.py - G1 ⑧查询中心批量勾选/删除/导出所选

本文件零浏览器、零出网、零写库，只读静态源码，钉死 G1 工单的前端行为面：

1. 行复选框（.exp-row__ck + .exp-ck，带 data-task-id 文本主键）、列表头
   「全选/取消全选」（#expSelAll/#expSelAllText）、底部两个软按钮
   「导出所选(N)」/「删除所选(N)」（#expSelExport/#expSelDelete，0 选中置灰）。
2. 事件隔离：勾选不触发整行跳转（复选框自身 stopPropagation + 行级
   closest('.exp-row__ck, .exp-row__acts') 守卫 + 行内按钮 stopPropagation）；
   行不再用 role=button/tabindex、不再有行级 onkeydown（键盘 Space 只勾选）。
3. 全选语义 =「当前筛选命中全部」：total≤50 直接全选；50<total≤500 按
   limit=200/offset 分批拉全量 task_id（SEL_SEQ 丢弃过期响应）；total>500
   全选置灰并提示收窄；截断时信息条明示「已选全部 N 条命中（含未加载）」；
   筛选变化清空选择集（选择集导出/删除走 task_ids，不看当前筛选）。
4. 删除契约（与 13_backend/record_routes.py 逐字对齐）：
   DELETE /api/v2/projects/{pid}/records?task_ids=ts_a,ts_b（1~500 文本主键）；
   成功 {ok, deleted, skipped, warnings?}；400/403/404/409/503 映射中文；
   409 含「已复核定稿」；单行删除成功后 remove 行并 refreshCount()；
   批量结果逐条反馈（成功 N 条 / 跳过 M 条含原因，明细留 #expBulkMsg）。
5. 导出所选复用 doExport 的 fetchBlob/下载/错误分档（task_ids 选择集模式），
   不另造第二条 export.xlsx? 拼接（保持 buildQuery 单一来源的两处调用不变）。
6. 版本联动：index.html styles v37 / v2_export v9、SW ASSETS 逐字同步、
   CACHE geohazard-v59 且注释链登记本轮地图页 DOM 审计清零（保留 v42/v46 历史）
   （v43/v44 为同批中间态，已收敛不单列；v41 等已发布记录保留）。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
BACKEND = ROOT / "13_backend"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== ① 控件在位：行复选框 / 全选 / 两个批量按钮 ======

def test_a1_row_checkbox_and_bulk_controls_static():
    src = _read("v2_export.js")
    draw = _fn_body(src, "function drawResults(records, total) {")

    # 行复选框：label 命中区 + input（data-task-id 为文本主键原值）
    assert 'class="exp-row__ck"' in draw, "每行应有 .exp-row__ck 复选框命中区"
    assert 'type="checkbox" class="exp-ck" data-task-id="' in draw, \
        "每行复选框应有 .exp-ck 与 data-task-id（任务文本主键）"
    assert 'esc(rec.task_id)' in draw, "复选框 data-task-id 必须取 /records 下发的 task_id"
    assert "(rec.task_id ? '' : ' disabled')" in draw, \
        "只有缺 task_id 时复选框禁用（定稿记录可勾选导出）"
    assert "var rid = String(rec.task_id || '');" in draw
    assert "if (rec.finalized) FROZEN[rid] = true;" in draw, \
        "B 侧必须消费 A 的 /records finalized 字段（重进屏预置 FROZEN）"
    assert "var frozen = !!FROZEN[rid];" in draw, \
        "已定稿行必须从 FROZEN 取态（跨重绘保留徽标/禁用删除）"
    assert "exp-row--frozen" in draw and "exp-frozen-badge" in draw
    assert "已定稿：可导出，不可删" in draw, "定稿徽标须明示可导出、不可删"

    # 行内删除按钮
    assert 'class="btn-mini exp-row__del"' in draw and ">删除</button>" in draw, \
        "每行应有「删除」按钮（.exp-row__del）"
    assert "confirmDeleteOne(row, tid);" in draw, "行内删除必须走二次确认入口"

    # 列表头全选/取消全选（文案动态）
    assert 'id="expSelAll"' in draw, "列表头应有 #expSelAll 全选复选框"
    assert 'id="expSelAllText"' in draw and ">全选</span>" in draw, \
        "全选标签应有 #expSelAllText（默认「全选」）"
    assert "'取消全选' : '全选'" in src, "全选后应显示「取消全选」"
    assert "selAll.indeterminate = !pending && !over && n > 0 && n < total;" in src, \
        "部分选中应显示 indeterminate"

    # 底部操作条：两个软按钮（主按钮仍唯一=#expBtn，故批量按钮必须 btn--soft）
    assert 'id="expSelExport" disabled>导出所选(0)</button>' in src, \
        "底部应有 #expSelExport，初始「导出所选(0)」且置灰"
    assert 'id="expSelDelete" disabled>删除所选(0)</button>' in src, \
        "底部应有 #expSelDelete，初始「删除所选(0)」且置灰"
    assert 'class="btn btn--soft rec-bulk__btn" id="expSelExport"' in src
    assert 'class="btn btn--soft rec-bulk__btn exp-bulk__del" id="expSelDelete"' in src
    assert "$('expSelExport').onclick = exportSelected;" in src
    assert "$('expSelDelete').onclick = deleteSelected;" in src
    assert "$('expBtn').onclick = doExport;" in src, "主按钮绑定不得被批量按钮挤掉"
    # 20261117 用户实测反馈：动作组改为随文卡片（紧贴结果卡），不再 fixed/不再预留 spacer；
    # 主按钮在有勾选时改名，避免与「导出所选」混淆（语义保留）
    assert 'id="expActions"' in src
    assert "exp-actions__spacer" not in src, "动作组已改随文卡片，不得再出现 spacer 占位"
    assert 'class="card exp-actions"' in src, "动作组须为随文卡片（card exp-actions）"
    # 20261127 用户反馈翻转：「导出 Excel 与导出所选均含末列「备注」照片（13 列 + 备注）」
    # 这类说明小字看累赘，已整条删除；导出列契约本身不变（13 列 + 末列备注照片，由
    # test_records_export_wiring / test_g1_query_center_bulk_e2e 的后端表头断言守护）。
    assert 'id="expModeHint"' not in src, "说明小字 expModeHint 已按用户要求移除，不得回流"
    assert "mainBtn.textContent = n > 0 ? '导出全部筛选结果' : '导出 Excel';" in src

    # 选择集状态必须存 ST（drawResults 整体重写 innerHTML，DOM 勾选态不可依赖）
    assert "sel: {}, total: 0, lastQuery: '', selBusy: false, delBusy: false, selErr: '' }" in src
    assert "ST.sel[id] = true;" in src and "delete ST.sel[id];" in src
    assert "Object.keys(ST.sel).filter(function (k) { return !!ST.sel[k]; })" in src
    # RCA #4：全选 pending 中行复选框禁用 + onchange 兜底还原
    assert "c.disabled = !!ST.selBusy;" in src, \
        "FROZEN 只限制删除，不得禁用行复选框（定稿可勾选导出）"
    assert "if (ST.selBusy) { ck.checked = !ck.checked; syncSelection(); return; }" in src
    # RCA #3：列表失败清空选择集并归零 total（防删不可见选择）
    assert "ST.total = 0;\n      clearSelection();" in src


# ====== ② 事件隔离：勾选不触发行跳转（键盘 Space 也不） ======

def test_a2_checkbox_and_delete_do_not_trigger_row_navigation():
    src = _read("v2_export.js")
    draw = _fn_body(src, "function drawResults(records, total) {")
    bind = _fn_body(src, "function bindSelection() {")

    # 行容器不再冒充 button：撤掉 role/tabindex/onkeydown，键盘可达性交给行内原生按钮
    assert 'role="button" tabindex="0"' not in draw, \
        "行容器不得再是 role=button（内嵌 checkbox 属非法/不可聚焦结构）"
    assert "row.onkeydown" not in draw, \
        "不得保留行级 onkeydown（否则键盘 Space 在复选框上会冒泡触发行跳转）"

    # 三层防护①：复选框自身 stopPropagation
    assert "ck.onclick = function (ev) { ev.stopPropagation(); };" in bind, \
        "复选框点击必须 stopPropagation"
    assert "ck.onchange = function () {" in bind, "勾选变化只更新选择集/计数"

    # 三层防护②：行级 closest 守卫（label 命中区/按钮区不触发行跳转）
    assert "row.onclick = function (ev) {" in draw
    assert "t.closest('.exp-row__ck, .exp-row__acts')" in draw, \
        "行点击须用 closest 分流复选框/按钮区"

    # 三层防护③：行内按钮自身 stopPropagation（既有行为保留）
    assert "if (viewBtn) viewBtn.onclick = function (ev) { ev.stopPropagation(); act(); };" in draw
    assert "btn.onclick = function (ev) {" in draw and "ev.stopPropagation();" in draw
    assert "delBtn.onclick = function (ev) {" in draw
    assert "ev.stopPropagation();" in draw and "confirmDeleteOne(row, tid);" in draw

    # 二次确认统一走页面内 confirmBox（内嵌浏览器不支持原生 confirm）
    confirm = _fn_body(src, "function confirmDeleteOne(row, tid) {")
    assert "var confirmFn = window.__ghz && window.__ghz.confirmBox;" in confirm
    assert "confirmFn('删除后该条判别记录将不可恢复；已复核定稿的记录不可删除。确定删除？', '删除')" in confirm


# ====== ③ 全选语义：命中全部（含未加载）/ 500 上限 / 筛选变化清空 ======

def test_a3_select_all_means_all_filter_hits_including_unloaded():
    src = _read("v2_export.js")
    sync = _fn_body(src, "function syncSelection() {")
    sel_all = _fn_body(src, "function selectAllHits() {")
    fetch_all = _fn_body(src, "function fetchAllTaskIds(query, total, seq, done) {")

    # 上限与后端 XLSX_MAX_TASKS=500 / 删除契约 1~500 同界
    assert "var over = total > 500;" in sync
    assert "if (total > 500) {" in sel_all
    assert "单次勾选上限 500 条" in sync and "单次勾选上限 500 条" in sel_all
    # >500 时全选禁用（不是「全选=已加载 50 条」）
    assert "selAll.disabled = pending || over || total === 0;" in sync
    assert "'全选载入中…'" in sync, "50<total≤500 分批拉取期间应给出载入反馈"
    # 截断场景明示「含未加载」
    assert "'（含未加载）'" in sync, "全选命中但列表截断时必须明示含未加载"
    # ≤50 直接勾选已加载全部；50<total≤500 分批拉全量 id
    assert "if (total <= LIST_LIMIT) {" in sel_all
    assert "fetchAllTaskIds(query, total, seq, function (err, ids) {" in sel_all
    assert "q.set('limit', '200');" in fetch_all, "分批拉取每批上限 200（后端封顶）"
    assert "q.set('offset', String(offset));" in fetch_all
    assert "ids.length >= total || ids.length >= 500" in fetch_all, "以首次 total 为界并去重封顶"
    assert "if (seq !== SEL_SEQ) return;" in fetch_all, "筛选变化后丢弃过期全选响应"

    # 筛选变化清空选择集（选择集导出/删除走 task_ids，不看当前筛选）
    ofc = _fn_body(src, "function onFilterChange() {")
    assert "beginQuery();" in ofc and "refreshCount();" in ofc, \
        "筛选变化必须先进入加载态/作废旧选择集，再发新查询"
    assert src.count("onFilterChange();") >= 6, \
        "标签/时间预设/自定义起止/点位/判别人六处筛选变化都应经 onFilterChange"
    clear = _fn_body(src, "function clearSelection() {")
    assert "ST.sel = {};" in clear and "SEL_SEQ++;" in clear
    # 20261127 用户反馈翻转：说明小字已删除（界面更干净）；但「筛选变化必须清空选择集」
    # 的**行为**不变，由上方 clearSelection/onFilterChange 断言继续钉死——删的是文案，不是行为。
    # 判定用「字符串字面量」而非裸子串：源码注释里会引用这句用户原话作登记说明。
    assert "'勾选记录后可批量导出或删除'" not in src, "说明小字已按用户要求移除，不得回流"
    assert "；改变筛选会清空已选。'" not in src, "尾部说明小字已移除，不得回流"


def test_a3b_query_change_invalidates_old_rows_and_handlers():
    """打回修复：筛选真正改变（含 server_today 到达使日期参数生效）时，必须立即
    把结果区换成加载态、ST.total 归零、清空选择集并递增查询代际；旧 DOM 的
    复选框/全选/行处理器捕获旧代际后不得再写选择集。"""
    src = _read("v2_export.js")
    bq = _fn_body(src, "function beginQuery() {")
    assert "QUERY_SEQ++;" in bq, "查询代际必须递增"
    assert "ST.total = 0;" in bq, "旧 total 必须立即归零（防旧全选/旧按钮按旧命中数启用）"
    assert "ST.sel = {};" in bq, "旧选择集必须立即清空"
    assert "SEL_SEQ++;" in bq, "在途全选拉取必须作废"
    assert "SEL_EPOCH = QUERY_SEQ;" in bq
    assert 'box.innerHTML = \'<div class="muted-note">正在加载结果…</div>\';' in bq, \
        "必须立即用加载占位替换旧行（弱网窗口内旧行不可点）"
    assert "syncSelection();" in bq, "批量按钮应立即回到 (0) 置灰"
    ofc = _fn_body(src, "function onFilterChange() {")
    assert "beginQuery();" in ofc and "refreshCount();" in ofc
    # server_today 到达使 today/month 的日期参数真正生效：同样必须先 beginQuery
    assert "beginQuery();\n          refreshCount();" in src, \
        "server_today 补刷前也必须作废旧列表/旧选择集"

    draw = _fn_body(src, "function drawResults(records, total) {")
    assert "var epoch = QUERY_SEQ;" in draw
    assert draw.count("if (epoch !== QUERY_SEQ) return;") >= 2, \
        "行本体/删除按钮都要校验查询代际（选择集写入点另由 bindSelection 守卫）"
    bind = _fn_body(src, "function bindSelection() {")
    assert "var epoch = QUERY_SEQ;" in bind
    assert "if (epoch !== QUERY_SEQ) { syncSelection(); return; }" in bind, \
        "旧代际复选框 onchange 不得写 ST.sel"
    assert "if (epoch !== QUERY_SEQ) return;" in bind, "旧代际全选 onchange 必须失效"

    for fn, guard in (("function exportSelected() {", "if (SEL_EPOCH !== QUERY_SEQ) { clearSelection(); return; }"),
                      ("function deleteSelected() {", "if (SEL_EPOCH !== QUERY_SEQ) { clearSelection(); return; }"),
                      ("function deleteRecords(ids, singleRow) {", "if (SEL_EPOCH !== QUERY_SEQ) { syncSelection(); return; }")):
        body = _fn_body(src, fn)
        assert guard in body, f"{fn} 缺少选择集代际校验"


def test_a3c_truncation_copy_tiers_match_caps():
    """打回修复：截断提示按 ≤500 / 501~5000 / >5000 三档给可执行指引；
    >500 不再承诺「全选可导出全部」，>5000 不再承诺「导出 Excel 可导出全部」。"""
    src = _read("v2_export.js")
    draw = _fn_body(src, "function drawResults(records, total) {")
    assert "var shownTotal = total > 0 ? total : records.length;" in draw
    assert "if (shownTotal > 5000) {" in draw
    assert "else if (shownTotal > 500) {" in draw
    assert "且超过筛选导出上限 5000 条，请先收窄筛选（筛选导出上限 5000 行）" in draw
    assert "请收窄筛选后分批导出/删除（每批≤500 条）" in draw
    assert "勾选「全选」可批量导出/删除全部命中" in draw
    # >5000 档不得出现「按当前筛选导出全部」（后端 EXPORT_ROW_LIMIT=5000 会 400）
    m = re.search(r"if \(shownTotal > 5000\) \{\s*tip = ([^;]+);", draw, re.S)
    assert m and "按当前筛选导出全部" not in m.group(1), \
        f">5000 档截断提示不得承诺筛选导出全部：{m.group(1) if m else '未找到分支'}"
    # 501~5000 档允许筛选导出，但不得暗示全选可用
    m2 = re.search(r"else if \(shownTotal > 500\) \{\s*tip = ([^;]+);", draw, re.S)
    assert m2 and "全选" not in m2.group(1), \
        f">500 档截断提示不得暗示全选可用：{m2.group(1) if m2 else '未找到分支'}"

    sync = _fn_body(src, "function syncSelection() {")
    assert "if (total > 5000) {" in sync
    assert "且超过筛选导出上限 5000 条，请先收窄筛选" in sync
    assert "请收窄筛选后「全选」，或点「导出 Excel」按当前筛选导出全部" in sync
    # 含定稿选中时追加「仅可导出」提示
    assert "仅可导出（定稿不可删）" in sync


# ====== ④ 删除契约：DELETE ?task_ids= / 部分失败逐条如实反馈 ======

def test_a4_batch_delete_contract_and_per_item_feedback():
    src = _read("v2_export.js")
    dele = _fn_body(src, "function deleteRecords(ids, singleRow) {")

    # 端点/方法/文本主键
    assert "callApi('/api/v2/projects/' + ST.pid + '/records?' + q.toString()," in dele
    assert "{ method: 'DELETE' }, 30000)" in dele, "必须按契约用 DELETE"
    assert "q.set('task_ids', ids.join(','));" in dele, \
        "task_ids 必须是逗号分隔的文本主键（不做整数转换）"
    code_only = "\n".join(l for l in src.splitlines() if not l.strip().startswith("//"))
    assert "parseInt" not in code_only and "Number(c.dataset.taskId" not in code_only, \
        "前端不得把 task_id 转数字"

    # 成功响应逐字段消费：deleted / skipped / warnings
    assert "var skipped = Array.isArray(resp.skipped) ? resp.skipped : [];" in dele
    assert "var warnings = Array.isArray(resp.warnings) ? resp.warnings : [];" in dele
    assert "typeof resp.deleted === 'number'" in dele
    assert "skippedIds[sid] = true;" in dele and "delete ST.sel[id];" in dele, \
        "已删除 id 从选择集剔除，skipped 保留勾选"

    # 单行删除：成功后移除该行并刷新命中数/总数
    assert "singleRow.remove();" in dele
    assert "if (deleted > 0) refreshCount();" in dele, "删除成功后必须刷新命中数/列表"

    # 批量结果逐条如实反馈（toast：成功 N 条 / 跳过 M 条含原因；明细留信息条）
    assert "toast('已删除 ' + deleted + ' 条'" in dele
    assert "'；跳过/告警 ' + (skipped.length + warnings.length) + ' 条（' + reasonText + '）'" in dele
    assert "已删除 ' + deleted + ' 条记录" in dele
    assert "msg.textContent = text;" in dele

    # 错误码中文映射：400/403/404/409/503（不裸英文 detail）；409 明示定稿
    for text in ("删除参数不合法（已选记录需为 1~500 条）", "无权删除所选记录",
                 "记录不存在或不属于本项目", "已复核定稿记录", "删除服务暂不可用"):
        assert text in dele, f"删除错误文案缺：{text}"
    assert "st === 409" in dele and "整批未删除" in dele, "409 应说明整批拒绝语义"
    # 401 与全站同口径清 token 回登录
    assert "localStorage.removeItem('ghz_token')" in dele and "location.href = '/login'" in dele

    # 二次确认（批量）
    ds = _fn_body(src, "function deleteSelected() {")
    assert "window.__ghz && window.__ghz.confirmBox" in ds
    assert "confirmFn('删除所选 ' + ids.length + ' 条判别记录" in ds


def test_a5_delete_contract_matches_backend_route():
    """前端映射必须与后端已落地的 DELETE 端点逐字同契约（防两侧漂移）。"""
    routes = (BACKEND / "record_routes.py").read_text(encoding="utf-8")
    pa = (BACKEND / "project_auth.py").read_text(encoding="utf-8")
    assert '@router.delete("/projects/{pid}/records")' in routes
    assert "task_ids: Optional[str] = None" in routes
    assert 'out: Dict[str, Any] = {"ok": True, "deleted": len(deleted_ids), "skipped": skipped}' in routes
    assert 'detail="task_ids must be a non-empty list"' in routes
    assert 'detail="record not found"' in routes
    assert "only the record author or project owner/admin can delete the record" in routes
    assert 'detail=f"{_pa._FINALIZED_DETAIL}：" + "、".join(finalized)' in routes
    assert '_FINALIZED_DETAIL = "记录已复核定稿，不可删除"' in pa
    assert "status_code=503" in routes
    # 审计留痕（删除前后两段，绝不静默销毁）
    assert 'v2._audit("record_delete"' in routes
    assert '"record_delete_result"' in routes


# ====== ⑤ 导出所选复用 doExport（不另造第二条 export.xlsx? 拼接） ======

def test_a6_selected_export_reuses_doexport_single_source():
    src = _read("v2_export.js")
    exp = _fn_body(src, "function exportSelected() {")
    do = _fn_body(src, "function doExport() {")
    assert "EXPORT_OVERRIDE = { ids: ids.slice(), btn: btn, msg: $('expBulkMsg')," in exp
    assert "doExport();" in exp, "导出所选必须复用 doExport"
    assert "q.set('task_ids', ov.ids.join(','));" in do
    assert "fetchBlob('/api/v2/projects/' + ST.pid + '/records/export.xlsx?' + q.toString())" in do
    # 既有单一来源不变量：export.xlsx? 唯一拼接点；buildQuery 恰两处赋值
    assert src.count("export.xlsx?") == 1, "选择集导出不得另造 export.xlsx? 拼接点"
    assert src.count("= buildQuery()") == 2, "buildQuery 应仍为命中数/筛选导出两处调用"
    # 选择集错误分档与 ④ 同口径
    assert "导出参数不合法（已选记录需为 1~500 条）" in do
    assert "Excel 导出组件缺失（openpyxl），请联系管理员" in do


# ====== ⑥ 样式与版本联动 ======

def test_a7_styles_and_version_pins():
    css = _read("styles.css")
    for cls in (".exp-row__ck{", ".exp-ck{", ".exp-row__body{", ".exp-row--on{",
                ".exp-head{", ".exp-selall{", ".exp-selinfo{", ".exp-bulk{",
                ".exp-bulk__del{", ".exp-row__del{"):
        assert cls in css, f"styles.css 缺 G1 ⑧批量选择样式 {cls}"
    # 复选框触控 40×44 基线
    ck = re.search(r"\.exp-row__ck\{([^}]*)\}", css)
    assert ck and "width:40px" in ck.group(1) and "min-height:44px" in ck.group(1)

    html = _read("index.html")
    sw = _read("geohazard-sw.js")
    # 20261118 分支C·断言翻转登记：styles v41→42 / CACHE v48→v49 为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    assert "styles.css?v=46" in html
    assert "v2_export.js?v=16" in html
    assert "'/static/styles.css?v=46'" in sw
    assert "'/static/v2_export.js?v=16'" in sw
    assert "const CACHE = 'geohazard-v59';" in sw
    assert "v43：G1 ⑧批量操作 RCA 修复" in sw and "v2_export v9" in sw, \
        "v43 注释链应登记本轮 RCA 修复与 v9/styles v37"
    assert "v44：查询中心底部动作组改随文卡片" in sw
    assert "v42：G3 ⑥结果页删除冗余底部" in sw, "v42 历史（G3 收口）应保留"
    assert "G1 打回修复" in sw and "v2_export v8" in sw, "v42 的 G1 打回修复历史应保留"
    assert "查询中心批量勾选/全选/行与批量删除/导出所选" in sw
    assert "v46：" in sw and "UX 触控热区" in sw and "styles v39" in sw, \
        "注释链应前进到 v46（20261117 UX 触控热区：复选框 36px 热区，登记翻转）"
    assert "v60：" not in sw, "不得残留更晚的中间态（20261208 Stage 6 终审登记：v59 为 Stage 6 终审实机修复 bump（v3_result_enhance js v2——annotations 契约归一化/复核人 None 兜底/留痕卡去重/隐藏显示按钮；v3_stage6_routes 复核人姓名修复）合法 bump，哨兵顺延到 v60；上一轮 v58 为 Stage 6 过程透明流+图文联动 bump）"
    assert "v41：G3 ⑥现场照片区块" in sw, "CACHE 注释链保留已发布 v41 记录"

    # 出口面保持逐字不变（既有测试钉死；新能力内部实现，不扩 __ghzV2Export）
    assert "window.__ghzV2Export = { renderExport: renderExport, buildQuery: buildQuery };" in _read("v2_export.js")


def test_a8_409_frozen_rows_and_fixed_actions_static():
    """RCA #5/#6：409 detail 的 ts_* 映射回行、取消定稿行勾选并禁用；
    底部动作组 position:fixed；#3/#4 的防护在 test_a1 已断言。"""
    src = _read("v2_export.js")
    parse = _fn_body(src, "function parseFrozenIds(detail) {")
    m = re.search(r"String\(detail \|\| ''\)\.match\(/(.+?)/g\)", parse)
    assert m and m.group(1) == "ts_[0-9A-Za-z_-]+", \
        "409 detail 提取正则须匹配契约 task_id 的 [A-Za-z0-9_-]（record_routes.py:640）"
    assert re.findall(m.group(1), "记录已复核定稿，不可删除：ts_a-b_c、ts_x9") == \
        ["ts_a-b_c", "ts_x9"], "含 -/_ 的 task_id 必须能完整映射回行"
    mark = _fn_body(src, "function markFrozenRows(ids) {")
    assert "FROZEN[id] = true; delete ST.sel[id];" in mark, \
        "409 后定稿行取消勾选（其余选中项保留）"
    assert "exp-frozen-badge" in mark
    assert "ck.checked = false;" in mark and "ck.disabled = true" not in mark, \
        "定稿行不得禁用复选框（可重新勾选导出）"
    assert "del.disabled = true" in mark, "定稿行删除按钮必须禁用"

    dele = _fn_body(src, "function deleteRecords(ids, singleRow) {")
    assert "var ids = selectedIds();" in _fn_body(src, "function deleteSelected() {")
    assert "var ids = selectedIds();" in _fn_body(src, "function exportSelected() {")
    assert ".filter(function (id) { return !FROZEN[id]; });" in dele, \
        "定稿 task_id 永不送入 DELETE"
    assert "已取消 ' + frozenIds.length + ' 条定稿记录的勾选" in dele
    assert "其余 ' + remain + ' 条仍选中，可重试删除" in dele
    exp = _fn_body(src, "function exportSelected() {")
    assert "FROZEN[id]" not in exp, "定稿记录必须可进入选择集导出"
    assert "if (FROZEN[String(tid)]) { toast('该记录已复核定稿，不可删除'); return; }" in src, \
        "单删入口仍需拦截已定稿行"
    assert "已定稿：可导出，不可删" in mark, "徽标须明示可导出、不可删"

    css = _read("styles.css")
    # 20261127 用户反馈翻转：.exp-mode-hint（导出列说明小字）已删除，其样式一并移除
    for cls in (".exp-actions{",
                ".exp-row--frozen{", ".exp-frozen-badge{"):
        assert cls in css, f"styles.css 缺 RCA #5/#6 样式 {cls}"
    assert ".exp-mode-hint{" not in css, "说明小字样式已随元素移除，不得回流"
    assert ".exp-actions__spacer" not in css, "动作组改随文卡片后 spacer 样式须一并移除"
    act = re.search(r"\.exp-actions\{([^}]*)\}", css)
    assert act and "position:fixed" not in act.group(1), \
        "20261117 反馈修复：动作组不得再 fixed 悬浮（须随文卡片，紧贴结果卡）"
    assert act and "margin-top" in act.group(1), "随文动作卡须有上间距与结果卡分隔"
