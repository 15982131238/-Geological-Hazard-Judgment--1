# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_batch_wiring_xlsx_invite_photos.py - 三分支跨支接线收口（零浏览器、零出网）

A/B/C 三支各自交付后的 **接线面** 汇总验证：读实际文件即判定，不开浏览器、不发请求。
四个面全部是「跨文件/跨支」的一致性核对，单支各自的结构测试（test_map_locate_toggle /
test_w5_members_invite_static_structure / test_g3_result_photos_static 等）收不住的：

① A 支 G1「导出所选」：v2_map.js 底部按钮 → exportRecordsXlsx →
   GET /api/v2/projects/{pid}/records/export.xlsx?task_ids=ts_a,ts_b（文本主键，
   v2_map.js:1052-1054 原样发送 c.dataset.taskId 不做类型转换）；前端 500 条上限与
   后端 XLSX_MAX_TASKS=500（record_routes.py:111）同界；**全 static 目录无
   export-docx 调用残留**（既有 docx 端点 record_routes.py:1398 零改动、前端不调）。
② B 支 G2 ⑩邀请页：v2_invite.js invDept onchange 联动（走统一防抖入口
   scheduleSearch，v2_invite.js:141-155）+ 进屏默认列表 = 引导态（GUIDE_TXT 占位、
   不默认列全员）+ 进屏取部门下拉（v2_invite.js:116）；与后端「q 空 + department
   非空 → 200」新契约（invite_routes.py:140，test_g2_dept_linked_search.py 已覆盖
   后端面）在查询串口径上对齐（恒带 q 可为空 + 有部门才带 department）。
③ C 支 G3 ⑥现场照片：v2_result.js 照片区块（res-photos 卡 + resPhotosBody 容器，
   v2_result.js:104-105）id/类名与降级文案在位（未存照片/区块失败可重试/单图失败
   占位）；读取走既有鉴权口径——原生 fetch + Bearer 头 + blob（v2_result.js:228-244），
   严禁 <img src> 直连 /api/v2/uploads（_auth_v2 strict 无头 401）。
④ 版本三处一致：index.html ?v= 引用 ↔ geohazard-sw.js ASSETS ↔ **版本钉死测试**
   （A/C 两支交付的 9 个断言文件里钉死的字面量）三方逐字对账 + CACHE 名三处一致；
   SW CACHE 注释链登记的三支改动行与实际版本号互证。

钉死字面量只从 **代码行** 抽取（剔除三引号块与整行注释）：docstring/注释中的
历史版本号仅作文档记录，不参与钉死对账——剔除后与
test_w6_version_closure.py「不锁字面值、逐字一致是收口不变量」口径衔接。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
BACKEND = ROOT / "13_backend"
TESTS = ROOT / "12_tests" / "frontend"

# ④ 参与版本钉死的交付测试文件（A 支 + C 支 frontend 清单中有 ?v=/CACHE 字面量的全部文件）
_PIN_FILES = (
    # A 支
    "test_map_locate_toggle.py",
    "test_map_amap_fallback.py",
    "test_w1_locate_diag_manual_coord.py",
    "test_w1_shell_structure.py",
    "test_w2_del_query_center.py",
    "test_w3_capture_structure.py",
    "test_w3_capture_result_edit_structure.py",
    "test_w5_members_invite_static_structure.py",
    # C 支
    "test_g3_result_photos_static.py",
)


def _read_static(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _read_backend(name: str) -> str:
    return (BACKEND / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """顶层函数体：函数头到首个『行首两空格 + }』（v2_map/v2_invite/v2_result 同款
    缩进口径，与既有 _fn_body 一致）。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


def _code_lines(fname: str) -> str:
    """剔除三引号块（docstring/内嵌快照）与整行注释后的代码文本——版本字面量
    只从代码行抽取（见模块 docstring：docstring 残留旧值不参与对账）。"""
    src = (TESTS / fname).read_text(encoding="utf-8")
    src = re.sub(r'"""[\s\S]*?"""', "", src)
    src = re.sub(r"'''[\s\S]*?'''", "", src)
    return "\n".join(l for l in src.splitlines()
                     if l.strip() and not l.strip().startswith("#"))


# ====== ① A 支 G1：「导出所选」→ export.xlsx?task_ids=（文本主键） ======

def test_g1_export_selected_calls_xlsx_with_text_task_ids():
    v2map = _read_static("v2_map.js")
    bind = _fn_body(v2map, "function bindRecordBulkExport(pid) {")
    # ④屏按钮在位：底部「导出所选(0)」初始置灰 + 全选复选框
    assert 'id="recExport" disabled>导出所选(0)' in v2map, \
        "④屏应有底部导出所选按钮（初始 0 选中置灰）"
    assert 'id="recSelAll"' in v2map, "④屏应有全选复选框"
    assert "var btn = $('recExport');" in bind and "var selAll = $('recSelAll');" in bind
    # 选中计数同步进按钮文案（勾选即见「导出所选(N)」）
    assert "btn.textContent = '导出所选(' + on.length + ')';" in bind
    # 记录主键是文本 task_id（ts_ 前缀）：原样发送 dataset.taskId，绝不转整数
    assert "String(c.dataset.taskId || '');" in bind, \
        "task_id 必须按文本原样发送（auth_module.py task_id TEXT PRIMARY KEY）"
    assert "绝不臆造整数 id" in bind, "文本主键口径注释应在位（防回归成数字 id）"
    # 前端先拦上限 500（与后端 XLSX_MAX_TASKS=500 同界）
    assert "if (ids.length > 500) {" in bind
    # 接线：按钮 onclick → exportRecordsXlsx
    assert "exportRecordsXlsx(pid, ids, btn, $('recExportMsg'));" in bind

    xfn = _fn_body(v2map, "function exportRecordsXlsx(pid, ids, btn, msg) {")
    # 选择集参数：task_ids= 逗号分隔文本主键（encodeURIComponent）
    assert "var q = 'task_ids=' + encodeURIComponent(ids.join(','));" in xfn, \
        "「导出所选」必须以 task_ids= 选择集参数调用（B 支后端按其优先于筛选）"
    assert "fetch(base + '/api/v2/projects/' + pid + '/records/export.xlsx?' + q, {" in xfn, \
        "应 GET /records/export.xlsx?task_ids=…（后端 record_routes.py:539）"
    assert "method: 'GET'," in xfn
    # 既有鉴权口径：令牌只进 Authorization 头（绝不进查询串/历史/代理日志）
    assert "'Authorization': 'Bearer ' + (window.__ghzToken || '')" in xfn

    # 后端锚点（跨支接线）：xlsx 选择集端点 + 500 上限 + 「现场照片」末列在位
    rr = _read_backend("record_routes.py")
    assert '@router.get("/projects/{pid}/records/export.xlsx")' in rr
    assert "def _parse_task_ids_param(" in rr, "后端应有 task_ids 查询参数解析（选择集模式）"
    assert "XLSX_MAX_TASKS = 500" in rr, "后端选择集上限 500（与前端先拦同界）"
    assert 'XLSX_PHOTO_COLUMN = "备注"' in rr, "两种导出模式末列「备注」"
    # 既有 docx 端点零改动：路由仍在（前端不再调用它，后端不动它）
    assert '@router.post("/projects/{pid}/records/export-docx")' in rr, \
        "既有 docx 快报端点必须原样保留"


def test_no_export_docx_call_residue_in_static():
    """「导出所选」改 xlsx 后，static 目录不得残留 export-docx 调用（v2_map.js
    全文件连 docx 字样都不允许——SW 注释链的历史记载「docx zip」属文档不在本断言面）。"""
    for f in sorted(STATIC.glob("*.js")) + [STATIC / "index.html"]:
        text = f.read_text(encoding="utf-8", errors="ignore")
        assert "export-docx" not in text, f"{f.name} 残留 export-docx 调用"
        assert not re.search(r"export\.docx", text), f"{f.name} 残留 export.docx 调用"
        assert '"/records/export-docx' not in text and "'/records/export-docx" not in text, \
            f"{f.name} 残留 /records/export-docx 请求 URL"
    # v2_map.js 最强口径：整文件无 docx 字样（历史注释也不留，防误读为仍在用 docx）
    v2map = _read_static("v2_map.js")
    assert "docx" not in v2map.lower(), "v2_map.js 应无任何 docx 残留（导出所选已全面改 xlsx）"


# ====== ② B 支 G2：⑩邀请页 invDept onchange 联动 + 进屏默认列表 ======

def test_g2_invite_dept_onchange_wiring_and_entry_default_list():
    inv = _read_static("v2_invite.js")
    render = _fn_body(inv, "function renderInvite(main, pid) {")
    # 部门下拉在位：「全部部门（需输入关键词）」+「全部成员（清除筛选）」哨兵项
    assert '<select id="invDept" class="proj-input" style="flex:1">' in render
    assert '<option value="">全部部门（需输入关键词）</option>' in render
    assert 'var INV_ALL = \'__all_members__\';' in inv, "「全部成员」哨兵值定义在位"
    assert '<option value="' + "' + INV_ALL + '" + '">全部成员（清除筛选）</option>' in render
    # 进屏默认列表：invResults 初始 = GUIDE_TXT 引导卡（不默认列全员——零条件
    # 全目录枚举不存在，与 owner 裁决一致）
    assert 'var GUIDE_TXT' in inv
    assert "请选择具体部门，或输入姓名/账号关键词搜索" in inv
    # （注意字面量含 JS 引号：'<div…>' + GUIDE_TXT + '</div…>' 逐字比对）
    assert ('<div id="invResults"><div class="card"><div class="muted-note">\''
            " + GUIDE_TXT + "
            "'</div></div></div>'") in render, "进屏默认列表应为引导态占位"
    # 进屏取一次部门下拉（G2「选部门即见人」的入口）+ 失败明示不静默
    assert "'/api/v2/users/departments?project_id=' + pid" in render
    assert "部门加载失败" in render and "invDeptMsg" in render

    # onchange 联动：切部门即触发候选查询，且走统一防抖入口（不得直调 doSearch）
    dep = _fn_body(inv, "$('invDept').onchange = function () {")
    assert "SRCH.dept = v;" in dep and "scheduleSearch();" in dep, \
        "invDept onchange 应更新 SRCH.dept 并走统一防抖入口 scheduleSearch"
    assert "doSearch();" not in dep, "部门切换不得绕开防抖直发请求"
    assert "v === INV_ALL" in dep, "应有「全部成员」快捷复位分支"
    assert "SRCH.dept = ''; SRCH.q = '';" in dep, "「全部成员」=清空部门+清空搜索词"
    assert "renderGuide();" in dep, "复位后回落进屏默认引导态"
    # 查询串口径与 B 支后端新契约对齐：恒带 q（可为空）+ 有部门才带 department
    do = _fn_body(inv, "function doSearch() {")
    assert "q.set('q', SRCH.q);" in do, "查询串恒带 q（可为空——后端已放行 q 空+部门非空）"
    assert "if (SRCH.dept) q.set('department', SRCH.dept);" in do
    assert "q.set('project_id', SRCH.pid);" in do, "必须带 project_id（member_status 三态）"

    # 后端锚点（B 支交付面）：search/departments 路由 + 「q 空 + department 非空 → 200」契约
    ir = _read_backend("invite_routes.py")
    assert '@router.get("/users/search")' in ir
    assert '@router.get("/users/departments")' in ir
    assert "q 为空但 department 非空 → 200" in ir, \
        "后端 G2 新契约在位（12_tests/e2e/test_g2_dept_linked_search.py 已测后端面）"


# ====== ③ C 支 G3：⑥现场照片区块 id/类名 + 降级文案 + 既有鉴权口径 ======

def test_g3_photo_section_ids_classes_and_fallback_texts():
    res = _read_static("v2_result.js")
    box = _fn_body(res, "function box_render(pid, taskId, task, h, mine, abandoned) {")
    # 区块本体：现场照片卡 + 异步回填容器 id + 占位文案
    assert '<div class="card res-photos"><div class="card__label">现场照片</div>' in box
    assert '<div id="resPhotosBody"><div class="muted-note">照片加载中…</div></div></div>' in box
    # 位置：判别人/标签卡（res-meta）上方
    assert box.index("res-photos") < box.index("res-meta"), "照片区块应在判别人/标签卡上方"
    assert "loadPhotos(taskId);" in box, "box_render 内应接线 loadPhotos"
    # id/类名族在位（缩略图网格沿用既有 .thumbs/.thumb 族 + 放大层 id）
    for token in ("resPhotosBody", "resPhotosRetry", "res-photos", "resPhotoViewer",
                  "thumbs", "thumb__idx", "thumb__ph"):
        assert token in res, f"v2_result.js 缺照片区块 id/类名 {token}"
    # 降级文案（如实不伪装）：空 → 未存照片；区块失败 → 中文 + 重试；单图失败 → 该格占位
    assert "（本记录未存照片）" in res, "refs 空应如实显示无照片"
    assert "照片加载失败：" in res, "refs 失败应区块级明示"
    assert "照片加载中…" in res, "加载中占位文案在位"
    assert "图' + n + ' 加载失败" in res, "单图失败应有「图N 加载失败」格内占位（不清空整卡）"


def test_g3_photo_reads_via_existing_auth_bearer_not_direct_img():
    """红线复述：照片读取走既有鉴权口径——/api/v2/uploads 带 Bearer 原生 fetch +
    blob，严禁 <img src> 直连（_auth_v2 strict 只认 Authorization 头，无头 401）。"""
    res = _read_static("v2_result.js")
    lp = _fn_body(res, "function loadPhotos(taskId) {")
    # 第 1 步：GET image-refs（refs 独立请求独立 catch，404 不吞整个⑥）
    assert "callApi('/api/v2/analysis-tasks/' + taskId + '/image-refs'" in lp
    assert ".catch(function (e) {" in lp
    cell = _fn_body(res, "function loadPhotoCell(cell, ref, n) {")
    # 第 2 步：GET /api/v2/uploads/{upload_dir}/{stored_as}（不拼内容哈希文件名）
    assert "'/api/v2/uploads/' + ref.upload_dir + '/' + ref.stored_as" in cell
    fp = _fn_body(res, "function fetchPhoto(path, timeoutMs) {")
    assert "fetch(base + path," in fp
    assert "'Authorization': 'Bearer ' + (window.__ghzToken || '')" in fp, \
        "照片读取必须带 Bearer（既有 _auth_v2 口径）"
    assert "return res.blob();" in fp, "二进制走 blob（app.js api() 强制 r.json() 对 image/* 必抛）"
    assert "callApi" not in fp and "__ghz.api" not in fp
    # 严禁 <img src> 直连受鉴权端点；不从内容哈希拼文件名（ext 不可推得）
    assert 'src="/api/v2' not in res
    assert "image_hashes" not in res
    # 后端锚点（C 支对接面）：uploads 文件 + image-refs 两条路由在位
    av2 = _read_backend("app_v2.py")
    assert '@router.get("/uploads/{upload_id}/{file}")' in av2
    assert '@router.get("/analysis-tasks/{task_id}/image-refs")' in av2


# ====== ④ 版本三处一致：index.html ↔ SW ASSETS ↔ 版本钉死测试 ======

def test_versions_consistent_across_html_sw_and_pin_tests():
    html = _read_static("index.html")
    sw = _read_static("geohazard-sw.js")
    # 实际版本面（读文件抽取，不抄记忆）
    index_refs = dict(re.findall(r'(?:src|href)="(/static/[^"]+\?v=(\d+))"', html))
    sw_refs = dict(re.findall(r"'(/static/[^']+\?v=(\d+))'", sw))
    assert index_refs and sw_refs, "index/SW 应存在版本化静态引用"
    # index ↔ SW 双向逐字闭环（沿用 test_w6_version_closure 口径）
    assert set(index_refs) == set(sw_refs), \
        f"index 与 SW 版本化引用集合不一致：仅 index 有 {sorted(set(index_refs) - set(sw_refs))}，" \
        f"仅 SW 有 {sorted(set(sw_refs) - set(index_refs))}"

    # 版本钉死测试抽取：9 个交付断言文件代码行里所有 .js/.css?v=N 字面量均为正向钉死
    pins: dict[str, set] = {}
    for fname in _PIN_FILES:
        code = _code_lines(fname)
        for lit in re.findall(r"['\"]([^'\"]+\.(?:js|css)\?v=\d+)['\"]", code):
            m = re.match(r"^(?:/static/)?([\w./-]+\.(?:js|css))\?v=(\d+)$", lit)
            assert m, f"{fname} 钉死字面量形态异常：{lit}"
            pins.setdefault(m.group(1), set()).add((m.group(2), fname))
    assert {"v2_map.js", "v2_result.js", "v2_invite.js"} <= set(pins), \
        f"三个接线目标应被钉死测试覆盖，实际钉了 {sorted(pins)}"
    # 三方逐字一致：每个钉死字面量 = index.html 实际版本 = SW ASSETS 实际版本
    # （按文件名归并：index_refs/sw_refs 的键是带 ?v= 的完整路径；子目录资产——
    # leaflet.js?v=1 实际是 /static/assets/leaflet/leaflet.js?v=1——按路径后缀唯一匹配）
    index_by_name = {p[len("/static/"):].split("?v=")[0]: v for p, v in index_refs.items()}
    sw_by_name = {p[len("/static/"):].split("?v=")[0]: v for p, v in sw_refs.items()}

    def _resolve(by_name: dict, name: str, where: str, pinners: set) -> str:
        hits = [k for k in by_name if k == name or k.endswith("/" + name)]
        assert len(hits) == 1, \
            f"钉死资产 {name} 在 {where} 中的匹配数应为 1，实际 {hits}（钉死文件：{sorted(pinners)}）"
        return hits[0]

    for name, occ in sorted(pins.items()):
        ik = _resolve(index_by_name, name, "index.html", {o[1] for o in occ})
        sk = _resolve(sw_by_name, name, "SW ASSETS", {o[1] for o in occ})
        for ver, fname in occ:
            assert index_by_name[ik] == ver, \
                f"版本三方不一致：{fname} 钉死 {name}?v={ver}，index.html 实际 v{index_by_name[ik]}"
            assert sw_by_name[sk] == ver, \
                f"版本三方不一致：{fname} 钉死 {name}?v={ver}，SW ASSETS 实际 v{sw_by_name[sk]}"

    # CACHE 名三处一致：钉死测试之间无分叉 + 与 SW 实际 CACHE 相等
    cache_pins: set = set()
    for fname in _PIN_FILES:
        cache_pins |= {int(x) for x in re.findall(r"geohazard-v(\d+)", _code_lines(fname))}
    assert cache_pins, "版本钉死测试应钉死 CACHE 名"
    cm = re.search(r"const CACHE = 'geohazard-v(\d+)'", sw)
    assert cm, "SW 应有 const CACHE = 'geohazard-vN'"
    assert cache_pins == {int(cm.group(1))}, \
        f"CACHE 三处不一致：钉死测试钉 {sorted(cache_pins)}，SW 实际 v{cm.group(1)}"

    # SW 注释链登记的三支改动行与实际版本互证（A：v39 xlsx / B：v40 部门联动 /
    # C：v41 照片区块；注释链只前进不删旧）
    assert "v41：G3 ⑥现场照片区块" in sw and "v2_result v5" in sw
    assert "v40：G2 ⑩邀请页部门联动" in sw and "v2_invite v5" in sw
    assert "v39：G1「导出所选」" in sw and "export.xlsx?task_ids" in sw and "v2_map v25" in sw
    assert "v40：" in sw, "注释链保留 v40 记录（不删旧）"
