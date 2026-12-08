# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_records_export_wiring.py - 跨分支接线验证：④记录「导出所选」→ xlsx 选择集

**本文件原为 test_records_docx_wiring.py**（G2 时代「导出所选」产出 docx zip）。G1 起
产品决策把④「导出所选」改为 xlsx：后端 `GET /records/export.xlsx?task_ids=ts_a,ts_b`
（13 列 + 末列「备注」），docx 端点仍保留但不再由该按钮调用。本文件随之翻转为
**钉死新 xlsx 接线**（覆盖等价或更强，未删任何断言面）。docx 端点自身的后端契约仍由
`12_tests/e2e/test_records_export_docx.py` / `test_records_docx_content.py` 覆盖。

A 分支（前端 14_miniapp/static）与 B 分支（后端 13_backend/record_routes.py +
12_tests/e2e/test_records_export_xlsx_selected.py）分别交付后，本文件只做**静态读
文件**的接线核对（零浏览器、零网络、零启动服务、零写库）：

① v2_map.js 确实向 GET /api/v2/projects/{pid}/records/export.xlsx?task_ids=<逗号拼接>
   发请求（Bearer 头），且 v2_map.js 内不再有 export-docx 调用残留；id 来源是勾选
   复选框的 data-task-id 原值（文本主键，不做类型转换）。
② ④记录列表批量选择三件套在位：复选框 .rec-ck / 全选 #recSelAll / 导出所选 #recExport
   （v2_map.js:862 / :868 / :906），且「勾选不触发行跳转」由**结构 + 事件逻辑**双重
   保证：复选框与 button.rec-item 并列（label 在 button 之前闭合，button 内无 input）、
   复选框 onclick 显式 stopPropagation、批量函数体内无 go('p/...') / 无 /result/。
   行跳转只挂在 .rec-item 上。
③ 版本三处一致：index.html 的 ?v= 引用 ↔ geohazard-sw.js 的 ASSETS ↔ 既有工单测试中
   的**正向字面钉死**（本文件只读不钉版本号；bump 时无需改本文件，漏同步即失败）。
④ 契约字段两侧一致：xlsx MIME、`selected` 文件名标记、14 列（13 + 备注）、
   task_ids 逗号参数、400/404/503 错误码在后端实现 / 后端 e2e 测试 / 前端调用三侧
   逐字一致；并核对照片列「（未存照片）」降级文案三侧同名。
"""
from __future__ import annotations

import ast
import re
import warnings
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
FRONTEND_TESTS = ROOT / "12_tests" / "frontend"
BACKEND_ROUTES = ROOT / "13_backend" / "record_routes.py"
BACKEND_TEST = ROOT / "12_tests" / "e2e" / "test_records_export_xlsx_selected.py"

# 版本化资产引用（?v=N）；CACHE 名单独一种形态
_PIN_RE = re.compile(r"(?P<asset>[A-Za-z0-9_]+\.(?:js|css))\?v=(?P<ver>\d+)")
_CACHE_RE = re.compile(r"geohazard-v(?P<ver>\d+)")

# 钉死提取台账：同目录文件语法错误时跳过（只用于失败信息，不参与判定）
_SYNTAX_UNPARSED: list[str] = []


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """按函数头截取函数体（到首个『行首两空格 + }』为止）；找不到即断言失败。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


def _xlsx_selected_section(routes: str) -> str:
    """record_routes.py 的 xlsx「选择集导出」整段（常量 + 解析 + 照片链路 + 端点）。

    从「xlsx『按选择集导出』」分段标记起，到 Word（docx）分段标记止——契约涉及的
    XLSX_MAX_TASKS / XLSX_PHOTO_COLUMN / 400/404/503 全在此段内，避免误扫 docx 段。
    """
    start = routes.index("# ====== xlsx「按选择集导出」")
    end = routes.index("# ====== Word（docx）批量判读快报导出 ======")
    return routes[start:end]


# ====== ① 前端调用面：GET export.xlsx?task_ids= ======

def test_a1_frontend_calls_export_xlsx_with_task_ids_query():
    """v2_map.js 的 exportRecordsXlsx 必须：GET 到 /api/v2/projects/{pid}/records/
    export.xlsx?task_ids=<逗号拼接>、Bearer 鉴权、响应按 Blob 落盘；ids 来自勾选
    复选框的 data-task-id 字符串原值（不做类型转换/不做整数臆造）；
    v2_map.js 内不得再有 export-docx 调用残留。"""
    v2m = _read(STATIC / "v2_map.js")
    exp = _fn_body(v2m, "function exportRecordsXlsx(pid, ids, btn, msg) {")

    # 端点与同源基址（后端在 record_routes.py:66-68 以 /api/v2 前缀挂载）
    assert "var base = window.GEOHAZARD_API_BASE || '';" in exp, \
        "前端应以同一 base 拼接端点（同源部署；不得硬编码主机）"
    assert "fetch(base + '/api/v2/projects/' + pid + '/records/export.xlsx?' + q, {" in exp, \
        "应逐字调用 /api/v2/projects/{pid}/records/export.xlsx?<query>"
    assert "method: 'GET'" in exp, "选择集导出为 GET（后端 @router.get，record_routes.py:522）"
    assert "'Authorization': 'Bearer ' + (window.__ghzToken || '')" in exp, "必须带 Bearer 鉴权"

    # 查询串：只有 task_ids 一个键，值为逗号拼接
    assert "var q = 'task_ids=' + encodeURIComponent(ids.join(','));" in exp, \
        "查询串须逐字为 task_ids=<逗号拼接>（契约键名 task_ids，1~500 个文本主键）"
    assert exp.count("task_ids=") == 1, "导出查询只应有一个 task_ids 组装点（防夹带其它字段）"
    # 令牌只允许进 Authorization 头：查询串那一行不得出现 token
    q_line = next((ln for ln in exp.splitlines() if "var q = 'task_ids=" in ln), "")
    assert q_line, "应能找到查询串组装行"
    assert "token" not in q_line.lower(), f"查询串不得携带令牌：{q_line.strip()}"

    # 无 docx 调用残留（「导出所选」已切 xlsx；docx 端点后端保留但前端不再调用）
    assert "export-docx" not in v2m, "v2_map.js 不得残留 export-docx 调用"
    assert "exportRecordsDocx" not in v2m, "旧 docx 导出函数应已移除"
    assert "records_docx_" not in v2m, "旧 docx 文件名兜底应已移除"

    # ids 的构造：勾选 → data-task-id 字符串原值 → 去空；无 parseInt/Number 转换
    bulk = _fn_body(v2m, "function bindRecordBulkExport(pid) {")
    assert "Array.prototype.slice.call(list.querySelectorAll('.rec-ck'))" in bulk, \
        "勾选集合应取自列表内 .rec-ck（每条记录的复选框）"
    assert "var ids = cks.filter(function (c) { return c.checked; }).map(function (c) {" in bulk, \
        "只取 checked 的复选框"
    assert "return String(c.dataset.taskId || '');" in bulk, \
        "task_id 取 data-task-id 原值并转字符串（实库主键为 TEXT，见 auth_module.py:930）"
    assert "}).filter(function (v) { return v !== ''; });" in bulk, "空 task_id 不得进请求"
    assert "parseInt" not in bulk and "Number(" not in bulk, \
        "前端不得把 task_id 转数字（契约是文本主键）"
    assert "if (ids.length > 500) {" in bulk, "前端先拦 >500（与后端 XLSX_MAX_TASKS=500 同界）"
    assert "exportRecordsXlsx(pid, ids, btn, $('recExportMsg'));" in bulk, \
        "导出按钮必须把 ids 交给 exportRecordsXlsx"

    # 成功路径：按 blob 保存，文件名取 Content-Disposition（不解析工作簿内容）
    assert "res.headers.get('Content-Disposition')" in exp, \
        "文件名应取后端下发的 Content-Disposition"
    assert "return res.blob().then(function (blob) {" in exp, "响应按二进制 Blob 接收（xlsx）"
    assert "URL.createObjectURL(r.blob)" in exp, "Blob → 临时 URL 下载"


# ====== ② 勾选/全选/导出所选：控件在位且不触发行跳转 ======

def test_a2_bulk_select_controls_exist_and_selection_never_navigates():
    """记录列表三件套 id/类名在位；「勾选不触发行跳转」由结构（复选框与
    button.rec-item 并列）与事件（stopPropagation + 批量函数内无 go/结果路由）共同保证。"""
    v2m = _read(STATIC / "v2_map.js")
    draw = _fn_body(v2m, "function drawRecords(pid, ptid, data) {")

    # 标题行全选
    assert '<label class="rec-selall"><input type="checkbox" id="recSelAll"/>全选</label>' in draw, \
        "记录标题行应有 #recSelAll 全选（id 与类名 .rec-selall）"
    # 每条记录复选框（带 data-task-id，导出按此取值）
    assert 'class="rec-row" data-task-id=' in draw, "每条记录应有 .rec-row 行容器（带 data-task-id）"
    assert 'type="checkbox" class="rec-ck" data-task-id=' in draw, \
        "每条记录应有 .rec-ck 复选框并携带 data-task-id"
    assert '<label class="rec-row__ck">' in draw, "复选框命中区应有 .rec-row__ck 包裹（触控 40px）"
    # 底部导出所选按钮
    assert 'class="btn btn--soft rec-bulk__btn" id="recExport" disabled' in draw, \
        "应有 #recExport（类 .rec-bulk__btn），默认置灰"
    assert "导出所选(0)" in draw, "导出按钮初始文案应为「导出所选(0)」"
    assert "bindRecordBulkExport(pid);" in draw, "有记录时必须挂上批量选择逻辑（接线点）"

    # 结构不变量：复选框 label 在 button.rec-item 之前闭合；button 内不得嵌 input
    row_seg = draw[draw.index('<div class="rec-row"'):]
    assert row_seg.index('</label>') < row_seg.index('<button type="button" class="rec-item"'), \
        "复选框须与条目按钮并列（label 在 button 前闭合），不得复用 button 作外壳"
    btn_seg = draw[draw.index('<button type="button" class="rec-item"'):]
    btn_html = btn_seg[:btn_seg.index("</button>")]
    assert "rec-ck" not in btn_html, \
        "button.rec-item 内不得含复选框（非法嵌套；点击复选框才会冒泡到按钮触发行跳转）"

    # 事件不变量：复选框点击显式阻止冒泡；change 只做计数/样式同步
    bulk = _fn_body(v2m, "function bindRecordBulkExport(pid) {")
    assert "btn.onclick = function () {" in bulk, "#recExport 的点击处理必须在批量函数内绑定"
    assert "c.onclick = function (ev) { ev.stopPropagation(); };" in bulk, \
        "复选框点击应 stopPropagation（双保险，防样式改动后冒泡到条目按钮）"
    assert "c.onchange = sync;" in bulk, "勾选变化只触发 sync（计数/置灰/indeterminate）"
    assert "cks.forEach(function (c) { c.checked = on; });" in bulk, "全选应扇出到每个复选框"
    assert "selAll.indeterminate = on.length > 0 && on.length < cks.length;" in bulk, \
        "部分选中应显示 indeterminate"
    assert "btn.disabled = on.length === 0;" in bulk, "0 选中时导出按钮置灰"

    # 勾选/全选/导出链路不得出现行跳转（唯一跳转是成功导出后的文件下载）
    for name, body in (("bindRecordBulkExport", bulk), ("exportRecordsXlsx", _fn_body(
            v2m, "function exportRecordsXlsx(pid, ids, btn, msg) {"))):
        assert "go('p/" not in body, f"{name} 不得调用 go('p/...')（勾选/导出触发行跳转）"
        assert "/result/" not in body, f"{name} 不得引用结果页路由"

    # 行跳转只挂在 .rec-item（条目本体）上，且没有任何容器级点击代理
    assert "list.querySelectorAll('.rec-item').forEach(function (el) {" in draw, \
        "行跳转事件只应绑定到 .rec-item"
    assert "el.onclick = function () { go('p/' + pid + '/result/' + el.dataset.taskId); };" in draw, \
        "条目点击 → ⑥结果页（既有链路）"
    assert "list.onclick" not in v2m, "不得在列表容器上挂点击代理（会把复选框点击也带进跳转）"
    assert "$('recList').onclick" not in v2m, "#recList 不得有容器级 onclick"
    assert "querySelectorAll('.rec-row')" not in v2m, \
        "不得对行容器 .rec-row 绑定点击（行跳转只能由 button.rec-item 承担）"

    # 样式面（A 分支 styles.css:1245-1261 落位）
    css = _read(STATIC / "styles.css")
    for cls in (".rec-head{", ".rec-selall{", ".rec-row{", ".rec-row__ck{", ".rec-ck{",
                ".rec-bulk{", ".rec-bulk__btn{"):
        assert cls in css, f"styles.css 缺批量选择样式 {cls}"


# ====== ③ 版本三处一致：index / SW / 既有钉死测试 ======

def _asset_version(refs: set[str], asset: str) -> int:
    pat = re.compile(r"/" + re.escape(asset) + r"\?v=(\d+)$")
    found = {int(m.group(1)) for r in refs if (m := pat.search(r))}
    assert len(found) == 1, f"{asset} 版本引用应唯一，实际 {sorted(found)}"
    return found.pop()


def _collect_pins(text: str, out: dict[str, set[int]]) -> None:
    for m in _PIN_RE.finditer(text):
        out.setdefault(m.group("asset"), set()).add(int(m.group("ver")))
    for m in _CACHE_RE.finditer(text):
        out.setdefault("CACHE", set()).add(int(m.group("ver")))


def _pinned_versions(path: Path) -> dict[str, set[int]]:
    """AST 提取测试文件里的**正向**版本钉死（排除 docstring / not in 反向断言）。

    识别三种既有写法：
    - assert 'X?v=N' in html / sw（及 f-string 之外的同一常量）
    - for ref in ("X?v=N", ...): assert ref in html / sw
    - html.index('X?v=N'）（加载序/定位断言）

    语法错误不崩（同目录多工单共写的边界），按「无钉死」处理并计入台账。
    """
    src = path.read_text(encoding="utf-8", errors="replace")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        try:
            tree = ast.parse(src)
        except SyntaxError:
            _SYNTAX_UNPARSED.append(path.name)
            return {}
    out: dict[str, set[int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            for cmp in (n for n in ast.walk(node.test) if isinstance(n, ast.Compare)):
                if any(isinstance(op, (ast.NotIn, ast.NotEq)) for op in cmp.ops):
                    continue
                if (any(isinstance(op, ast.In) for op in cmp.ops)
                        and isinstance(cmp.left, ast.Constant)
                        and isinstance(cmp.left.value, str)):
                    _collect_pins(cmp.left.value, out)
        elif isinstance(node, ast.For) and isinstance(node.iter, (ast.Tuple, ast.List)):
            seg = ast.get_source_segment(src, node) or ""
            positive = [ln for ln in seg.splitlines()
                        if re.search(r"\bassert\b.*\bin\s+(?:html|sw)\b", ln)
                        and "not in" not in ln]
            if positive:
                for elt in node.iter.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        _collect_pins(elt.value, out)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr == "index" and len(node.args) == 1
              and isinstance(node.args[0], ast.Constant)
              and isinstance(node.args[0].value, str)):
            _collect_pins(node.args[0].value, out)
    return out


def test_a3_versions_tri_way_index_sw_and_pinned_tests_agree():
    """index.html 的版本化引用 ↔ SW ASSETS 逐字相等 ↔ 既有测试的正向钉死一致。

    三处任一处漏 bump 都会在这里失败：SW 预缓存条目命中不了 index 的版本化请求
    （cache-first 下等于旧资源常驻），或钉死测试把旧版本写死。本文件不锁数字。
    """
    html = _read(STATIC / "index.html")
    sw = _read(STATIC / "geohazard-sw.js")

    index_list = re.findall(r'(?:src|href)="(/static/[^"]+\?v=\d+)"', html)
    sw_list = re.findall(r"'(/static/[^']+\?v=\d+)'", sw)
    assert index_list, "index.html 应存在版本化静态引用"
    assert sw_list, "SW ASSETS 应存在带 ?v= 的预缓存条目"
    # 以**多重集**对账（不是 set）：重复挂载同一脚本/同一 ASSETS 条目也须两侧相等
    assert Counter(index_list) == Counter(sw_list), (
        "index 与 SW ASSETS 版本引用多重集不一致："
        f"index 独有 {sorted((Counter(index_list) - Counter(sw_list)).elements())}；"
        f"sw 独有 {sorted((Counter(sw_list) - Counter(index_list)).elements())}")
    index_refs = set(index_list)

    auth = {asset: _asset_version(index_refs, asset)
            for asset in ("v2_map.js", "styles.css", "v2_export.js")}
    m = re.search(r"const CACHE = 'geohazard-v(\d+)'", sw)
    assert m, "SW 应有 geohazard-vN 形态的 CACHE 名"
    cache = int(m.group(1))

    for label, asset in (("v2_map v", "v2_map.js"), ("v2_export v", "v2_export.js"),
                         ("styles v", "styles.css")):
        assert f"{label}{auth[asset]}" in sw, \
            f"SW CACHE 注释链未登记当前 {asset} 版本 v{auth[asset]}（bump 须同步说明）"

    # 第三处：既有工单测试对版本面的覆盖
    # 20261209 Stage 6 收口：不再要求业务测试「钉死具体数字」。业务测试现改为
    # 「读 index/SW 实际值并断言两处一致」（见 _asset_sync.assert_registered_both），
    # 版本号数字的唯一真源是 test_sw_asset_sync.py。因此这里只校验：
    #   ① 存在可解析的钉死断言（历史工单仍有字面量），或
    #   ② 存在版本一致性辅助函数的调用（新口径）。
    # 任一形式都构成「第三处」覆盖，避免为 bump 版本而连带改一堆无关测试。
    pinned: dict[str, set[int]] = {}
    owners: dict[str, dict[int, set[str]]] = {}
    _SYNTAX_UNPARSED.clear()
    helper_users: set[str] = set()
    for p in sorted(FRONTEND_TESTS.glob("test_*.py")):
        if p.name == Path(__file__).name:
            continue
        for asset, vers in _pinned_versions(p).items():
            for v in vers:
                pinned.setdefault(asset, set()).add(v)
                owners.setdefault(asset, {}).setdefault(v, set()).add(p.name)
        _src = p.read_text(encoding="utf-8", errors="replace")
        if "assert_registered_both" in _src or "cache_version(" in _src:
            helper_users.add(p.name)
    skipped = f"（因语法错误跳过的同目录文件：{sorted(_SYNTAX_UNPARSED)}）" \
        if _SYNTAX_UNPARSED else ""

    # 新口径：一致性辅助函数已覆盖足够多的业务测试文件
    assert len(helper_users) >= 3, (
        "应有多处测试通过 _asset_sync 校验 index/SW 版本一致性，"
        f"实测仅 {sorted(helper_users)}" + skipped)

    # 若仍有字面量钉死（历史工单），必须与当前版本一致；没有则不追究
    current: dict[str, int] = {}
    for ref in index_refs:
        mm = re.search(r"/([A-Za-z0-9_]+\.(?:js|css))\?v=(\d+)$", ref)
        assert mm, f"index 版本化引用形态异常：{ref}"
        current[mm.group(1)] = int(mm.group(2))
    current["CACHE"] = cache
    assert current["v2_map.js"] == auth["v2_map.js"], "v2_map 版本提取口径应一致"
    bad = {a: sorted(v) for a, v in pinned.items() if v != {current.get(a)}}
    assert not bad, (f"版本钉死测试与 index/SW 当前版本不一致：{bad}；"
                     f"当前 index/SW={ {a: current[a] for a in bad} }")


# ====== ④ 契约字段：xlsx 选择集三侧一致 ======

def test_a4_xlsx_selected_contract_parity_across_branches():
    """端点、task_ids 查询串、xlsx MIME、`selected` 文件名标记、14 列（13 + 现场
    照片）、无照片降级文案、错误码集合，在后端实现 / 后端 e2e 测试 / 前端调用三侧
    逐字一致；前端错误码覆盖后端显式抛出的全部状态码。"""
    routes = _read(BACKEND_ROUTES)
    e2e = _read(BACKEND_TEST)
    v2m = _read(STATIC / "v2_map.js")
    section = _xlsx_selected_section(routes)
    exp = _fn_body(v2m, "function exportRecordsXlsx(pid, ids, btn, msg) {")
    bulk = _fn_body(v2m, "function bindRecordBulkExport(pid) {")

    # 1) 端点：后端挂载前缀 + 路由装饰器 + 前端 URL + e2e URL
    assert 'prefix="/api/v2"' in routes, "record_routes 路由前缀应为 /api/v2"
    assert '@router.get("/projects/{pid}/records/export.xlsx")' in section, \
        "后端应以 GET 提供 /projects/{pid}/records/export.xlsx（选择集走同一端点）"
    assert "task_ids: Optional[str] = None" in section, "端点应接收 task_ids 查询参数"
    assert "/api/v2/projects/' + pid + '/records/export.xlsx?\" + q" in v2m \
        or "'/records/export.xlsx?' + q" in v2m, "前端 URL 逐字同路径"
    assert 'f"/api/v2/projects/{pid}/records/export.xlsx"' in e2e, "e2e 测试逐字同路径"

    # 2) 参数与上限：三侧同名词 + 同界 500
    assert "XLSX_MAX_TASKS = 500" in section, "后端条数上限常量"
    assert "ids.length > 500" in bulk, "前端先拦 >500"
    assert "too many task_ids" in section, "后端超限 400 文案"
    assert 'params={"task_ids": ",".join(ids)}' in e2e, "e2e 以逗号拼接的 task_ids 发请求"

    # 3) xlsx 媒体类型：后端常量 → 响应 → e2e 断言
    assert "XLSX_MEDIA_TYPE" in routes and \
        'media_type=XLSX_MEDIA_TYPE' in section, "端点响应须用 xlsx MIME 常量"
    assert "application/vnd.openxmlformats-officedocument" in e2e, \
        "e2e 应断言 xlsx MIME"

    # 4) 文件名：选择集模式带 selected 标记（ASCII 回退名与 filename* 两处）
    assert 'tag = "_selected" if selected else ""' in section, "后端 selected 标记模板"
    assert 'records{tag}_p{pid}_{stamp}.xlsx' in section, "ASCII 回退名带 selected"
    assert 'fname = f"{project_name or \'project\'}{tag}_{stamp}.xlsx"' in section, \
        "filename* 名带 selected"
    assert "_selected_" in e2e, "e2e 以 selected 标记锁定文件名"
    fmt = re.search(r'time\.strftime\("(%Y%m%d%H%M)"\)', section)
    assert fmt, "后端 stamp 应取 %Y%m%d%H%M"
    sample = datetime(2026, 11, 11, 10, 20).strftime(fmt.group(1))
    assert sample == "202611111020", f"stamp 形态应为 YYYYMMDDHHmm，实际 {sample!r}"
    assert re.fullmatch(r"records_selected_p\d+_\d{12}\.xlsx",
                        f"records_selected_p7_{sample}.xlsx"), "实际拼名应命中 e2e 正则"

    fb = _fn_body(v2m, "function xlsxFallbackName() {")
    expr = re.search(r"\n    return (.+?);\n  \}", fb, re.S)
    assert expr, "xlsxFallbackName 应有函数级 return 文件名表达式"
    flat = re.sub(r"\s+", "", expr.group(1))
    assert flat == ("'records_selected_'+d.getFullYear()+p(d.getMonth()+1)+p(d.getDate())"
                    "+'_'+p(d.getHours())+p(d.getMinutes())+p(d.getSeconds())+'.xlsx'"), \
        f"前端兜底名应为 4+2+2 位日期 _ 2+2+2 位时间（与后端 12 位同形），实际 {flat}"
    assert "var p = function (n) { return (n < 10 ? '0' : '') + n; };" in fb, \
        "前端兜底名须两位补零（否则长度不稳定）"
    assert "if (!name) name = xlsxFallbackName();" in exp, \
        "仅在响应头缺文件名时用兜底名（优先采用后端下发的名字）"

    # 5) 列契约：13 列不变，照片列追加在最后且表头三侧同名
    assert "XLSX_PHOTO_COLUMN = \"备注\"" in section, "后端备注列（上传图片）表头常量"
    assert "XLSX_PHOTO_NONE_TEXT = \"（未存照片）\"" in section, "后端无照片降级文案"
    assert '"备注"' in e2e and '"（未存照片）"' in e2e, "e2e 逐字断言列名与降级文案"
    assert "_EXPORT_COLUMNS + [_PHOTO_COLUMN]" in e2e, "e2e 断言 14 列 = 13 + 备注"
    # 照片只由后端装配：前端不得自行拼 /uploads 或 image_refs（否则要复刻鉴权口径）
    for banned in ("/uploads/", "image-refs", "image_hash"):
        assert banned not in v2m, f"前端不得自行取图（{banned}）——照片列由后端装配"

    # 6) 错误码：后端本段显式抛出的状态码必须被前端逐码映射（不裸奔英文 detail）
    raised = {int(x) for x in re.findall(r"status_code=(\d{3})", section)}
    assert raised == {400, 404, 503}, f"xlsx 选择集段应显式抛 400/404/503，实际 {sorted(raised)}"
    handled = {int(x) for x in re.findall(r"st === (\d{3})", exp)}
    assert raised <= handled, f"前端未覆盖后端错误码：{sorted(raised - handled)}"
    assert {400, 403, 404, 503, 401} <= handled, \
        f"前端错误映射应含 400/403/404/503/401，实际 {sorted(handled)}"
    assert "openpyxl" in exp, "503 文案应指向 openpyxl（xlsx 依赖）"
