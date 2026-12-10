# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w5_members_invite_static_structure.py - W5 ⑨⑩+红点接受路径 静态结构补充

与 test_web_members_invite.py（静态子串断言 + Playwright 权限门控/三态/冷却/红点接受）
和既有 12_tests/e2e/test_invite_search_v2.py（搜索三态/project_id 安防/部门接口/冷却/
频控后端面）互补：本文件零浏览器、零出网，读静态文件即判定，补足四个面：
- index/SW 接线闭环：W5 全部版本 bump（三新屏（members/invite v2、export v3）/v2_ui v6/auth_ui v19/styles v33 及
  W2-W4 屏连带 bump）、加载序（⑨⑩排在 v2_ui 之后 auth_ui 之前——调度运行期解引用）、
  SW CACHE（随资源版本联动，正则匹配 geohazard-v\d+） + ASSETS 与 index 版本化引用逐字同步
- v2_ui 调度：invitations 主界面级真实现（替换 W1 占位，走 __ghzV2Invite.renderInvitations）、
  members/invite 两行委托 + window guard、refreshBadge(force) 绕过 5s 节流的精确行、
  回①触发 refreshBadge()
- auth_ui renderNav：「🔴 邀请通知 (N)」项承载红点入口（badge>0 才出现、计数内嵌、
  位于退出登录之前）；W1 的 profile 项 nav-badge 并存
- ⑨⑩/通知屏深结构（实现方子串断言之外）：悬挂回调守卫、404 头部口径、移除确认完整
  文案、409/404 catch 逐条映射、自我行「（我）」、待接受段样式类、移除/邀请按钮防重入
  与失败恢复、seq 过期响应双路径丢弃、防抖 320ms 具体值与 timer 清理、
  **G2 部门联动（2026-11-15 owner 裁决）**：invDept.onchange 走统一防抖入口
  scheduleSearch（不得直调 doSearch）、「全部成员」快捷复位、双空引导态、
  查询串恒带 q（可为空）+ 有部门时带 department；
  通知屏空态/失败重试/接受拒绝双按钮禁用
- styles.css mem-item 族八类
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


# ====== index 接线与 SW 逐字同步 ======

def test_w5_index_wiring_load_order_and_sw_sync():
    html = _read("index.html")
    # W5 bump：三新屏挂载 + 存量屏连带 bump（styles v33/v2_ui v6/auth_ui v19）
    # 20261118 分支C·断言翻转登记：styles v41→42 / CACHE v48→v49 为本轮有意契约
    # 变更 bump（顶栏副标题全视口 ≥12px + 手机档侧导航按钮 min-height 44），
    # 上一轮 v48 系分支B 首访 fitBounds+ghz-off 修复 bump
    for ref in ("styles.css?v=47", "v2_ui.js?v=11", "auth_ui.js?v=28",
                "v2_members.js?v=4", "v2_invite.js?v=5",
                "v2_map.js?v=32", "v2_export.js?v=17"):
        assert ref in html, f"index.html 缺版本化引用 {ref}"
    # 加载序：⑨⑩在 v2_ui 之后（v2_ui 调度运行期解引用 __ghzV2Members 等，
    # 先加载不报错）、auth_ui 之前（401 覆写 api 需在其后生效）
    i = {k: html.index(k) for k in ("v2_ui.js?v=11", "v2_members.js?v=4",
                                    "v2_invite.js?v=5", "auth_ui.js?v=28")}
    assert i["v2_ui.js?v=11"] < i["v2_members.js?v=4"] < i["v2_invite.js?v=5"] \
        < i["auth_ui.js?v=28"], "W5 屏加载序应为 v2_ui → members → invite → auth_ui"
    # SW：CACHE 随资源版本联动 + ASSETS 与 index 全部版本化引用逐字同步（W2 评审口径）
    sw = _read("geohazard-sw.js")
    assert re.search(r"const CACHE = 'geohazard-v\d+'", sw), "CACHE 随资源版本联动 bump（版本号不锁字面，逐字对账在下方）"
    refs = re.findall(r'(?:src|href)="(/static/[^"]+\?v=\d+)"', html)
    assert refs
    for ref in refs:
        assert f"'{ref}'" in sw, f"SW ASSETS 与 index 引用不同步：{ref}"


# ====== v2_ui 调度：invitations 真实现 + ⑨⑩委托 + force 红点 ======

def test_v2_ui_delegates_w5_screens_and_force_badge():
    v2 = _read("v2_ui.js")
    body = _fn_body(v2, "function renderRoute(route, main) {")
    # invitations 主界面级真实现（替换 W1 占位；仍走 MAIN_ROUTES 不进项目内正则）
    assert "window.__ghzV2Invite.renderInvitations(main); return; }" in body
    assert "if (window.__ghzV2Invite) { window.__ghzV2Invite.renderInvitations(main); return; }" in body
    assert "var MAIN_ROUTES = ['projects', 'invitations'];" in v2
    # invitations 分支先于占位兜底（不再落「将在后续版本开放」）
    assert body.index("renderInvitations(main)") < body.index("将在后续版本开放")
    # ⑨⑩项目内委托 + window guard
    assert "if (kind === 'members' && window.__ghzV2Members) { window.__ghzV2Members.renderMembers(main, pid); return; }" in body
    assert "if (kind === 'invite' && window.__ghzV2Invite) { window.__ghzV2Invite.renderInvite(main, pid); return; }" in body
    # refreshBadge(force)：force=true 绕过 5s 节流（接受/拒绝后立即刷）；回①顺带刷新
    rb = _fn_body(v2, "function refreshBadge(force) {")
    assert "if (!force && now - BADGE.at < 5000) return;" in rb
    rp = _fn_body(v2, "function renderProjects(main) {")
    assert "refreshBadge();" in rp


# ====== auth_ui：红点入口落位（导航项承载）======

def test_nav_badge_invitation_entry_placement():
    ui = _read("auth_ui.js")
    nav = _fn_body(ui, "function renderNav() {")
    # 「🔴 邀请通知」项：badge>0 才出现、data-r=invitations、计数内嵌、选中态跟随 ROUTE
    assert 'data-r="invitations"' in nav
    assert "🔴 邀请通知 <span class=\"nav-badge\">" in nav
    assert "badgeN > 0" in nav, "无待处理邀请时入口不得出现"
    assert "ROUTE === 'invitations'" in nav
    # 落位：inviteEntry 以 insertAdjacentHTML('beforebegin') 插在最后一个按钮
    # （navItems 终态末项=退出登录）之前——处理完 badge 清零入口自动消失
    assert "var inviteEntry = (badgeN > 0)" in nav
    assert "_btns[_btns.length - 1].insertAdjacentHTML('beforebegin', inviteEntry);" in nav
    # W1 的 profile 项 nav-badge 并存（profile 项旁计数徽章保留）
    # W5 评审 #7 收敛双落点：badge 计数只出现在「🔴 邀请通知」项
    assert 'it[0] === "profile"' not in nav and 'data-r="invitations"' in nav


# ====== ⑨ 成员管理：深结构 ======

def test_members_screen_deep_structure():
    mem = _read("v2_members.js")
    render = _fn_body(mem, "function renderMembers(main, pid) {")
    # 悬挂回调守卫（切屏后响应到达不渲染）
    assert "if (!$('memBox') || seq !== MEM.seq) return;" in render, "悬挂回调守卫（W5 评审 #11 修订：含请求代数 seq 校验）"
    # 非成员/软删项目 404 头部口径（不泄漏存在性）
    assert "无权访问该项目或项目不存在" in render
    # 门控实现：canManage 读 my_role（owner/admin 超集为登记取舍）
    gate = _fn_body(mem, "function canManage() {")
    assert "MEM.myRole === 'owner' || MEM.myRole === 'admin'" in gate
    draw = _fn_body(mem, "function draw() {")
    # 成员行：姓名(+账号名)+role_label+单位；自己行「（我）」标记
    assert "m.role_label || '成员'" in draw
    assert "(m.username ? ' <span class=\"mem-item__acct\">(" in draw
    assert "m.department || m.org || '—'" in draw
    assert '<span class="mem-item__self">（我）</span>' in draw
    # 待接受段（include_pending 的未过期邀请）
    assert "待接受（' + MEM.pending.length + '）" in draw
    assert 'class="mem-item__role mem-item__role--pending">待接受</span>' in draw
    # 非管理成员只读说明（§二权限矩阵前端半边）
    assert "仅项目创建者可邀请成员、移除成员" in draw
    # ＋邀请成员 → ⑩路由
    assert "go('p/' + MEM.pid + '/invite')" in draw
    # 移除确认完整文案（含姓名 + 即时生效）
    assert "将立即失去本项目的访问权（即时生效）。确定移除？" in draw
    # 移除按钮防重入 + 成功 toast + 失败恢复
    assert "if (b.disabled) return;" in draw and "b.disabled = true;" in draw
    assert "b.disabled = false;" in draw
    assert "toast('已移除（即时生效）')" in draw
    # 409/404 catch 逐条映射（owner 不可移出/不能移除自己；成员已不在）
    assert "'无法移除：创建者不可被移出，也不能移除自己'" in draw
    assert "'该成员已不在项目中'" in draw


# ====== ⑩ 邀请搜索：深结构 ======

def test_invite_screen_deep_structure():
    inv = _read("v2_invite.js")
    # 409 三码映射导出（与 minipapp 文案对齐的可测试锚点）
    assert "window.__ghzV2Invite = { renderInvite: renderInvite, renderInvitations: renderInvitations, INVITE_CODE_MSG: INVITE_CODE_MSG };" in inv
    render = _fn_body(inv, "function renderInvite(main, pid) {")
    # 进屏清理旧防抖 timer（重复进屏不残留悬挂 doSearch）
    assert "if (SRCH.timer) { clearTimeout(SRCH.timer); SRCH.timer = null; }" in render
    # 搜索框：定稿 L256 单字模糊提示 + maxlength
    assert "如输「张」出所有含张的" in render and 'maxlength="100"' in render
    # 部门下拉进屏取一次 + 失败明示（G2：部门是「选部门即见人」的入口，
    # 加载失败若静默，用户只看到空下拉，会重演「选了部门没反应」的错觉）
    assert "'/api/v2/users/departments?project_id=' + pid" in render
    assert "部门加载失败" in render and "invDeptMsg" in render, \
        "部门下拉加载失败应给出可见提示（不得静默）"
    # 防抖 320ms + 旧 timer 清理：输入框与部门切换共用统一防抖入口（G2 部门联动）
    inp = _fn_body(inv, "$('invQ').oninput = function () {")
    assert "SRCH.q = $('invQ').value.trim();" in inp
    assert "scheduleSearch();" in inp, "输入框应走统一防抖入口 scheduleSearch"
    sch = _fn_body(inv, "function scheduleSearch() {")
    assert "if (SRCH.timer) { clearTimeout(SRCH.timer); SRCH.timer = null; }" in sch, \
        "统一入口须先清旧 timer（防「输字后 320ms 内切部门」补发重复请求）"
    assert "setTimeout(function () { doSearch(); }, 320);" in sch, "防抖口径 320ms（≥300ms）"
    assert "if (!hasCriteria()) {" in sch, "双空条件不发请求（零条件全目录枚举不存在）"
    # 部门联动（G2）：onchange 绑定 + 走同一防抖入口 + 「全部成员」复位
    dep = _fn_body(inv, "$('invDept').onchange = function () {")
    assert "SRCH.dept = v;" in dep and "scheduleSearch();" in dep, \
        "部门切换应更新 SRCH.dept 并走统一防抖入口（不得直调 doSearch）"
    assert "doSearch();" not in dep, "部门切换不得绕开防抖直发请求"
    assert "v === INV_ALL" in dep, "应有「全部成员」快捷复位分支"
    assert "SRCH.dept = ''; SRCH.q = '';" in dep, "「全部成员」=清空部门+清空搜索词"
    assert "SRCH.seq++" in dep, "复位应作废在途响应（旧结果不得残留）"
    # 进屏默认态：显示可选部门/关键词的引导，不默认列全员（裁决明确不加）
    assert "GUIDE_TXT" in inv and "请选择具体部门，或输入姓名/账号关键词搜索" in inv, \
        "默认态/双空态应给可操作引导文案"
    assert '<option value="">全部部门（需输入关键词）</option>' in inv, \
        "「全部部门」选项须自明「需输入关键词」"
    assert '<option value="' + "' + INV_ALL + '" + '">全部成员（清除筛选）</option>' in inv, \
        "部门行应有「全部成员」快捷入口（哨兵值不进 department 参数）"
    do = _fn_body(inv, "function doSearch() {")
    # 双空不发（回引导文案，省共用搜索额度）；有 department 时 q 可为空
    assert "if (!hasCriteria()) {" in do
    assert "q.set('q', SRCH.q);" in do and "if (SRCH.dept) q.set('department', SRCH.dept);" in do, \
        "查询串应恒带 q（可为空）+ 有部门时带 department"
    # seq 过期响应丢弃：成功与失败两条路径都判（防抖后仍可能乱序）
    assert do.count("seq !== SRCH.seq") == 2
    # 邀请按钮防重入 + 成功本地置「待接受」不可重复邀请
    send = _fn_body(inv, "function drawResults(r) {")
    assert "if (b.disabled) return;" in send and "b.textContent = '邀请中…';" in send
    assert "b.textContent = '待接受'; b.disabled = true;" in send
    assert "b.disabled = false; b.textContent = '邀请';" in send
    # 429/404 错误分支（搜索面与邀请面文案分离）
    assert "'搜索过于频繁，请稍候重试'" in inv
    assert "'操作过于频繁，请稍候重试'" in inv
    # 通知屏：空态/加载失败重试/接受拒绝双按钮互斥禁用
    inot = _fn_body(inv, "function renderInvitations(main) {")
    assert "'/api/v2/invitations?status=pending'" in inot
    assert "暂无待处理的邀请。" in inot and "inotBack" in inot
    assert "inotRetry" in inv
    assert "acc.disabled = true; rej.disabled = true;" in inot
    assert "'该邀请已处理或已过期'" in inot
    assert "confirmBox('拒绝后对方 7 天内不可再次邀请您。确定拒绝？', '拒绝')" in inot, "应使用页面内确认框"
    assert "toast('已加入项目')" in inot


def test_members_invite_styles():
    css = _read("styles.css")
    for cls in (".mem-item{", ".mem-item__name{", ".mem-item__acct{", ".mem-item__dept{",
                ".mem-item__role{", ".mem-item__role--pending{", ".mem-item__self{",
                ".mem-remove{"):
        assert cls in css, f"styles.css 缺 {cls}"
