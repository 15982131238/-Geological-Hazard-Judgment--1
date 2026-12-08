# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_batch_wiring_delete_export.py - 三分支批量删除/导出所选跨支接线收口

A/B/C 三支各自交付后的「批量记录操作」接线面汇总验证：只读实际源码，零浏览器、
零出网、零写库。四个面都是单支结构测试收不住的跨文件/跨支不变量：

① **删除所选 → DELETE /records?task_ids=**：v2_export.js `deleteSelected` 只做
   二次确认并转交 `deleteRecords`；`deleteRecords` 以 `q.set('task_ids', ids.join(','))`
   发送**文本主键集合**（project_tasks.task_id TEXT PRIMARY KEY，形如 ts_…，绝不
   转整数），方法 DELETE，500 上限与后端 XLSX_MAX_TASKS=500 同界；成功后按
   `deleted/skipped/warnings` 逐条如实反馈并 refreshCount，409 明示「已复核定稿」
   整批未删。后端锚点：record_routes.py:1728 路由、:468 `_parse_task_ids_param`、
   :1832 定稿 409、:1840/:1970 删除前后两段审计（绝不静默销毁）。
② **导出所选 → GET export.xlsx?task_ids=**：`exportSelected` 组装选择集后复用
   `doExport`；选择集分支只设 task_ids（文本主键原值，逗号分隔），复用唯一
   `export.xlsx?` 拼接点，`fetchBlob` 不设 method（fetch 默认 GET）且带 Bearer。
   后端锚点：record_routes.py:555 路由、:587 `_parse_task_ids_param`、:606
   `include_photo_column=True`（13 列 + 末列「现场照片」）、:601-603 记录缺失 404。
③ **四要素与事件隔离**：行复选框 `.exp-ck[data-task-id]`、全选 `#expSelAll`、
   导出所选 `#expSelExport`、删除所选 `#expSelDelete` 四要素在位；复选框自身
   stopPropagation + 行级 `closest('.exp-row__ck, .exp-row__acts')` 守卫 + 行内
   按钮 stopPropagation 三层隔离，行容器不再冒充 button（无 role/tabindex/
   onkeydown），勾选/删除不会误触发行跳转（v2_export.js:389-412、:516）。
④ **v2_result.js 无 resBackList 残留**：G3 收口已删正文底部冗余「返回点位记录」
   按钮，只保留顶栏 #resBack 单一返回出口（返回路由表达式全文件恰一处）。
⑤ **版本三处一致**：index.html ?v= 引用 ↔ geohazard-sw.js ASSETS ↔ 既有版本钉死
   测试（A/B/C 交付文件中含 ?v=/CACHE 字面量的代码行）逐字对账；CACHE 名三方
   一致（G4 工单终值 v42）且注释链合并登记本轮批量删除/导出与弱网修复（v43/v44
   为同批中间态，已收敛并入 v42；v41 等已发布记录保留）。字面量只从代码行抽取，
   剔除 docstring/注释（个别文件 docstring 存历史版本属文档滞后，不参与对账）。

本文件不新增任何产品行为，只把三支交付后的事实固化为可直接运行的 pytest 静态断言。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
BACKEND = ROOT / "13_backend"
TESTS = ROOT / "12_tests" / "frontend"

# ⑤ 参与版本钉死的交付测试（A/B/C 三支 frontend 清单中实际含 ?v=/CACHE 字面量的文件）。
# 只从**代码行**抽取字面量，见 `_python_code_lines`。
_PIN_FILES = (
    # B 支
    "test_g1_query_center_bulk.py",                 # v2_export v9 / styles v37 / CACHE v43
    "test_w2_del_query_center.py",                  # v2_export v9 / v2_map v25 / v2_ui v8 / CACHE v43
    "test_web_export_screen.py",                    # v2_export v9
    "test_w5_members_invite_static_structure.py",   # v2_export v9 等
    # C 支
    "test_g3_result_photos_static.py",              # v2_result v6 / CACHE v43
    "test_g3_result_back_button_cleanup.py",        # v2_result v6 / CACHE v43
    # B/C 共同覆盖的屏结构测试（缓存版本与相邻屏版本）
    "test_map_amap_fallback.py",                    # CACHE v43
    "test_map_locate_toggle.py",                    # CACHE v43
    "test_w1_locate_diag_manual_coord.py",          # CACHE v43
    "test_w1_shell_structure.py",                   # v2_result v6 / styles v37
    "test_w3_capture_structure.py",                 # v2_result v6 等
    "test_w3_capture_result_edit_structure.py",     # v2_result v6 等
)


def _read_static(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _read_backend(name: str) -> str:
    return (BACKEND / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """顶层函数体：函数头到首个『行首两空格 + }』（v2_export.js 两空格缩进口径）。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


def _js_code_only(src: str) -> str:
    """剔除整行 // 注释后的 JS 代码文本（注释里的历史说明不参与代码断言）。"""
    return "\n".join(l for l in src.splitlines()
                     if l.strip() and not l.strip().startswith("//"))


def _python_code_lines(path: Path) -> str:
    """剔除三引号块与整行 # 注释后的 Python 代码行——版本字面量只从代码行抽取。"""
    src = path.read_text(encoding="utf-8")
    src = re.sub(r'"""[\s\S]*?"""', "", src)
    src = re.sub(r"'''[\s\S]*?'''", "", src)
    return "\n".join(l for l in src.splitlines()
                     if l.strip() and not l.strip().startswith("#"))


def _version_refs(text: str, pattern: str) -> dict[str, str]:
    """抽取 (完整路径, 版本号) 对；同一路径出现多个版本立即失败（防静默覆盖）。"""
    refs: dict[str, str] = {}
    for path, ver in re.findall(pattern, text):
        assert path not in refs or refs[path] == ver, f"同一路径存在多个版本：{path}"
        refs[path] = ver
    return refs


# ====== ① 删除所选：DELETE /records?task_ids=（文本主键集合） ======

def test_delete_selected_calls_delete_records_with_text_task_ids():
    src = _read_static("v2_export.js")
    ds = _fn_body(src, "function deleteSelected() {")
    dele = _fn_body(src, "function deleteRecords(ids, singleRow) {")

    # 按钮 → 二次确认 → deleteRecords（统一入口，不另造第三条删除链路）
    assert "var ids = selectedIds();" in ds, "删除所选必须取 ST.sel 选择集"
    assert "window.__ghz && window.__ghz.confirmBox" in ds, \
        "删除所选必须走页面内 confirmBox 二次确认"
    assert "confirmFn('删除所选 ' + ids.length + ' 条判别记录" in ds
    assert "deleteRecords(ids, null);" in ds

    # 端点/方法/参数：DELETE /api/v2/projects/{pid}/records?task_ids=ts_a,ts_b
    assert "q.set('task_ids', ids.join(','));" in dele, \
        "DELETE 必须用逗号分隔的 task_ids 选择集（不做整数转换）"
    assert dele.count("q.set(") == 1, "删除选择集只应有 task_ids 一个查询参数"
    assert "callApi('/api/v2/projects/' + ST.pid + '/records?' + q.toString()," in dele
    assert "{ method: 'DELETE' }, 30000)" in dele, "必须按契约用 DELETE"

    # 文本主键：入参 String 归一化；代码行无 parseInt/Number(taskId) 把 ts_ 主键转数字
    assert "return String(v == null ? '' : v);" in dele
    code = _js_code_only(src)
    assert "parseInt" not in code, "v2_export.js 不得把 task_id 转整数"
    assert not re.search(r"Number\([^;\n]*taskId", code), \
        "v2_export.js 不得对 data-task-id 做 Number 转换"
    assert "ids.join(',')" in dele

    # 前后端同界：前端先拦 1~500（后端 XLSX_MAX_TASKS=500）
    assert "if (ids.length > 500) { toast('单次最多删除 500 条，请减少勾选'); return; }" in dele
    assert "if (!ids.length || ST.delBusy || ST.selBusy) return;" in dele

    # 部分失败逐条如实反馈：deleted / skipped / warnings + 明细留在信息条
    assert "var skipped = Array.isArray(resp.skipped) ? resp.skipped : [];" in dele
    assert "var warnings = Array.isArray(resp.warnings) ? resp.warnings : [];" in dele
    assert "typeof resp.deleted === 'number'" in dele
    assert "skippedIds[sid] = true;" in dele and "delete ST.sel[id];" in dele, \
        "已删 id 从选择集剔除，skipped 保留勾选供用户处理"
    assert "未删除任何记录" in dele and "跳过" in dele and "收尾告警" in dele
    assert "msg.textContent = text;" in dele, "逐条明细必须写入 #expBulkMsg"
    assert "if (deleted > 0) refreshCount();" in dele, "有实际删除才刷新命中数/列表"

    # 错误码中文映射：400/403/404/409/503；409 明示定稿记录整批未删
    for text in ("删除参数不合法（已选记录需为 1~500 条）",
                 "无权删除所选记录（他人记录仅作者或项目负责人/管理员可删）",
                 "记录不存在或不属于本项目",
                 "所选记录含已复核定稿记录，整批未删除",
                 "删除服务暂不可用（存储/审计依赖异常），请稍后重试"):
        assert text in dele, f"删除错误文案缺：{text}"
    assert "st === 409" in dele and "整批未删除" in dele

    # 后端锚点（跨支一致）：DELETE 路由 + 文本主键解析 + 定稿红线 + 审计留痕
    routes = _read_backend("record_routes.py")
    assert '@router.delete("/projects/{pid}/records")' in routes
    assert "task_ids: Optional[str] = None" in routes
    assert "def _parse_task_ids_param(" in routes
    assert "XLSX_MAX_TASKS = 500" in routes
    assert 'detail=f"{_pa._FINALIZED_DETAIL}：" + "、".join(finalized)' in routes
    assert 'v2._audit("record_delete"' in routes, "删除前必须写意图审计"
    assert '"record_delete_result"' in routes, "删除后必须写结果审计"
    auth = _read_backend("project_auth.py")
    assert '_FINALIZED_DETAIL = "记录已复核定稿，不可删除"' in auth
    assert "def finalized_task_ids(" in auth
    am = _read_backend("auth_module.py")
    assert "task_id     TEXT PRIMARY KEY" in am, \
        "记录主键为文本 task_id（project_tasks），前端不得按整数处理"


# ====== ② 导出所选：GET export.xlsx?task_ids=（同一文本主键集合） ======

def test_export_selected_calls_export_xlsx_with_text_task_ids():
    src = _read_static("v2_export.js")
    exp = _fn_body(src, "function exportSelected() {")
    do = _fn_body(src, "function doExport() {")
    fb = _fn_body(src, "function fetchBlob(path) {")

    # 选择集 → doExport（复用既有 fetchBlob/下载/错误分档，不另造拼接点）
    assert "var ids = selectedIds();" in exp
    assert "if (ids.length > 500) { toast('单次最多导出 500 条，请减少勾选'); return; }" in exp
    assert "EXPORT_OVERRIDE = { ids: ids.slice()," in exp
    assert "doExport();" in exp

    # 选择集分支只发 task_ids（文本主键原值，逗号分隔），不发筛选参数
    ov_branch = do[do.index("if (ov) {"):do.index("} else {")]
    assert "q = new URLSearchParams();" in ov_branch
    assert "q.set('task_ids', ov.ids.join(','));" in ov_branch
    assert ov_branch.count("q.set(") == 1, "选择集导出只应有 task_ids 一个查询参数"
    assert "buildQuery()" not in ov_branch, "选择集导出必须忽略当前筛选（后端 task_ids 优先）"
    assert "fetchBlob('/api/v2/projects/' + ST.pid + '/records/export.xlsx?' + q.toString())" in do
    # 唯一拼接点：避免两条 export.xlsx? 链路漂移
    assert src.count("export.xlsx?") == 1

    # GET 语义 + 鉴权：fetchBlob 不覆盖 method（fetch 默认 GET），令牌只进 Authorization 头
    assert "fetch(base + path, {" in fb
    assert "method:" not in fb, "fetchBlob 不得指定非 GET 方法（选择集导出为 GET export.xlsx）"
    assert "'Authorization': 'Bearer ' + (window.__ghzToken || '')" in fb
    assert "return res.blob();" in fb

    # 选择集来自 ST.sel 的字符串键（Object.keys 结果即文本 task_id）
    sel = _fn_body(src, "function selectedIds() {")
    assert "Object.keys(ST.sel).filter(function (k) { return !!ST.sel[k]; })" in sel
    # 全选分批拉取同样读取 rec.task_id 文本原值
    fetch_all = _fn_body(src, "function fetchAllTaskIds(query, total, seq, done) {")
    assert "String((rec && rec.task_id) || '')" in fetch_all

    # 后端锚点：GET xlsx 路由 + task_ids 解析 + 末列现场照片 + 缺记录 404
    routes = _read_backend("record_routes.py")
    assert '@router.get("/projects/{pid}/records/export.xlsx")' in routes
    assert "task_ids: Optional[str] = None" in routes
    assert "ids = _parse_task_ids_param(task_ids)" in routes
    assert "include_photo_column=True" in routes
    assert 'XLSX_PHOTO_COLUMN = "备注"' in routes
    assert "if len(rows) != len(ids):" in routes and 'detail="record not found"' in routes
    assert "openpyxl" in routes and "status_code=503" in routes, \
        "依赖缺失应 503，不得裸 500"


# ====== ③ 四要素在位 + 勾选/行跳转事件隔离 ======

def test_bulk_controls_present_and_row_events_isolated():
    src = _read_static("v2_export.js")
    render = _fn_body(src, "function renderExport(main, pid) {")
    draw = _fn_body(src, "function drawResults(records, total) {")
    bind = _fn_body(src, "function bindSelection() {")

    # 四要素 1/4：行复选框（data-task-id = 文本主键原值，缺值禁用）
    assert 'class="exp-row__ck"' in draw
    assert 'type="checkbox" class="exp-ck" data-task-id="' in draw
    assert "esc(rec.task_id)" in draw, "复选框 data-task-id 必须取记录 task_id（文本）"
    assert "(rec.task_id ? '' : ' disabled')" in draw, "缺 task_id 时复选框必须禁用"
    # 四要素 2/4：列表头全选/取消全选
    assert 'id="expSelAll"' in draw
    assert 'id="expSelAllText"' in draw and ">全选</span>" in draw
    assert "if (ST.total > 0 && selectedCount() >= ST.total) clearSelection();" in bind
    assert "else selectAllHits();" in bind
    # 四要素 3/4、4/4：底部「导出所选(N)」「删除所选(N)」，初始 0 选中置灰
    assert 'id="expSelExport" disabled>导出所选(0)</button>' in render
    assert 'id="expSelDelete" disabled>删除所选(0)</button>' in render
    assert "$('expSelExport').onclick = exportSelected;" in render
    assert "$('expSelDelete').onclick = deleteSelected;" in render
    assert "$('expBtn').onclick = doExport;" in render, "主按钮绑定不得被批量按钮挤掉"

    # 计数/置灰全部从 ST.sel 派生（drawResults 整体重写 innerHTML，不依赖 DOM 勾选态）
    sync = _fn_body(src, "function syncSelection() {")
    assert "var n = selectedCount();" in sync
    assert "expBtn.disabled = busy || n === 0;" in sync
    assert "expBtn.textContent = '导出所选(' + n + ')';" in sync
    assert "delBtn.disabled = busy || n === 0;" in sync
    assert "delBtn.textContent = '删除所选(' + n + ')';" in sync
    assert "ST.sel[" in bind and "delete ST.sel[" in bind

    # 事件隔离①：复选框自身 stopPropagation（点击/键盘 Space 都只勾选）
    assert "ck.onclick = function (ev) { ev.stopPropagation(); };" in bind
    assert "ck.onchange = function () {" in bind
    # 事件隔离②：行级 closest 守卫——命中复选框区/按钮区不触发行跳转
    assert "row.onclick = function (ev) {" in draw
    assert "t.closest('.exp-row__ck, .exp-row__acts')" in draw
    # 事件隔离③：行内「查看结果/在地图上查看/删除」按钮自身 stopPropagation
    assert draw.count("ev.stopPropagation();") >= 3, \
        "行内三个按钮都应各自 stopPropagation"
    assert "delBtn.onclick = function (ev) {" in draw
    assert "confirmDeleteOne(row, tid);" in draw
    # 行容器不再冒充 button：无 role/tabindex/按键处理（否则键盘 Space 会冒泡跳转）
    assert 'role="button" tabindex="0"' not in draw
    assert "row.onkeydown" not in draw
    # 旧查询代际的行/按钮处理器一律失效（弱网下旧行不可再被勾选/删除）
    assert "var epoch = QUERY_SEQ;" in draw and "var epoch = QUERY_SEQ;" in bind
    assert "if (epoch !== QUERY_SEQ) { syncSelection(); return; }" in bind


# ====== ④ v2_result.js：resBackList 残留清零，单一返回出口 ======

def test_result_page_has_no_resbacklist_residue():
    res = _read_static("v2_result.js")
    # 正向控制：顶栏返回保留（防「文件被清空/改名」式的假通过）
    assert 'id="resBack"' in res and 'aria-label="返回点位"' in res
    # 反向：G3 收口删除的底部冗余按钮 id 与文案均不得回流
    assert "resBackList" not in res, "冗余按钮 id 不应残留（含 onclick 绑定）"
    assert "返回点位记录" not in res, "冗余按钮文案不应残留"
    # 返回路由表达式全文件恰一处（只剩顶栏 #resBack）
    route = "go(point.id ? ('p/' + pid + '/records/' + point.id) : ('p/' + pid + '/map'));"
    assert res.count(route) == 1, "返回点位记录的路由表达式应只剩顶栏 resBack 一处"
    # 全 statics JS/index 不得再引用被删 id（styles 依赖由既有收口测试覆盖）
    for f in sorted(STATIC.glob("*.js")) + [STATIC / "index.html"]:
        text = f.read_text(encoding="utf-8", errors="ignore")
        assert "resBackList" not in text, f"{f.name} 残留 resBackList 引用"


# ====== ⑤ 版本三处一致：index.html ↔ SW ASSETS ↔ 版本钉死测试 ======

def test_versions_consistent_across_index_sw_and_pin_tests():
    html = _read_static("index.html")
    sw = _read_static("geohazard-sw.js")

    index_refs = _version_refs(html, r'(?:src|href)="(/static/[^"]+\?v=(\d+))"')
    sw_refs = _version_refs(sw, r"'(/static/[^']+\?v=(\d+))'")
    assert index_refs and sw_refs, "index/SW 应存在版本化静态引用"
    # index ↔ SW 双向逐字闭环（残留旧 ASSETS 在 cache-first 下永远命不中，预缓存形同虚设）
    assert set(index_refs) == set(sw_refs), (
        f"index 与 SW 版本化引用集合不一致：仅 index 有 {sorted(set(index_refs) - set(sw_refs))}，"
        f"仅 SW 有 {sorted(set(sw_refs) - set(index_refs))}")

    index_by_name = {p[len("/static/"):].split("?v=")[0]: v for p, v in index_refs.items()}
    sw_by_name = {p[len("/static/"):].split("?v=")[0]: v for p, v in sw_refs.items()}

    # 从交付测试的**代码行**抽取钉死字面量：文件名 -> {(版本, 钉死文件)}
    pins: dict[str, set[tuple[str, str]]] = {}
    for fname in _PIN_FILES:
        path = TESTS / fname
        assert path.is_file(), f"版本钉死文件缺失：{fname}"
        for lit in re.findall(r"['\"]([^'\"]+\.(?:js|css)\?v=\d+)['\"]",
                              _python_code_lines(path)):
            m = re.match(r"^(?:/static/)?([\w./-]+\.(?:js|css))\?v=(\d+)$", lit)
            assert m, f"{fname} 钉死字面量形态异常：{lit}"
            pins.setdefault(m.group(1), set()).add((m.group(2), fname))

    # 本轮批量删除/导出涉及的三个资产必须被钉死（否则三处对账没有锚点）
    assert {"v2_export.js", "v2_result.js", "styles.css"} <= set(pins), \
        f"批量删除/导出接线资产未被钉死测试覆盖，实际钉了 {sorted(pins)}"

    def _resolve(by_name: dict[str, str], name: str, where: str,
                 pinners: set[str]) -> str:
        hits = [k for k in by_name if k == name or k.endswith("/" + name)]
        assert len(hits) == 1, (
            f"钉死资产 {name} 在 {where} 中的匹配数应为 1，实际 {hits}"
            f"（钉死文件：{sorted(pinners)}）")
        return hits[0]

    # 三方逐字一致：钉死字面量 = index 实际版本 = SW ASSETS 实际版本
    for name, occ in sorted(pins.items()):
        pinners = {o[1] for o in occ}
        ik = _resolve(index_by_name, name, "index.html", pinners)
        sk = _resolve(sw_by_name, name, "SW ASSETS", pinners)
        for ver, fname in sorted(occ):
            assert index_by_name[ik] == ver, (
                f"版本三方不一致：{fname} 钉死 {name}?v={ver}，"
                f"index.html 实际 v{index_by_name[ik]}")
            assert sw_by_name[sk] == ver, (
                f"版本三方不一致：{fname} 钉死 {name}?v={ver}，"
                f"SW ASSETS 实际 v{sw_by_name[sk]}")

    # CACHE 名三方一致：钉死测试之间无分叉 + 与 SW 实际 CACHE 相等
    cache_pins: set[int] = set()
    for fname in _PIN_FILES:
        cache_pins |= {int(x) for x in
                       re.findall(r"geohazard-v(\d+)", _python_code_lines(TESTS / fname))}
    assert cache_pins, "版本钉死测试应钉死 CACHE 名"
    cm = re.search(r"const CACHE = 'geohazard-v(\d+)'", sw)
    assert cm, "SW 应有 const CACHE = 'geohazard-vN'"
    assert cache_pins == {int(cm.group(1))}, (
        f"CACHE 三方不一致：钉死测试钉 {sorted(cache_pins)}，"
        f"SW 实际 v{cm.group(1)}")

    # SW 注释链前进到 v43（G1 RCA 修复）：v42 的 G3 收口与 G1 批量/打回修复历史保留，
    # 已发布 v41 及更早记录保留（版本-功能互证）
    assert "v43：" in sw and "G1 ⑧批量操作 RCA 修复" in sw
    assert "v42：" in sw and "查询中心批量勾选/全选/行与批量删除/导出所选" in sw
    assert "DELETE records?task_ids=" in sw
    assert "GET export.xlsx?task_ids=" in sw
    assert "G1 打回修复" in sw
    assert "v44：查询中心底部动作组改随文卡片" in sw
    assert "v42：G3 ⑥结果页删除冗余底部" in sw
    assert "v46：" in sw and "UX 触控热区" in sw and "styles v39" in sw, \
        "注释链应前进到 v46（20261117 UX 触控热区：复选框 36px 热区等 A-tap high 清零）"
    assert "v60：" not in sw, "不得残留更晚的中间态（20261208 Stage 6 终审登记：v59 为 Stage 6 终审实机修复 bump（v3_result_enhance js v2——annotations 契约归一化/复核人 None 兜底/留痕卡去重/隐藏显示按钮；v3_stage6_routes 复核人姓名修复）合法 bump，哨兵顺延到 v60；上一轮 v58 为 Stage 6 过程透明流+图文联动 bump）"
