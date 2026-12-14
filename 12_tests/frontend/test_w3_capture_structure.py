# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w3_capture_structure.py - W3 ⑤⑥⑦结构断言（读静态/后端文件，零浏览器）

与 test_web_capture_result_edit.py（Playwright 渲染）和 test_web_run_task.py（TestClient
打桩全链）互补，补三处缺口（全部读文件即可判定）：
- 版本联动/挂载序：三新脚本 v2_capture/result/edit + SW CACHE v8（W1/W2 结构测试
  各自断到 W2 为止，W3 的十脚本序与版本 bump 无既有断言）
- 本轮四类实现增量的回归锁定：①app.py deps["run"]（缺键→v2 worker KeyError 任务永远
  FAILED，后端唯一实质缺口）；②app.js api() 错误路径 err.code（APIError 机器码，⑦
  中文映射依赖）；③v2_capture 建议标签端点 /api/v2/projects/{pid}/records/options
  （原 /api/v2/records/options 是不存在的路由）且解析 r.tags 与后端平铺出参同文
  （record_routes.py:222-227）；④④屏「继续判别」带 ptid 进⑤（W2 评审 #9 闭环）
- ⑤屏提交链/降级/恢复结构与⑥折叠边界（回归红线：造价卡与规范来源保持常显——
  既有前端测试以 inner_text 断言其可见，移入折叠会打破全绿约束）
- 「修改次数|修改历史」扩大到 W3 全部改动静态文件
"""
from __future__ import annotations

import re
from pathlib import Path

from _asset_sync import assert_load_order, assert_registered_both

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """按函数头截取函数体（到首个『行首两空格 + }』为止）；找不到即断言失败。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== 版本联动与挂载序 ======

def test_index_mount_order_and_sw_v8():
    html = _read("index.html")
    # 20261211 结构化重构：挂载与加载序均按意图断言，不锁版本号字面量
    sw = _read("geohazard-sw.js")
    for asset in ("v2_capture.js", "v2_result.js", "v2_edit.js"):
        assert_registered_both(asset, html, sw)
    # 十脚本全局序：v2_map 在前、三新屏在 v2_ui 之前（renderRoute 运行期
    # 解引用 __ghzV2Capture/__ghzV2Result/__ghzV2Edit，须先就位）
    assert_load_order(html, ["app.js", "assets/leaflet/leaflet.js", "levels.js",
                             "wgs84.js", "v2_map.js", "v2_capture.js", "v2_result.js",
                             "v2_edit.js", "v2_ui.js", "auth_ui.js"])
    # 20261118 分支C·断言翻转登记：styles v41→42 / CACHE v48→v49 为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    # 20261210：按意图 A 断言（挂载 + index/SW 一致），不锁版本号字面量
    assert_registered_both("styles.css", html, _read("geohazard-sw.js"))
    # SW：CACHE 升 v8，三屏进预缓存（离线首访后可用）
    assert re.search(r"const CACHE = 'geohazard-v\d+'", sw)
    # 三屏必须在 SW 预缓存中（意图 A 已覆盖版本一致性）
    for asset in ("v2_capture.js", "v2_result.js", "v2_edit.js"):
        assert_registered_both(asset, html, sw)


# ====== 路由扩展：capture 可带 ptid（行为级验证 V2_RE）======

def _v2_pattern():
    v2 = _read("v2_ui.js")
    m = re.search(r"var V2_RE = /(.*)/;", v2, re.S)
    assert m, "V2_RE 应存在"
    return re.compile(m.group(1))


def test_capture_route_with_optional_ptid():
    pat = _v2_pattern()
    # 新形态（④「继续判别」带点位进⑤）与旧形态（无 ptid）都必须命中
    assert pat.fullmatch("p/9/capture"), "旧形态 #p/{pid}/capture 不得回归"
    m = pat.fullmatch("p/9/capture/23")
    assert m, "新形态 #p/{pid}/capture/{ptid} 应命中"
    assert m.group(1) == "9" and m.group(6) == "23", "capture/{ptid} 的 ptid 应落在第 6 捕获组"
    # 非法 ptid 拒绝
    assert not pat.fullmatch("p/9/capture/abc")
    # 调度面：capture 分支把 m[6] 交给 renderCapture
    v2 = _read("v2_ui.js")
    assert "if (kind === 'capture' && window.__ghzV2Capture) { window.__ghzV2Capture.renderCapture(main, pid, m[6]); return; }" in v2
    # ④→⑤带点位（W2 评审 #9 点位上下文闭环）
    v2m = _read("v2_map.js")
    assert "go('p/' + pid + '/capture/' + ptid)" in v2m, "「在此点位继续判别」应带 ptid 进⑤"


# ====== 本轮增量②③：err.code 通道 + 建议标签端点 ======

def test_appjs_error_code_channel():
    app = _read("app.js")
    # api() 错误路径结构化携带机器码（⑦ CODE_MSG 映射依赖；与 W1 err.status 同款模式）
    assert "err.status = r.status;" in app
    assert "err.code = (body && typeof body.code === 'string') ? body.code : '';" in app
    # ⑦侧直读：failMsg 先取 e.code，正则兜底，再 CODE_MSG 查表
    edit = _read("v2_edit.js")
    fm = _fn_body(edit, "function failMsg(e) {")
    assert fm.index("(e && e.code)") < fm.index("CODE_MSG[code]"), "err.code 应直读优先于正则兜底"


def test_capture_options_endpoint_bring_pid():
    cap = _read("v2_capture.js")
    # 本轮修复：建议标签须带 pid（/api/v2/records/options 是不存在的路由）
    assert "callApi('/api/v2/projects/' + pid + '/records/options'" in cap, \
        "建议标签端点应为 GET /api/v2/projects/{pid}/records/options（record_routes.py:222）"
    assert "callApi('/api/v2/records/options'" not in cap, "不得回归无 pid 的不存在路由"
    # 出参解析与后端平铺形状同文：{tags:[...], owners:[...]} → r.tags
    assert "var sug = (r && r.tags) || [];" in cap
    # 建议属增强信息：失败静默不阻塞主流程
    assert cap.index("records/options") < cap.rindex(".catch(function () {})")


# ====== 本轮增量①：app.py deps["run"]（v2 worker 识别入口）======

def test_pipeline_deps_exposes_run():
    app = (ROOT / "13_backend" / "app.py").read_text(encoding="utf-8")
    # 缺此键 → v2 worker deps["run"] KeyError → 任务永远 FAILED（本轮唯一后端实质缺口）
    assert '"run": _pipeline.run_image_analysis' in app, \
        "_pipeline_deps 应含 deps['run'] 键（v2 run worker 的识别入口）"
    assert '_app_v2.register_pipeline_deps(lambda: _pipeline_deps())' in app, \
        "v2 应经 register_pipeline_deps 复用同一依赖工厂"


# ====== ⑤屏：提交链 / FAILED 重试 / 降级与恢复 ======

def test_capture_submit_chain_and_retry():
    cap = _read("v2_capture.js")
    # 提交链四步：压缩 → multipart uploads → analysis-tasks(project_id+point_id+tags+metadata) → run
    assert "callApi('/api/v2/uploads'" in cap
    create = re.search(r"callApi\('/api/v2/analysis-tasks', \{.*?\}, 30000\)", cap, re.S)
    assert create, "建任务调用应存在"
    for key in ("project_id", "point_id", "tags", "metadata"):
        assert key in create.group(0), f"建任务体缺 {key}（项目内必挂点位）"
    assert "callApi('/api/v2/analysis-tasks/' + t.task_id + '/run', { method: 'POST' }" in cap
    # 轮询：3s×60（3 分钟超时），超时明示不伪造
    poll = _fn_body(cap, "function startPoll() {")
    assert "setInterval" in poll and "}, 3000);" in poll and "n > 60" in poll
    # FAILED：首次自动重试一次；仍败 → 错误卡可手动重试（不返回伪造结果）
    assert "if (CAP.tries < 1)" in poll and "正在自动重试…" in poll
    fv = _fn_body(cap, "function failView(msg, canRetry) {")
    assert "不返回伪造结果" in fv
    assert 'id="capRetry"' in fv and "'/run', { method: 'POST' }" in fv, "失败卡应有重新识别入口"


def test_capture_shared_state_and_fallbacks():
    cap = _read("v2_capture.js")
    # 进屏清共享 state.images（防上轮判别残留混入本项目点位记录）
    assert "window.__ghz.state.images = [];" in cap
    # 上传复用 app.js 导出（不重造轮子）
    assert "G.addImages(" in cap and "G.renderThumbs()" in cap
    # 无 ptid 旧链降级：选 active 点位（过滤 abandoned），空态引导去选点
    pp = _fn_body(cap, "function pickPoint(pid) {")
    assert "p.status !== 'abandoned'" in pp, "降级选点应过滤废弃点（废弃点不可判别）"
    assert "还没有可判别的点位" in pp and "去选点" in pp
    # 跨路由恢复：回⑤任务在跑则恢复轮询
    assert _fn_body(cap, "function restoreOrIdle() {").strip().splitlines()[1].strip() \
        == "if (CAP.running && CAP.taskId) {"


# ====== ⑥屏：折叠边界（回归红线）与权限可见性 ======

def test_result_fold_boundary_keeps_cost_and_refs_visible():
    res = _read("v2_result.js")
    fd = _fn_body(res, "function foldDetail() {")
    # DOM 后处理：不改 buildResultHtml（旧判别页/历史快照共用）
    assert "window.__ghz.buildResultHtml({ output: pr })" in res
    # 折叠组：关键依据=地质条件/现场观察/成因分析；完整报告=治理方案段
    for k in ("'地质条件'", "'现场观察'", "'成因分析'"):
        assert k in fd, f"折叠分组缺 {k}"
    # rest 常显（不入折叠）：造价卡 cost-card 与规范来源 section
    assert "cost-card" in fd and "规范来源" in fd, "造价卡/规范来源必须保持常显（既有测试红线）"
    # details 默认收起：mk 工厂不得设置 open 属性
    mk = re.search(r"var mk = function \(label, nodes\) \{.*?\};", fd, re.S)
    assert mk and "open" not in mk.group(0), "折叠 details 不得默认展开"


def test_result_edit_visibility_and_readonly():
    res = _read("v2_result.js")
    # 修改按钮权限判定：owner_uid===CURRENT.id（__ghzCurrentUser，前端隐藏+后端 403 双保险）
    assert "window.__ghzCurrentUser" in res
    assert "Number(task.owner_uid) === Number(me.id)" in res
    # 废弃点：即便判别人本人也不可修改（记录保留可查）
    dr = _fn_body(res, "function draw(pid, taskId, task) {")
    # 评审 #4/#12：门控只按判别人（mine），在 box_render（draw 拆两分支后的共用尾段）
    box = _fn_body(res, "function box_render(pid, taskId, task, h, mine, abandoned, noReport, canRetry) {")
    # 20261213：「修改」按钮移到标题栏函数 resTopOps（仍只对判别人本人显示）
    ops = _fn_body(res, "function resTopOps(mine, abandoned, hasReport) {")
    assert "if (mine)" in ops and 'id="resEdit"' in ops
    assert "仅识别人可修改" in box
    # 废弃点标注移顶栏（draw），不再禁止修改（评审 #4/#12）
    assert "点位已废弃" in dr


# ====== D13/L252 扩大面（W3 全部改动静态文件）======

def test_no_revision_trace_words_all_w3_files():
    for name in ("v2_capture.js", "v2_result.js", "v2_edit.js", "v2_ui.js", "v2_map.js",
                 "app.js", "index.html", "styles.css", "geohazard-sw.js", "auth_ui.js"):
        text = _read(name)
        assert "修改次数" not in text and "修改历史" not in text, \
            f"{name} 出现修改痕迹字样（定稿 UI 验收 L252/D15）"
