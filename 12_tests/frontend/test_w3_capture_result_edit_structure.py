# -*- coding: utf-8 -*-
r"""
12_tests/frontend/test_w3_capture_result_edit_structure.py - W3 ⑤⑥⑦ 静态结构补充断言

与 test_web_capture_result_edit.py（Playwright 三屏渲染）和 12_tests/e2e/test_web_run_task.py
（打桩全链）互补：本文件零浏览器、零出网，读静态文件+Node 直跑即判定，补足四个面：
- index.html/SW 接线闭环：W3 全部版本 bump、五屏脚本加载序、SW ASSETS 与 index 版本化
  引用**逐字**（含 ?v=）同步——geohazard-sw.js 头注释的维护口径（index bump ?v=N 必须
  同步 ASSETS 条目并 bump CACHE，否则预缓存条目命中不了版本化请求）
- v2_ui.js V2_RE 扩展的行为级验证（Node exec）：capture(?:\/(\\d+))? 放最后分支、
  既有组号不变（records→m[3]/result→m[4]/edit→m[5]、capture ptid→m[6]）+ 三新屏
  委托行与出口侧 destroyMap
- ⑤提交链结构：进屏清空共享 state.images、multipart Blob 上传（filename 后缀 .jpg
  对 app_v2 后缀校验）、建任务五键、run→轮询 3s×60 超时重试、阶段映射、FAILED 自动
  重试一次、跨路由恢复、无 ptid 选点（过滤废弃点）、标签建议 /records/options、
  失败不伪造结果
- ⑥折叠边界（工单 spec）：foldDetail 只折叠详情卡（.card:not(.res-first)），关键依据
  （地质条件/成因分析/现场观察）与完整报告（治理方案）入 details 默认收起，造价卡/
  规范来源留 rest 常显——既有造价可见性测试的硬约束；判别人/标签条、owner_uid 门控
  （仅 mine 门控，废弃点放开）、悬挂回调守卫
- app.js 导出面纯增量（8 个导出在位）+ auth_ui __ghzCurrentUser；全部前端文件
  （含 app.js/auth_ui.js——实现方与并行 W2 文件均未覆盖的补口）零修改痕迹字样
"""
from __future__ import annotations

import re
import shutil
import subprocess
import os
import json
from pathlib import Path

from _asset_sync import assert_load_order, assert_registered_both

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== index.html 接线与 SW 预缓存逐字同步 ======

def test_index_wiring_load_order_and_sw_sync():
    html = _read("index.html")
    # W3 版本 bump 全集（20261009 bump：app v31 L0缺费明示 / v2_result v4 再次识别；G3 bump：v2_result v5 现场照片区块；G3 收口：v6 删冗余返回按钮）
    # 20261118 分支C·断言翻转登记：styles v41→42 / CACHE v48→v49 为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    # 20261210 结构化重构：挂载与加载序均按意图断言，不锁版本号字面量。
    sw = _read("geohazard-sw.js")
    for asset in ("styles.css", "app.js", "v2_map.js", "v2_capture.js",
                  "v2_result.js", "v2_edit.js", "v2_ui.js", "auth_ui.js"):
        assert_registered_both(asset, html, sw)
    # 加载序：⑤⑥⑦三新屏依赖 app.js 导出（addImages/buildResultHtml/STAGES…）与
    # v2_ui 的路由分发（运行期解引用 __ghzV2Capture 等，先加载不报错）
    assert_load_order(html, ["app.js", "v2_map.js", "v2_capture.js", "v2_result.js",
                             "v2_edit.js", "v2_ui.js", "auth_ui.js"])
    # SW：CACHE v8 + ASSETS 与 index 版本化引用逐字同步（W3 维护口径：条目带 ?v=）
    sw = _read("geohazard-sw.js")
    assert re.search(r"const CACHE = 'geohazard-v\d+'", sw), "W3 全面 bump 须升 CACHE 触发重缓存"
    refs = re.findall(r'(?:src|href)="(/static/[^"]+\?v=\d+)"', html)
    assert refs, "index.html 应存在版本化静态引用"
    for ref in refs:
        assert f"'{ref}'" in sw, f"SW ASSETS 与 index 引用不同步：{ref}"


# ====== v2_ui V2_RE 扩展：行为级验证（Node）======

def test_v2_re_capture_extension_group_numbers_stable():
    """capture(?:\\/\\d+)? 追加在最后分支：既有组号不变（records m3/result m4/edit m5）、
    capture 带点位落 m6——委托行按此取组，组号漂移=⑤拿错点位/任务 id。"""
    v2 = _read("v2_ui.js")
    m = re.search(r"var V2_RE = /(.*)/;", v2, re.S)
    assert m, "V2_RE 应存在"
    pattern = m.group(1)
    assert "capture(?:\\/(\\d+))?" in pattern, "capture 应扩展可选 ptid 组"
    # capture 分支在最后（既有组号不变的实现手段）
    assert pattern.index("capture") > pattern.index("edit\\/"), "capture 分支应放最后"

    if shutil.which("node") is None:
        pytest.skip("node 不可用：组号行为仅静态断言")
    js = (
        "var V2_RE = /" + pattern + "/;\n"
        "function g(r){var x=V2_RE.exec(r);return x?[x[1],x[2].split('/')[0],x[3],x[4],x[5],x[6]]:null;}\n"
        "var out={};\n"
        "out.capBare=g('p/1/capture');\n"
        "out.capPt=g('p/1/capture/7');\n"
        "out.res=g('p/1/result/T1_x-2');\n"
        "out.edit=g('p/1/edit/T2_y-3');\n"
        "out.rec=g('p/1/records/9');\n"
        "out.capSlash=g('p/1/capture/');\n"
        "out.capPlural=g('p/1/captures');\n"
        "console.log(JSON.stringify(out));"
    )
    env = dict(os.environ, GHZ_STATIC=str(STATIC))
    r = subprocess.run(["node", "-e", js], env=env, capture_output=True,
                       text=True, timeout=30, cwd=str(ROOT))
    assert r.returncode == 0, f"node 执行失败：{r.stderr[-500:]}"
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert o["capBare"] == ["1", "capture", None, None, None, None], o["capBare"]
    assert o["capPt"] == ["1", "capture", None, None, None, "7"], o["capPt"]
    assert o["res"] == ["1", "result", None, "T1_x-2", None, None], o["res"]
    assert o["edit"] == ["1", "edit", None, None, "T2_y-3", None], o["edit"]
    assert o["rec"] == ["1", "records", "9", None, None, None], o["rec"]
    assert o["capSlash"] is None and o["capPlural"] is None, "残缺形态不得误入 v2 分支"

    # 委托行按上述组号取值（m6=可选点位、m4=result 任务、m5=edit 任务）
    body = _fn_body(v2, "function renderRoute(route, main) {")
    assert "window.__ghzV2Capture.renderCapture(main, pid, m[6]); return; }" in body
    assert "window.__ghzV2Result.renderResult(main, pid, m[4]); return; }" in body
    assert "window.__ghzV2Edit.renderEdit(main, pid, m[5]); return; }" in body
    # 三委托均带 window guard（文件未加载落占位，不白屏）
    assert body.count("kind === 'capture' && window.__ghzV2Capture") == 1
    assert body.count("kind === 'result' && m[4] && window.__ghzV2Result") == 1
    assert body.count("kind === 'edit' && m[5] && window.__ghzV2Edit") == 1
    # 出口侧销毁（评审 W2）：离开②③④到任何屏统一 destroyMap（幂等无害）
    assert body.index("window.__ghzV2Map.destroyMap();") < body.index("if (route === 'projects')")
    # 主界面级路由表（评审修正：invitations 不得注册为项目内形态）
    assert "var MAIN_ROUTES = ['projects', 'invitations'];" in v2


# ====== ⑤ 提交链结构（v2_capture.js）======

def test_capture_submit_chain_structure():
    cap = _read("v2_capture.js")
    # 进屏清空共享 state.images（防上轮/旧判别页残留混入本轮提交）
    rc = _fn_body(cap, "function renderCapture(main, pid, ptid) {")
    assert "window.__ghz.state.images = [];" in rc and "state.description = '';" in rc
    # 上传：压缩 b64 → Blob multipart，filename 以 .jpg 后缀（app_v2 按后缀校验）
    start = _fn_body(cap, "function start() {")
    assert "new FormData()" in start and "new Blob([arr], { type: 'image/jpeg' })" in start
    assert "'.jpg'" in start, "Blob filename 须带 .jpg 后缀（app_v2 ALLOWED_EXTS 校验）"
    assert "'/api/v2/uploads', { method: 'POST', body: form }" in start
    # 建任务五键（项目内必挂点位 + tags）
    assert "image_hashes: hashes, project_id: Number(CAP.pid), point_id: Number(CAP.ptid)," in start
    assert "tags: CAP.tags || []," in start and "metadata:" in start
    # run → 轮询：3s×60 超时（不悬挂、不伪造）。评审 W3#12 修订：超时≠失败——
    # 后端远未到 600s 悬挂阈，超时给「重新识别」必被 409 task_not_rerunnable 拒绝
    # 并误导用户；改为如实文案、不给重试入口（failView 第二参 false）
    poll = _fn_body(cap, "function startPoll() {")
    assert "}, 3000);" in poll and "n > 60" in poll
    assert "failView('识别仍在后台进行（超过 3 分钟未出终态）。可稍后回到本点位记录查看结果；若确认已失败可稍后再试', false)" in cap
    # 阶段映射（status → STAGES 下标）
    stage = _fn_body(cap, "function stageOf(status) {")
    for k in ("'QUEUED': 0", "'ANALYZING': 2", "'GENERATING_REPORT': 4", "'COMPLETED': 6"):
        assert k in stage, f"阶段映射缺 {k}"
    # FAILED 自动重试一次；重试耗尽 failView +「不返回伪造结果」
    assert "if (CAP.tries < 1) {" in poll and "正在自动重试" in cap
    fail = _fn_body(cap, "function failView(msg, canRetry) {")
    assert "不返回伪造结果" in fail and "capRetry" in fail
    # 跨路由恢复：人不在⑤轮询不中断；回⑤恢复渲染
    assert "function restoreOrIdle() {" in cap
    # 评审 #2/#18：COMPLETED 人不在⑤只 toast 不拽屏（死分支已落地为真分支）
    assert "currentRoute().indexOf('capture') >= 0" in cap and "结果见该点位记录" in cap
    # 无 ptid 进屏：选点位（过滤废弃点），空态给「去选点」
    pick = _fn_body(cap, "function pickPoint(pid) {")
    assert "p.status !== 'abandoned'" in pick and "还没有可判别的点位" in pick
    assert "capGoPoint" in pick
    # 标签：自由输入 ≤20 字、≤10 条；建议来自 /records/options（前 8 条，失败静默）
    tags = _fn_body(cap, "function bindTags(pid) {")
    assert "'/api/v2/projects/' + pid + '/records/options'" in tags
    assert "sug.slice(0, 8)" in tags and ".catch(function () {})" in tags
    assert "v.length > 20" in cap and "CAP.tags.length < 10" in cap
    # 润色：独立 POST /polish，多版本选择不覆盖原文
    polish = _fn_body(cap, "function doPolish() {")
    assert "'/polish'" in polish and "不会覆盖原文" in polish


# ====== ⑥ 折叠边界与判别人门控（v2_result.js）======

def test_result_folding_boundary_and_owner_gating():
    res = _read("v2_result.js")
    draw = _fn_body(res, "function draw(pid, taskId, task) {")
    # 同构消费：buildResultHtml({ output: professional_report })，无双重包裹
    assert "window.__ghz.buildResultHtml({ output: pr })" in draw
    assert "buildResultHtml({ output: { output" not in res
    # 评审 #6/#11/#13：空报告占位（不渲染伪造 E1 速览）
    # 20261213：无报告时按状态分别说明（失败/识别中/已取消），不再对失败任务写「识别完成后再查看」
    assert "这条记录识别失败，没有生成结果" in res
    # 只看会显示到页面上的文案（排除代码注释）：失败任务不得再提示「识别完成后再查看」
    shown = "\n".join(l for l in res.splitlines() if not l.strip().startswith("//"))
    assert "识别完成后再查看结果" not in shown
    # 判别人/标签条（定稿 L141-142）在 box_render（draw 拆占位/报告两分支后共用的渲染尾段）
    box = _fn_body(res, "function box_render(pid, taskId, task, h, mine, abandoned, noReport, canRetry) {")
    # 标签文案：20261213 起「判别人」改为「识别人」（与查询中心一致，避免被读成动词）
    assert "识别人：" in box and "task.owner_name" in box and "rec-tag" in box
    # 门控：mine=owner_uid===CURRENT.id（经 __ghzCurrentUser），mine && !abandoned 才出修改按钮
    assert "Number(task.owner_uid) === Number(me.id)" in draw
    # 20261213：「修改」按钮在标题栏函数 resTopOps 里生成（仍只对判别人本人显示），
    # 非判别人的只读说明仍在 box_render 里
    ops = _fn_body(res, "function resTopOps(mine, abandoned, hasReport) {")
    assert "if (mine) {" in ops and 'id="resEdit"' in ops
    assert "仅识别人可修改" in box, "非判别人只读说明（在 box_render 共用尾段）"
    # 评审 #4/#12 语义：废弃点不冻结既有记录修改（后端 PATCH 同口径）——旧禁止文案删除，
    # 废弃态仅由顶栏「（点位已废弃）」标注
    assert "不可再修改判别内容" not in res, "废弃点不得禁止修改（与定稿 D1/D11 及后端口径对齐）"
    assert "（点位已废弃）" in draw, "废弃态标注在顶栏"
    # 悬挂回调守卫：切屏后响应到达不渲染
    assert "if (!$('resBox')) return;" in _fn_body(res, "function renderResult(main, pid, taskId) {")
    # 折叠边界（工单 spec 的代码锚点）：DOM 后处理不动 buildResultHtml；
    # 只折叠详情卡（.card:not(.res-first)）；关键依据=地质条件+成因分析+现场观察、
    # 完整报告=治理方案段；造价卡/规范来源等留 rest 常显
    fold = _fn_body(res, "function foldDetail() {")
    assert 'shell.querySelector(\'.card:not(.res-first)\')' in fold
    assert "'地质条件': 1" in fold and "'现场观察': 1" in fold
    assert "indexOf('成因分析') === 0" in fold
    assert "mk('关键依据', basis)" in fold and "mk('完整报告', treat)" in fold
    assert "'treat-seg'" in fold and "'treat-opt'" in fold, "治理方案段入「完整报告」折叠"
    assert fold.count("rest.push(el)") == 2, "其余节点（造价卡/规范来源 section）保持常显"
    # details 默认收起：创建的是 <details> 元素且未设 open 属性
    assert "document.createElement('details')" in fold and "open" not in fold


# ====== 导出面纯增量 + 全前端修改痕迹 grep 补口 ======

def test_app_exports_incremental_and_current_user():
    app = _read("app.js")
    # W3 纯增量导出（⑤⑥复用既有内部能力，零行为改动）
    for name in ("readAndCompress:", "addImages:", "renderThumbs:", "buildResultHtml:",
                 "STAGES:", "renderStageList:", "renderLoadingCard:", "stopStageTimer:"):
        assert name in app, f"app.js 导出面缺 {name}"
    # auth_ui：⑥⑦判别人判定取当前用户
    ui = _read("auth_ui.js")
    assert "window.__ghzCurrentUser = function () { return CURRENT; };" in ui


def test_no_revision_trace_words_all_frontend_files():
    """定稿 UI 验收 L252/D13：全部前端文件无「修改次数|修改历史」。
    实现方测了三新文件、并行 W2 文件测了 7 个 W2 文件——本例补口为
    static 根目录全部 js/html/css 全量扫描（含 app.js/auth_ui.js）。"""
    for f in sorted(STATIC.glob("*.js")) + sorted(STATIC.glob("*.html")) + sorted(STATIC.glob("*.css")):
        text = f.read_text(encoding="utf-8", errors="ignore")
        assert "修改次数" not in text and "修改历史" not in text, \
            f"{f.name} 出现修改痕迹字样（定稿 UI 验收 L252/D13）"


def test_styles_css_w3_classes():
    css = _read("styles.css")
    for cls in (".cap-tag{", ".cap-tag__rm{", ".cap-suggest{", ".cap-point{",
                ".res-meta{", ".res-fold{", ".res-readonly-note{", ".edit-denied{",
                ".opt-item{"):
        assert cls in css, f"styles.css 缺 {cls}"
