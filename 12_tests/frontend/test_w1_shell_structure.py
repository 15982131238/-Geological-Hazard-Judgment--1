# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w1_shell_structure.py - W1 导航骨架静态结构断言（读文件即判定）

与 test_web_v2_shell.py（Playwright+真实后端真路径）互补：本文件零浏览器、零出网，
全部断言读 14_miniapp/static 静态文件即可判定，补足纯 grep 之外的**行为级**结构面：
- index.html 挂载序与资源版本（W1 评审修复后：app.js?v=28（api 层抛错携带
  err.status/detail）/ v2_ui.js?v=2 夹在 app.js 与 auth_ui.js 之间 /
  styles.css?v=29、auth_ui.js?v=28）
- v2_ui.js V2_RE 路由树行为级验证：合法 hash 形态逐条命中、非法形态拒绝
  （比 grep 子串强：子串断言抓不住「路由形态写错但仍含关键词」的回归；
  评审 W1#7 修正：邀请通知为主界面级 #invitations，非 #p/{pid}/invitations）
- ①主界面三态（加载/空态引导创建/错误重试）与卡片取数面（point_count/member_count
  →「N个点位 · M名成员」，严格对齐定稿①卡面、无额外标记）、点卡进 #p/{pid}/map 的接线
- 创建项目表单：maxlength 50/500、前端 2-50 字校验、409 按结构化状态码
  （err.status，兜底解析「服务器返回 NNN」前缀）→「已存在同名项目」文案映射
- 项目内子路由占位屏：SCREEN_NAMES 九屏名（定稿命名：修改保存/邀请搜索）、
  「将在后续版本开放」、返回入口（不伪造功能）
- 红点接线全链：pending&limit=1 数据源、total 取数、失败静默、badgeTotal→renderNav
  的 .nav-badge 挂 profile 项、游客不拉取
- auth_ui.js 终态：navItems 两分支精确数组、go() 游客拦截 + D7 登录用户 #judge 拦回
  主界面 + 管理路由兜底 projects、renderRoute v2 分支先于旧白名单、hashchange 先 v2
  后旧 5 值、enterByRole 落地+统一经 go()、renderNav 项目内子路由「我的项目」保持
  选中、__ghzNav 暴露、v2_ui 动态取 api
- 硬约束保留：G.renderMain（⑤判别页底座）、renderHistoryPage 与 #history 白名单
  （D3 移出导航但路由保留）、游客通道 judge（conftest ghz_guest 依赖）、app.js 出参
- styles.css 新类定义（proj-card/proj-empty/proj-input/nav-badge/proj-todo）
- styles.css 可读性/触控地板（20261118 分支C：.topbar__sub 字号全视口 ≥12px、
  .sidenav button min-height 各档 ≥44px——DOM 审计 F-font/A-tap low 清零守卫）
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


@pytest.fixture(scope="module")
def ui() -> str:
    return (STATIC / "auth_ui.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def v2() -> str:
    return (STATIC / "v2_ui.js").read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    """按函数头截取函数体（到首个『行首两空格 + }』为止）；找不到即断言失败。"""
    m = re.search(re.escape(header) + r".*?\n  \}", src, re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


# ====== index.html：挂载序与资源版本 ======

def test_index_html_mount_order_and_versions():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    # W1 及评审修复改动的版本（geohazard-sw.js cache-first：bump ?v= 即换新）
    # 20261118 分支C·断言翻转登记：styles v41→42 / CACHE v48→v49 为本轮有意契约
    # 变更 bump（顶栏副标题 .topbar__sub 全视口 ≥12px + 手机档 .sidenav button
    # min-height 42→44），上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    assert 'styles.css?v=47' in html, "styles.css 应 bump 到 v=42（20261118 分支C·UX：顶栏副标题全视口 ≥12px（桌面 11→12、手机 10→12，F-font 清零）+ 手机档侧导航按钮 min-height 42→44（A-tap low 清零））"
    assert 'auth_ui.js?v=28' in html, "auth_ui.js 应 bump 到 v=20（W3：导出 __ghzCurrentUser 供⑥修改按钮可见性）"
    assert 'v2_ui.js?v=11' in html, "v2_ui.js 应 bump 到 v=8（W2删除/查询中心：项目卡删除入口+map?focus 路由）"
    assert 'app.js?v=31' in html, "app.js 应 bump 到 v=29（W3：导出面扩展——⑤⑥复用内部能力）"
    assert 'v2_capture.js?v=8' in html and 'v2_result.js?v=9' in html and 'v2_edit.js?v=3' in html,         "W3 三屏应以 v=1 挂载（v2_result v6：G3 收口删冗余返回按钮）"
    assert 'v2_map.js?v=32' in html, "v2_map.js 应 bump 到 v=27（20261118 分支B：地图页 DOM 审计清零）"
    # 加载序：app.js → v2_ui.js → auth_ui.js（v2_ui 先加载、运行期动态取
    # window.__ghz.api，auth_ui.js 加载期覆写 api 才能对 v2_ui 生效）；
    # W2 新增 leaflet/levels/wgs84/v2_map 介于 app.js 与 v2_ui.js 之间（运行时
    # 三屏渲染依赖 L/levels/wgs 全局，v2_ui.renderRoute 运行期解引用 __ghzV2Map）
    i_app = html.index('app.js?v=31')
    i_v2 = html.index('v2_ui.js?v=11')
    i_auth = html.index('auth_ui.js?v=28')
    i_leaf = html.index('leaflet.js?v=1')
    i_lvl = html.index('levels.js?v=1')
    i_wgs = html.index('wgs84.js?v=1')
    i_map = html.index('v2_map.js?v=32')
    assert i_app < i_leaf < i_lvl < i_wgs < i_map < i_v2 < i_auth, \
        "挂载序必须为 app.js → leaflet → levels → wgs84 → v2_map → v2_ui → auth_ui"


# ====== v2 路由树：行为级验证 ======

def _v2_pattern(v2: str):
    m = re.search(r"var V2_RE = /(.*)/;", v2, re.S)
    assert m, "V2_RE 路由正则应存在"
    return re.compile(m.group(1))


def _is_v2_route(pat, route: str) -> bool:
    """v2_ui.js isV2Route 同款判定：主界面级特判 + V2_RE 全串匹配。"""
    return route in ("projects", "invitations") or pat.fullmatch(route) is not None


def test_v2_route_tree_registers_all_eleven_forms(v2):
    pat = _v2_pattern(v2)
    # 定稿§三导航树全树：#projects + 主界面级 #invitations + ②…⑩ 共 11 条合法形态
    valid = [
        "projects",
        "invitations",             # 邀请通知（主界面级，评审 W1#7：入口在①红点无 pid）
        "p/1/map",                 # ② 项目内地图
        "p/23/point",              # ③ 选点
        "p/3/records/45",          # ④ 点位记录（{ptid}）
        "p/7/capture",             # ⑤ 判别页
        "p/7/capture/23",          # ⑤ 判别页（W3：④继续判别带点位直达）
        "p/9/result/abC_12-3",     # ⑥ 结果页（{task_id}）
        "p/11/edit/T1_a-B",        # ⑦ 修改保存（{task_id}）
        "p/2/export",              # ⑧ 筛选与导出
        "p/5/members",             # ⑨ 成员管理
        "p/8/invite",              # ⑩ 邀请搜索
    ]
    for r in valid:
        assert _is_v2_route(pat, r), f"合法路由 {r} 应命中路由树"
    # 非法形态必须拒绝（旧路由/残缺形态不得误入 v2 渲染分支）
    invalid = [
        "p/1", "p/abc/map", "p/1/unknown", "p/1/map/extra",
        "p/1/records", "p/1/result", "p/1/edit",
        "p/40/invitations",        # 评审 W1#7：邀请通知不得是项目内形态
        "judge", "history", "profile", "users", "stats", "",
    ]
    for r in invalid:
        assert not _is_v2_route(pat, r), f"非法路由 {r} 不应命中路由树"


def test_v2_screen_names_match_spec(v2):
    # 定稿屏名（评审 W1#11：⑦「修改保存」⑩「邀请搜索」）；邀请通知为主界面级
    # 路由，不走项目内 SCREEN_NAMES（见 renderRoute invitations 分支）
    m = re.search(r"var SCREEN_NAMES = \{(.*?)\};", v2, re.S)
    assert m, "SCREEN_NAMES 屏名表应存在"
    body = m.group(1)
    for kind, label in (("map", "项目地图"), ("point", "选点"),
                        ("records", "点位记录"), ("capture", "判别"),
                        ("result", "识别结果"), ("edit", "修改保存"),
                        ("export", "筛选与导出"), ("members", "成员管理"),
                        ("invite", "邀请搜索")):
        assert f"'{kind}': '{label}'" in body, f"屏名表缺 {kind}→{label}"
    assert "'invitations'" not in body, "邀请通知是主界面级路由，不应在项目内屏名表"
    # 主界面级占位分支：renderRoute 对 #invitations 有独立命名
    rr = _fn_body(v2, "function renderRoute(route, main) {")
    assert "if (route === 'invitations')" in rr and "邀请通知" in rr


# ====== ①主界面：三态与卡片取数面 ======

def test_main_screen_states_and_card_dataface(v2):
    # 加载态（renderProjects 首帧 + drawProjects loading 分支同文案）
    assert 'id="projBox"' in v2, "项目卡容器 #projBox 应存在"
    assert v2.count("正在加载项目…") >= 2, "加载态文案应在首帧与 loading 分支各出现"
    # 空态引导创建（定稿①：无项目→引导创建）
    assert "还没有项目" in v2, "空态标题文案"
    assert "创建第一个调查项目后" in v2, "空态引导创建文案"
    assert "proj-empty" in v2, "空态应挂 proj-empty 样式类"
    # 错误重试：不吞错误信息 + 重试按钮回 loadProjects
    assert "项目列表加载失败：" in v2
    assert 'id="projRetry"' in v2 and ">重试</button>" in v2
    assert "projRetry" in _fn_body(v2, "var rb = $('projRetry');")
    # 卡片取数面：GET /api/v2/projects 出参 point_count/member_count →「N个点位 · M名成员」
    # （严格对齐定稿①卡面：项目名+点位数+成员数，评审 W1#10 删除定稿外的「· 我创建」）
    assert "callApi('/api/v2/projects'" in v2, "列表数据源应为 GET /api/v2/projects"
    assert "esc(p.point_count || 0) + '个点位 · ' + esc(p.member_count || 0) + '名成员</div>'" in v2
    assert "我创建" not in v2, "卡面不得有定稿之外的标记（评审 W1#10）"
    # 点卡可点：进项目内路由 #p/{pid}/map
    assert "go('p/' + c.dataset.pid + '/map')" in v2


def test_create_project_form_validation_and_409_copy(v2):
    # 创建入口 + 内联表单
    assert 'id="btnNewProj"' in v2 and "＋ 创建新项目" in v2
    assert 'id="projName"' in v2 and 'maxlength="50"' in v2
    assert 'placeholder="项目名称（2-50字）"' in v2
    assert 'id="projDesc"' in v2 and 'maxlength="500"' in v2, "描述 ≤500 前端限长"
    # 前端校验：名称 2-50 字
    assert "if (name.length < 2 || name.length > 50) { m.textContent = '项目名称需为 2-50 个字'; return; }" in v2
    # 提交面：POST /api/v2/projects 携带 name+description
    assert "body: JSON.stringify({ name: name, description: desc })" in v2
    # 防重入（评审 W1#2/#17）：提交中禁用按钮并忽略再次点击，失败恢复
    assert "if (sb.disabled) return;" in v2
    assert "sb.disabled = true;" in v2 and "sb.disabled = false;" in v2
    # 409 重名 → 可操作文案：按结构化状态码分支（err.status 优先，旧缓存 app.js
    # 兜底解析「服务器返回 NNN」固定前缀；评审 W1#1/#15 废止 msg.indexOf('409') 文案子串）
    assert "if (st === 409) m.textContent = '已存在同名项目，请换一个名称';" in v2
    assert "indexOf('409')" not in v2, "不得再对错误文案做 '409' 子串匹配"
    assert "toast('项目已创建')" in v2
    # 唯一主按钮（评审 W1#8）：表单展开时「＋ 创建新项目」降级软按钮「收起」
    assert "nb.className = opening ? 'btn btn--soft' : 'btn btn--primary';" in v2
    assert "nb.textContent = opening ? '收起' : '＋ 创建新项目';" in v2


# ====== 项目内子路由：W1 统一占位屏（不伪造功能）======

def test_subroute_placeholder_screen(v2):
    body = _fn_body(v2, "function renderRoute(route, main) {")
    assert "if (route === 'projects') { renderProjects(main); return; }" in body
    # 非法子路由兜底回主界面
    assert "if (!m) { go('projects'); return; }" in body
    # W1 占位屏：屏名 + 「将在后续版本开放」+ 返回主界面入口
    assert "将在后续版本开放" in body
    assert 'id="projBack"' in body and "← 返回我的项目" in body
    assert "该页面属于项目内功能" in body


# ====== 邀请红点：数据源接线全链 ======

def test_badge_data_source_wiring(v2, ui):
    body = _fn_body(v2, "function refreshBadge(force) {")
    # 无 token 不拉（游客/未登录）
    assert "if (!window.__ghzToken) return;" in body
    # 数据源：待处理邀请接口（limit=1 只截行，total 仍为全量 pending 数）
    assert "callApi('/api/v2/invitations?status=pending&limit=1'" in body
    # 取数：total → BADGE.total；失败静默（保留上次计数，不打扰主流程）
    assert "BADGE.total = (r && r.total) || 0;" in body
    assert ".catch(function () {})" in body
    # 拉完刷新导航（红点数进 renderNav）
    assert "window.__ghzRefreshNav" in body
    # 导航侧：badgeTotal 出口 + 挂 profile（个人信息）项旁的 .nav-badge
    assert "badgeTotal: function () { return BADGE.total; }" in v2
    nav_body = _fn_body(ui, "function renderNav() {")
    assert "window.__ghzV2.badgeTotal" in nav_body
    # W5 评审 #7 收敛双落点：计数集中到「🔴 邀请通知」可点击项，profile 旁不再重复
    assert 'it[0] === "profile"' not in nav_body, "profile 项旁不再渲染 badge（W5 收敛单落点）"
    assert 'data-r="invitations"' in nav_body
    assert '<span class="nav-badge">' in nav_body


# ====== auth_ui.js 终态：导航/调度/落地 ======

def test_nav_items_terminal_state(ui):
    body = _fn_body(ui, "function navItems() {")
    # admin 分支终态五项（定稿§三：用户管理/使用情况统计/我的项目/个人信息/退出登录）
    assert "['users', '用户管理'], ['stats', '使用情况统计']," in body
    assert "['projects', '我的项目'], ['profile', '个人信息'], ['logout', '退出登录']];" in body
    # 用户分支终态三项
    assert "return [['projects', '我的项目'], ['profile', '个人信息'], ['logout', '退出登录']];" in body
    # D7：快速识别下线；D3：我的历史记录移出（路由保留但不得入口）
    assert "灾害判断" not in body
    assert "'judge'" not in body
    assert "我的历史记录" not in body


def test_go_fallback_and_route_dispatch(ui):
    go_body = _fn_body(ui, "function go(r) {")
    # 评审 W1#4：游客（自动化专用通道）无 token，仅 judge 可达，拦截其余跳转防 401 错误框
    assert "if (CURRENT.role === 'guest' && r !== 'judge') { toast('游客模式仅开放快速识别（自动化专用通道）'); return; }" in go_body
    # 评审 W1#14（D7 收口）：登录用户（旧书签/hash 直达）#judge 一律拦回主界面
    assert "if (r === 'judge') { toast('快速识别已下线，请在项目中开展判别'); r = 'projects'; }" in go_body
    # D7：非 admin 访问管理路由兜底由 judge 改 projects
    assert "if (!isAdmin() && (r === 'users' || r === 'stats')) { toast('403：无管理员权限'); r = 'projects'; }" in go_body
    rr_body = _fn_body(ui, "function renderRoute() {")
    # v2 分支：isV2Route 判定 + 渲染进 #main
    assert "var isV2 = !!(v2 && v2.isV2Route && v2.isV2Route(ROUTE));" in rr_body
    assert "else if (isV2) { v2.renderRoute(ROUTE, main); }" in rr_body
    # v2 分支先于旧路由分支调度（history/profile/users 不得截胡 v2 路由群）
    assert rr_body.index("else if (isV2)") < rr_body.index("else if (ROUTE === 'history')")


def test_hashchange_v2_first_then_legacy_whitelist(ui):
    i0 = ui.index("window.addEventListener('hashchange'")
    i1 = ui.index("document.addEventListener('DOMContentLoaded'", i0)
    blk = ui[i0:i1]
    # 白名单先匹配 v2 路由群，再匹配旧 5 值（users/stats/judge/history/profile）
    assert "v2.isV2Route(h)" in blk
    assert blk.index("isV2Route(h)") < blk.index("var vAdmin")
    assert "['users', 'stats', 'judge', 'history', 'profile']" in blk


def test_enter_by_role_landing_and_badge_pull(ui):
    body = _fn_body(ui, "function enterByRole() {")
    # 落地终态：admin→users / 用户→projects / 游客（自动化专用通道）仍 judge
    assert "var fallback = isAdmin() ? 'users' : (CURRENT.role === 'guest' ? 'judge' : 'projects');" in body
    # URL hash 直达：v2 路由群先于旧白名单校验
    assert body.index("isV2Route(h)") < body.index("vAdmin.indexOf(h)")
    # 统一经 go() 落地（写 hash + renderNav + renderRoute，登录后 URL 带 #projects）
    assert "go(target);" in body
    # 红点：登录/会话恢复拉取一次；游客（无 token）不拉
    assert "v2.refreshBadge" in body and "CURRENT.role !== 'guest'" in body


def test_cross_file_exports_and_selected_state(ui, v2):
    # __ghzNav 暴露 go() 供 v2_ui 复用（统一写 hash + renderNav + renderRoute）
    assert "window.__ghzNav = { go: go };" in ui
    assert "window.__ghzNav.go" in v2
    # renderNav：项目内子路由（#p/{pid}/…）时「我的项目」保持选中态
    nav_body = _fn_body(ui, "function renderNav() {")
    assert "var onProjGroup = (ROUTE === 'projects') || (ROUTE.indexOf('p/') === 0);" in nav_body
    # v2_ui 动态取 api：auth_ui.js 模块执行期覆写 api（401 统一清 token 回登录），
    # 静态捕获引用会绕开该覆写——callApi 必须每次调用时读 window.__ghz.api
    call_body = _fn_body(v2, "function callApi(path, opts, timeoutMs) {")
    assert "window.__ghz && window.__ghz.api" in call_body
    assert "var api = G.api" not in v2, "v2_ui.js 不得在加载期静态捕获 api 引用"


# ====== 硬约束保留（改动的红线）======

def test_hard_constraints_preserved(ui):
    # ⑤底座：G.renderMain 判别页渲染代码整体保留（renderRoute judge 分支）
    assert "if (G.renderMain) G.renderMain();" in ui
    # D3：#history 路由与 renderHistoryPage 保留（移出导航但不删路由）
    assert "function renderHistoryPage()" in ui
    assert "else if (ROUTE === 'history') { renderHistoryPage(); }" in ui
    assert "['judge', 'history', 'profile']" in ui, "旧白名单 history 保留"
    # 游客通道保留：conftest.py:87-90 ghz_guest 注入依赖 guest 直达 judge 入口
    assert "CURRENT = CURRENT || { username: 'guest', real_name: '游客', role: 'guest' };" in ui
    assert "ROUTE = 'judge';" in ui
    # app.js 出参在位（评审 W1#1：api() 抛错额外携带 err.status/err.detail，
    # 消息格式与出参面不变；renderMain/renderHistoryDetailBox 底座未动）
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "renderMain: renderMain" in app
    assert "renderHistoryDetailBox: renderHistoryDetailBox" in app
    assert "err.status = r.status; err.detail = dstr;" in app  # W3 期并行重构后的字面量
    # 评审 W1#5：SW 预缓存清单纳入 v2_ui.js（离线且本地无缓存首访不空白）
    sw = (STATIC / "geohazard-sw.js").read_text(encoding="utf-8")
    assert "'/static/v2_ui.js?v=" in sw  # W2 门禁改造：ASSETS 带版本化 URL
    assert "'/static/v2_map.js?v=32'" in sw and "'/static/v2_capture.js?v=8'" in sw         and "'/static/v2_result.js?v=9'" in sw and "'/static/v2_edit.js?v=3'" in sw,         "W2/W3 新资产应随 bump 同步登记进 SW ASSETS（评审 W2 口径：bump 必同步）"


def test_styles_css_new_classes():
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    for cls in (".proj-card{", ".proj-empty{", ".proj-input{",
                ".nav-badge{", ".proj-todo{"):
        assert cls in css, f"styles.css 缺 {cls} 样式定义"


def test_styles_css_readability_and_tap_floor():
    """可读性/触控地板（DOM 审计 F-font 与手机档 A-tap low 清零的持久化守卫）。
    - 20261209 用户裁决：顶栏副标题 .topbar__sub 已整体删除（顶栏做减法），
      styles.css 中其历史字号声明保留不再强断——改守卫顶栏标题与侧栏字号地板。
    - .sidenav button min-height 各声明档 ≥44px（手机 ≤768px 档 42→44，触控高度
      达建议值；桌面档 44 与 ≥1600px 档 48 只增不减）
    解析口径：收集 styles.css 中该选择器的全部对应声明逐条验地板——未声明字号/
    高度的档位继承前一档，任何一处声明低于地板即回归（静态等价于全视口达标）。
    """
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    # 顶栏标题（.topbar__title / .topbar h1）桌面档字号仍在位，防顶栏排版塌陷
    title_sizes = [int(m) for m in re.findall(
        r"\.topbar__title\s*\{[^}]*?font-size:\s*(\d+)px", css)]
    assert title_sizes, "styles.css 应存在 .topbar__title 的 font-size 声明"
    assert all(fs >= 16 for fs in title_sizes), \
        f".topbar__title 字号须 ≥16px（当前声明 {title_sizes}）"
    min_heights = [int(m) for m in re.findall(
        r"\.sidenav button\s*\{[^}]*?min-height:\s*(\d+)px", css)]
    assert min_heights, "styles.css 应存在 .sidenav button 的 min-height 声明"
    assert all(mh >= 44 for mh in min_heights), \
        f".sidenav button min-height 须各档 ≥44px（当前声明 {min_heights}，手机档触控回归）"
