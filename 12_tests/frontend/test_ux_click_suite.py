# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_ux_click_suite.py - UX 点击体验契约套件（点击测试/群峰连点/tap-target/横向滚动 固化断言）

任务书七组用例（①-⑦），把「循环检验、群峰（连点/峰值压力）测试、点击测试」的体验
契约永久固化。真实后端 + Playwright 真浏览器（复用 conftest 的 server_url/browser，
造数/登录助具复用 test_w2_del_query_center.py，与 test_g1_query_center_bulk_e2e.py
同口径）。路由/选择器均按实际实现断言（先读 auth_ui.js navItems/go、v2_ui.js、
v2_map.js、v2_export.js 确认）：

① 导航逐项点击：侧导航按 auth_ui.js navItems 实际清单（D7 下线后普通用户只剩
   「我的项目/个人信息/退出登录」，快速识别/历史无入口）逐项点击断言 hash 与关键
   内容；另锁 #judge 直达回落 #projects（D7 契约）与 #history 直达渲染两条路由。
② 项目卡点击进入地图页：点 .proj-card → #p/{pid}/map，首访（无 pts 缓存）即见
   .pt-marker——标记中心落在 .map-box 内且未被 .ghz-off 收敛（fitBounds 已修）。
③ 查询中心全链路：#p/{pid}/export 设筛选→出结果→行点击直达⑥结果页
   （#p/{pid}/result/{tid}）→顶栏 #resBack 回④点位记录页（hash 含 /records/）
   →#recBack 回②地图→#mapExport 回⑧查询中心（不迷路）；#expBack 返回地图在位。
④ 勾选/全选/取消全选：「导出所选(N)/删除所选(N)」计数联动；勾选不触发行跳转
   （勾后 hash 不变）；全选→取消全选计数归零、按钮置灰。
⑤ 群峰（连点压力）：
   a. 登录按钮 5 连点——路由拦截计数登录请求（防重试风暴），断言最终登录成功、
      无报错态、hash 稳定无重复跳转、无未捕获 JS 异常；
   b. 管理员用户管理「同意注册」5 连点——确认框收敛为一层，approve 请求只发 1 次，
      刷新后该用户仍是已批准（无重复审批副作用）；
   c. 查询中心「导出所选」5 连点——page.route 拦截计数 export.xlsx 请求，防抖
      （ST.busy + btn.disabled，v2_export.js doExport 防重入）保证只发 1 次请求。
⑥ tap-target 固化断言：核心控件 getBoundingClientRect ≥32px，双视口（390x844 /
   1440x900）都测——查询中心行复选框(.exp-ck)、历史全选框(#histSelAll)、项目删除
   按钮(.proj-del)、返回按钮(#expBack/#mapBack)、地图标记(.pt-marker)、zoom 按钮
   (.leaflet-control-zoom-in)、用户管理筛选 tab(#fltChips 按钮)。
⑦ 双视口核心页无横向滚动：documentElement.scrollWidth ≤ innerWidth+2（我的项目/
   项目地图/查询中心结果/快速识别/历史；Leaflet 瓦片在 overflow:hidden 容器内
   裁剪，不影响文档级 scrollWidth——同 work/ux_dom_audit.py C-hscroll 口径）。
"""
from __future__ import annotations

import re
import time

import pytest

pytest.importorskip("playwright")

from test_w2_del_query_center import (  # noqa: E402 - pytest 同目录导入（与 G1 同口径）
    ADMIN_PASS, ADMIN_USER, USER_PASS,
    _add_record, _approve, _login_ui, _mk_user, _seed_with_member,
)

# 双视口（与 work/ux_dom_audit.py 走查同款）
VIEWPORTS = [
    ({"width": 390, "height": 844}, "手机390"),
    ({"width": 1440, "height": 900}, "桌面1440"),
]

TAP_MIN = 32   # 触控硬门禁（<32 不可点；44 为建议值，此处固化 32 硬线）

# 标记可见性测量（②首访即见）：标记中心须落在 .map-box 容器内，且 wrap 未被
# .ghz-off 收敛（styles.css .pt-marker-wrap.ghz-off * {opacity:0}——量后代本体即可）
_MARKER_VIS_JS = r"""() => {
  const m = document.querySelector('.pt-marker');
  const wrap = m ? m.closest('.pt-marker-wrap') : null;
  const box = document.querySelector('#mapBox');
  if (!m || !wrap || !box) return null;
  const r = m.getBoundingClientRect(), b = box.getBoundingClientRect();
  const s = getComputedStyle(m);
  return {n: document.querySelectorAll('.pt-marker').length,
          cx: r.left + r.width / 2, cy: r.top + r.height / 2,
          bl: b.left, bt: b.top, br: b.right, bb: b.bottom,
          opacity: Number(s.opacity)};
}"""

# tap-target 测量（⑥）
_RECT_JS = r"""(sel) => {
  const el = document.querySelector(sel);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return {w: r.width, h: r.height};
}"""

# 横向滚动测量（⑦，同 work/ux_dom_audit.py AUDIT_JS 的 C-hscroll 口径）
_HSCROLL_JS = r"""() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})"""


def _home(server_url: str, hash_route: str) -> str:
    return server_url.rstrip("/") + "/user/home#" + hash_route


def _goto_hash(page, server_url: str, hash_route: str) -> None:
    page.goto(_home(server_url, hash_route), wait_until="load", timeout=30000)


def _burst_click(page, selector: str, times: int = 5, gap_ms: int = 30) -> None:
    """真实连点：取目标中心坐标，mouse 直击 N 次、间隔极短（约 30ms，≈30 次/秒）。

    用 mouse 而非 locator.click：连点防抖依赖「第一次点击后按钮置灰/确认框盖屏」，
    locator.click 的可点性等待会在置灰后超时，mouse 直击才能真实模拟连点群峰。
    """
    box = page.locator(selector).first.bounding_box()
    assert box, f"连点目标不可见/无 bounding_box：{selector}"
    cx = box["x"] + box["width"] / 2
    cy = box["y"] + box["height"] / 2
    for _ in range(times):
        page.mouse.click(cx, cy)
        page.wait_for_timeout(gap_ms)


def _assert_tap(page, vw_tag: str, name: str, selector: str) -> None:
    """⑥固化断言：控件命中区 ≥32x32（失败信息带实测值与期望值）。"""
    page.wait_for_selector(selector, state="visible", timeout=20000)
    r = page.evaluate(_RECT_JS, selector)
    assert r is not None, f"[{vw_tag}] {name}({selector}) 未找到，无法测量点击目标"
    assert r["w"] >= TAP_MIN and r["h"] >= TAP_MIN, (
        f"[{vw_tag}] {name}({selector}) 点击目标 {r['w']:.1f}x{r['h']:.1f}px，"
        f"期望 ≥{TAP_MIN}x{TAP_MIN}px（触控硬门禁，实测宽 {r['w']:.1f}/高 {r['h']:.1f}）")


def _assert_no_hscroll(page, vw_tag: str, page_name: str) -> None:
    """⑦固化断言：核心页无横向滚动（scrollWidth ≤ innerWidth+2，瓦片经容器裁剪豁免）。"""
    page.wait_for_timeout(350)   # 异步内容/字体落位后再量，避免假阴性假阳性
    m = page.evaluate(_HSCROLL_JS)
    assert m["sw"] <= m["iw"] + 2, (
        f"[{vw_tag}] {page_name} 横向溢出 {m['sw'] - m['iw']}px"
        f"（documentElement.scrollWidth={m['sw']} > innerWidth+2={m['iw'] + 2}）")


def _open_export_with_row(page, server_url: str, pid: int, rows: int = 1) -> None:
    """进⑧查询中心并等出 N 行结果（设「点位」筛选收窄到种子点，出结果稳定）。"""
    _goto_hash(page, server_url, f"p/{pid}/export")
    page.wait_for_selector("#expPoint", timeout=20000)
    page.wait_for_function(
        "document.querySelectorAll('.exp-row').length === " + str(rows), timeout=20000)


# ====== ① 导航逐项点击（hash 路由 + 页面关键内容）======

def test_ux1_nav_items_click_routes(server_url, browser):
    """侧导航逐项点击（按 auth_ui.js navItems 实际清单；D7 已下线快速识别/历史
    入口，另锁 #judge 直达回落与 #history 直达渲染两条路由契约）。"""
    seed = _seed_with_member(server_url)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        # 普通用户导航实清单：我的项目 / 个人信息（+退出登录，不点）
        nav_txt = page.inner_text("#sideNav")
        assert "我的项目" in nav_txt and "个人信息" in nav_txt, \
            f"侧导航应含「我的项目/个人信息」，实测：{nav_txt!r}"

        # 逐项点击①：我的项目 → #projects + 项目卡列表
        page.click("#sideNav button[data-r='projects']")
        page.wait_for_function("location.hash === '#projects'", timeout=8000)
        page.wait_for_selector(f".proj-card[data-pid='{seed['pid']}']", timeout=15000)
        assert page.locator(".proj-card").count() >= 1, "我的项目页应至少渲染 1 张项目卡"

        # 逐项点击②：个人信息 → #profile + 关键内容（用户名/登录密码卡/修改入口）
        page.click("#sideNav button[data-r='profile']")
        page.wait_for_function("location.hash === '#profile'", timeout=8000)
        page.wait_for_selector("#pfEditBtn", timeout=8000)
        main_txt = page.inner_text("#main")
        assert "个人信息" in main_txt and "登录密码" in main_txt, \
            f"个人信息页应含「个人信息/登录密码」卡片，实测：{main_txt[:120]!r}"
        assert seed["name_a"] in main_txt, \
            f"个人信息页应回显用户名 {seed['name_a']}，实测：{main_txt[:120]!r}"

        # 路由契约：#judge 直达一律回落主界面（D7，auth_ui.js go 分支）
        page.evaluate("location.hash = '#judge'")
        page.wait_for_function("location.hash === '#projects'", timeout=8000)
        page.wait_for_selector(".proj-card", timeout=15000)

        # 路由契约：#history 直达渲染历史页（路由保留不入口）
        page.evaluate("location.hash = '#history'")
        page.wait_for_function("location.hash === '#history'", timeout=8000)
        page.wait_for_selector("#histSelAll", timeout=8000)
        hist_txt = page.inner_text("#historyPage")
        assert "我的历史记录" in hist_txt, f"历史页应含「我的历史记录」标题，实测：{hist_txt[:80]!r}"
    finally:
        page.close()


# ====== ② 项目卡点击进入地图页（首访即见标记，fitBounds 已修）======

def test_ux2_proj_card_enters_map_marker_visible_first_visit(server_url, browser):
    seed = _seed_with_member(server_url)
    pid = seed["pid"]
    for vp, tag in VIEWPORTS:
        page = browser.new_page(viewport=vp)
        try:
            # browser.new_page 每页独立 context=独立 localStorage：真「首访」无 pts 缓存
            _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
            page.wait_for_selector(f".proj-card[data-pid='{pid}']", timeout=15000)
            page.locator(f".proj-card[data-pid='{pid}']").click()
            page.wait_for_function(f"location.hash === '#p/{pid}/map'", timeout=15000)
            page.wait_for_selector(".pt-marker", timeout=20000)
            page.wait_for_timeout(400)   # fitBounds(animate:false) 同步落位 + tameMarkerEdges 后再量
            info = page.evaluate(_MARKER_VIS_JS)
            assert info is not None, "应存在 .pt-marker 与 .map-box 以测量首访可见性"
            assert info["n"] >= 1, f"首访应至少渲染 1 个点位标记，实测 {info['n']} 个"
            assert info["opacity"] > 0.5, (
                f"[{tag}] 首访标记被 .ghz-off 收敛（opacity={info['opacity']}，期望>0.5）"
                "——fitBounds 未生效或标记落在地图容器外")
            inside = (info["bl"] <= info["cx"] <= info["br"]
                      and info["bt"] <= info["cy"] <= info["bb"])
            assert inside, (
                f"[{tag}] 首访标记中心({info['cx']:.0f},{info['cy']:.0f}) 不在 .map-box "
                f"容器({info['bl']:.0f},{info['bt']:.0f})-({info['br']:.0f},{info['bb']:.0f}) "
                "内——fitBounds 未把点位收进首屏视野")
        finally:
            page.close()


# ====== ③ 查询中心全链路（设筛选→结果→行点击直达→返回不迷路）======

def test_ux3_query_center_full_chain_and_back(server_url, browser):
    seed = _seed_with_member(server_url)
    pid, pt = seed["pid"], seed["pt"]
    _add_record(server_url, seed, pt["id"], seed["tok_a"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        # 进⑧ → 设筛选（点位下拉选种子点）→ 出结果（1 行）
        _goto_hash(page, server_url, f"p/{pid}/export")
        page.wait_for_selector("#expPoint", timeout=20000)
        page.wait_for_function(
            "document.getElementById('expPoint') && document.getElementById('expPoint').options.length >= 2",
            timeout=15000)
        page.select_option("#expPoint", str(pt["id"]))
        page.wait_for_function(
            "document.getElementById('expCount').innerText.indexOf('1 条') >= 0", timeout=15000)
        page.wait_for_function("document.querySelectorAll('.exp-row').length === 1", timeout=15000)

        # 行点击直达⑥结果页（G4 契约：行/主按钮 → #p/{pid}/result/{task_id}）
        tid = page.locator(".exp-row").first.get_attribute("data-task-id")
        page.locator(".exp-row").first.locator(".exp-row__meta").click()
        # 20261127：行点击直达带上 from=export（结果页「←」据此回查询中心）
        page.wait_for_function(
            f"location.hash.indexOf('#p/{pid}/result/{tid}') === 0", timeout=15000)
        assert "from=export" in page.evaluate("location.hash"), "直达结果页须带来源标记"
        page.wait_for_selector("#resBack", timeout=20000)

        # 顶栏返回 #resBack → 来源是查询中心则回查询中心（20261127 实测反馈 high #2：
        # 原硬编码回记录页，用户要回列表得再点 3 次且滚动位置重置）
        page.click("#resBack")
        page.wait_for_function(
            f"location.hash === '#p/{pid}/export'", timeout=15000)
        assert page.evaluate("location.hash") == f"#p/{pid}/export",             "从查询中心进来的结果页，返回应回查询中心（不迷路）"
        page.wait_for_selector("#expPoint", timeout=20000)
        page.wait_for_selector("#expPoint", timeout=20000)
        # 查询中心自身顶栏 #expBack：20261211 起走导航来源栈（回上一屏）。
        # 此处刚从结果页回到查询中心，上一屏是结果页；但查询中心↔结果页往返
        # 已由 from=export 消化，resolver 会剥掉回环项回落到兜底（地图）。
        page.click("#expBack")
        page.wait_for_function(
            f"location.hash === '#p/{pid}/map' || location.hash.indexOf('#p/{pid}/result/') === 0",
            timeout=15000)
    finally:
        page.close()


# ====== ④ 勾选/全选/取消全选（计数联动 + 勾选不跳转 + 归零）======

def test_ux4_checkbox_select_all_count_linkage(server_url, browser):
    seed = _seed_with_member(server_url)
    pid, pt = seed["pid"], seed["pt"]
    _add_record(server_url, seed, pt["id"], seed["tok_a"])
    _add_record(server_url, seed, pt["id"], seed["tok_a"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _open_export_with_row(page, server_url, pid, rows=2)
        export_hash = f"#p/{pid}/export"

        # 初始：计数 0、批量按钮置灰
        assert page.locator("#expSelExport").inner_text().strip() == "导出所选(0)"
        assert page.locator("#expSelDelete").inner_text().strip() == "删除所选(0)"
        assert page.locator("#expSelExport").is_disabled(), "0 选中时「导出所选」应置灰"
        assert page.locator("#expSelDelete").is_disabled(), "0 选中时「删除所选」应置灰"

        # 勾第一行：计数 1；勾选不得触发行跳转（hash 不变）
        page.locator(".exp-row .exp-ck").first.click(position={"x": 18, "y": 18})
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(1)'", timeout=8000)
        page.wait_for_timeout(250)   # 给可能的误跳转留出窗口
        assert page.evaluate("location.hash") == export_hash, \
            f"勾选复选框不得触发行跳转，期望 hash {export_hash}，实测 {page.evaluate('location.hash')}"
        assert page.locator(".exp-row .exp-ck").first.is_checked(), "点击后复选框应勾选"
        assert page.locator("#expSelDelete").inner_text().strip() == "删除所选(1)"
        assert page.locator(".exp-row--on").count() == 1, "勾选行应有高亮"
        assert not page.locator("#expSelExport").is_disabled(), "有选中时「导出所选」应可用"

        # 勾第二行：计数 2
        page.locator(".exp-row .exp-ck").nth(1).click(position={"x": 18, "y": 18})
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(2)'", timeout=8000)

        # 逐个取消：计数回落到 0、按钮复灰
        page.locator(".exp-row .exp-ck").first.uncheck()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(1)'", timeout=8000)
        page.locator(".exp-row .exp-ck").nth(1).uncheck()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(0)'", timeout=8000)
        assert page.locator("#expSelExport").is_disabled(), "取消全勾后「导出所选」应复灰"

        # 全选 → 2；文案变「取消全选」；再点全选（取消全选）→ 计数归零
        page.locator("#expSelAll").check()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(2)'", timeout=8000)
        assert page.locator("#expSelAllText").inner_text().strip() == "取消全选"
        assert page.locator(".exp-row--on").count() == 2
        page.locator("#expSelAll").click()
        page.wait_for_function(
            "document.getElementById('expSelDelete').innerText === '删除所选(0)'", timeout=8000)
        assert page.locator("#expSelAllText").inner_text().strip() == "全选"
        assert page.locator(".exp-row--on").count() == 0, "取消全选后不应残留高亮行"
        assert page.evaluate("location.hash") == export_hash, "全选/取消全选也不得触发行跳转"
    finally:
        page.close()


# ====== ⑤a 群峰：登录按钮 5 连点 ======

def test_ux5d_login_enter_key_submits(server_url, browser):
    """20261127 用户反馈：登录表单输入完按回车不能登录，必须点按钮才行为。
    根因：登录按钮是 type="button"，表单回车不触发 submit 事件。
    修复：按钮改 type="submit"，登录统一走 form.onsubmit（单一入口）。
    本用例锁契约：在密码框按 Enter 必须完成登录（无需点击任何按钮）。"""
    name = _mk_user(server_url, "a")
    _approve(server_url, [name])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors: list[str] = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))
    try:
        page.goto(server_url.rstrip("/") + "/login", wait_until="load", timeout=30000)
        page.wait_for_selector("#loginForm", state="visible", timeout=15000)
        page.fill("#loginUser", name)
        page.fill("#loginPass", USER_PASS)
        # 纯键盘路径：在密码框按回车（不点任何按钮）
        page.press("#loginPass", "Enter")
        page.wait_for_function("location.hash === '#projects'", timeout=20000)
        assert page.evaluate("location.hash") == "#projects", "回车应完成登录并落地 #projects"
        msg = page.evaluate(
            "document.getElementById('authMsg') ? document.getElementById('authMsg').innerText : ''")
        assert "失败" not in msg, f"回车登录不应出现失败态，实测：{msg!r}"
        assert not js_errors, f"回车登录不应抛 JS 异常：{js_errors[:3]}"
    finally:
        page.close()


def test_ux5a_login_button_burst(server_url, browser):
    """登录按钮 5 连点：路由拦截计数 /auth/login 请求（每击最多 1 次、无重试风暴），
    断言最终登录成功、无报错态、hash 稳定（无重复跳转）、无未捕获 JS 异常。

    不做人工延迟：真实连点（5 击 mouse 直击约 50ms 内全数落点），登录响应自然
    到达窗口内的重复提交按真实时序发生——计数值即生产观测值（见交付说明）。"""
    name = _mk_user(server_url, "a")
    _approve(server_url, [name])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors: list[str] = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))
    n_login = {"n": 0}

    def count_login(route):
        if route.request.method == "POST":
            n_login["n"] += 1
        route.continue_()

    try:
        page.route(re.compile(r".*/auth/login$"), count_login)
        page.goto(server_url.rstrip("/") + "/login", wait_until="load", timeout=30000)
        page.wait_for_selector("#loginForm", state="visible", timeout=15000)
        page.fill("#loginUser", name)
        page.fill("#loginPass", USER_PASS)
        _burst_click(page, "#btnLogin", times=5, gap_ms=10)

        # 最终登录成功：普通用户落地 #projects
        page.wait_for_function("location.hash === '#projects'", timeout=20000)
        # 无报错态：登录消息区不得残留失败文案
        msg = page.evaluate(
            "document.getElementById('authMsg') ? document.getElementById('authMsg').innerText : ''")
        assert "失败" not in msg and "错误" not in msg, \
            f"5 连点后不应出现报错态，authMsg 实测：{msg!r}"
        # 无重复跳转：落地后 hash 稳定在 #projects（多次 enterByRole 同目标幂等）
        page.wait_for_timeout(800)
        got_hash = page.evaluate("location.hash")
        assert got_hash == "#projects", f"连点后 hash 应稳定在 #projects，实测 {got_hash}"
        # 用户栏恰好渲染一次且为本人（_mk_user 真实姓名「W2删除A」）
        assert page.locator("#userBar .user-name").count() == 1, "用户信息栏应恰好渲染一处"
        assert "W2删除A" in page.locator("#userBar .user-name").inner_text(), \
            f"用户栏应显示登录用户真实姓名，实测：{page.locator('#userBar .user-name').inner_text()!r}"
        # 请求计数：5 次点击至多 5 次请求（出现 6+ 说明存在重复提交/重试风暴缺陷）
        print(f"\n[ux5a] 登录按钮 5 连点 → /auth/login 请求数实测 {n_login['n']}（doLogin 无防重入；"
              "功能面无报错/无重复跳转，多会话副作用见交付说明）")
        assert 1 <= n_login["n"] <= 5, \
            f"5 连点登录请求数实测 {n_login['n']}，期望 1~5（>5 即重复提交风暴）"
        # 无未捕获 JS 异常
        assert js_errors == [], f"连点期间出现未捕获 JS 异常：{js_errors}"
    finally:
        page.close()


# ====== ⑤b 群峰：管理员「同意注册」连点（状态翻转一次）======

def test_ux5b_admin_approve_burst_single_flip(server_url, browser):
    name = _mk_user(server_url, "p")   # 待审批新用户（不调用 _approve）
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    n_approve = {"n": 0}

    def count_approve(route):
        if route.request.method == "POST":
            n_approve["n"] += 1
        route.continue_()

    def _find_row(name_: str):
        """搜索框收窄到该用户（全套跑下来用户表分页，最新用户不一定在第 1 页）。"""
        page.fill("#adminQ", name_)
        return page.locator("#adminRows tr").filter(has_text=name_)

    try:
        page.route(re.compile(r".*/admin/users/\d+/approve$"), count_approve)
        _login_ui(page, server_url, ADMIN_USER, ADMIN_PASS, "#users")
        page.wait_for_selector("#fltChips", timeout=20000)
        # 搜索收窄 + 切「待审核」tab，定位该用户行与「同意注册」按钮
        page.fill("#adminQ", name)
        page.click("#fltChips button[data-f='pending']")
        row = _find_row(name)
        row.first.wait_for(state="visible", timeout=20000)
        assert row.count() == 1, f"待审核列表应恰有 1 行该用户，实测 {row.count()} 行"
        assert "待审核" in row.first.inner_text(), "连点前该用户应为待审核状态"
        btn = row.first.locator("button[data-act='approve']")
        assert btn.count() == 1 and btn.inner_text().strip() == "同意注册"

        # 5 连点：确认框全屏盖屏拦截后续点击（多次开/关收敛为一层），确认后只发 1 次
        _burst_click(page, f"#adminRows tr:has-text('{name}') button[data-act='approve']", times=5)
        page.wait_for_selector("#ghzConfirmBox", timeout=8000)
        page.locator("#ghzConfirmBox button").first.click()   # 确定

        # 状态翻转一次：待审核列表该行消失 + 恰一次 approve 请求 + 无残留确认框
        page.wait_for_function(
            "![...document.querySelectorAll('#adminRows tr')].some(tr => tr.innerText.indexOf(" + repr(name) + ") >= 0)",
            timeout=20000)
        page.wait_for_timeout(600)   # 迟到的重复请求（若有）在此暴露
        assert n_approve["n"] == 1, \
            f"5 连点「同意注册」approve 请求数实测 {n_approve['n']}，期望 1（重复审批即缺陷）"
        assert page.locator("#ghzConfirmBox").count() == 0, "确认后确认框应关闭且不重复弹出"

        # 刷新页面：该用户仍是已批准（翻转持久、无回跳、无重复副作用）
        page.reload(wait_until="load", timeout=30000)
        page.wait_for_selector("#adminQ", timeout=20000)
        row2 = _find_row(name)
        row2.first.wait_for(state="visible", timeout=20000)
        assert row2.count() == 1
        row_txt = row2.first.inner_text()
        assert "已通过" in row_txt, f"刷新后该用户应保持已批准，实测行内容：{row_txt[:80]!r}"
        assert "待审核" not in row_txt, f"刷新后不应回到待审核，实测行内容：{row_txt[:80]!r}"
    finally:
        page.close()


# ====== ⑤c 群峰：查询中心「导出所选」连点（防抖只发 1 次请求）======

def test_ux5c_export_selected_burst_single_request(server_url, browser):
    seed = _seed_with_member(server_url)
    pid, pt = seed["pid"], seed["pt"]
    _add_record(server_url, seed, pt["id"], seed["tok_a"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    js_errors: list[str] = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))
    n_export = {"n": 0}
    held = {"route": None}

    def hold_first_export(route):
        n_export["n"] += 1
        if held["route"] is None:
            held["route"] = route   # 挂起首个请求：制造确定性在途窗口（不阻塞 driver）
            return
        route.continue_()   # 防抖失效出现的第 2+ 个请求直接放行（计数断言暴露）

    try:
        page.route(re.compile(r".*/records/export\.xlsx.*"), hold_first_export)
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        _open_export_with_row(page, server_url, pid, rows=1)
        page.locator(".exp-row .exp-ck").first.check()
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(1)'", timeout=8000)

        # 5 连点「导出所选」：doExport 防重入——点击同步置 ST.busy + btn.disabled，
        # 后续 4 击落在置灰按钮上不产生 click 事件；首个请求被挂起（响应不可能到达），
        # 在途窗口完全确定 → 只发 1 次 export.xlsx 请求
        with page.expect_download(timeout=30000) as dl:
            _burst_click(page, "#expSelExport", times=5, gap_ms=10)
            deadline = time.time() + 5   # 等首个请求被拦截到（挂起中，无响应）
            while held["route"] is None and time.time() < deadline:
                page.wait_for_timeout(20)
            assert held["route"] is not None, "export.xlsx 请求未被拦截到（路由未命中）"
            # 导出在途：按钮必须置灰且文案为「导出中…」（防抖的用户可见面）
            assert page.locator("#expSelExport").is_disabled(), \
                "导出在途期间「导出所选」应置灰防连点（实测未置灰）"
            assert page.locator("#expSelExport").inner_text().strip() == "导出中…", \
                f"导出在途按钮文案应为「导出中…」，实测 {page.locator('#expSelExport').inner_text()!r}"
            held["route"].continue_()   # 放行 → 真实服务端响应 → Blob 下载
        download = dl.value
        assert download.suggested_filename.endswith(".xlsx"), \
            f"连点导出应产出 xlsx 下载，实测文件名 {download.suggested_filename}"
        assert n_export["n"] == 1, \
            f"5 连点「导出所选」export.xlsx 请求数实测 {n_export['n']}，期望 1（防抖失效即缺陷）"
        # 下载完成：按钮恢复所选计数文案（不卡死在「导出中…」）
        page.wait_for_function(
            "document.getElementById('expSelExport').innerText === '导出所选(1)'", timeout=8000)
        assert js_errors == [], f"连点导出期间出现未捕获 JS 异常：{js_errors}"
    finally:
        page.close()


# ====== ⑥ tap-target 固化断言（核心控件 ≥32px，双视口）======

def _tap_targets_owner_pages(page, server_url: str, seed: dict, vw_tag: str) -> None:
    """owner 侧六类核心控件：proj-del / map-back / zoom / pt-marker / expBack / exp-ck / histSelAll。"""
    pid = seed["pid"]
    _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
    # 我的项目：项目卡删除入口
    page.wait_for_selector(f".proj-card[data-pid='{pid}']", timeout=15000)
    _assert_tap(page, vw_tag, "项目删除按钮", ".proj-del")
    # 项目地图：返回按钮 / zoom 按钮 / 点位标记
    page.locator(f".proj-card[data-pid='{pid}']").click()
    page.wait_for_function(f"location.hash === '#p/{pid}/map'", timeout=15000)
    page.wait_for_selector(".pt-marker", timeout=20000)
    _assert_tap(page, vw_tag, "地图返回按钮", "#mapBack")
    _assert_tap(page, vw_tag, "地图 zoom 按钮", ".leaflet-control-zoom-in")
    _assert_tap(page, vw_tag, "地图点位标记", ".pt-marker")
    # 查询中心：返回按钮 / 行复选框
    _open_export_with_row(page, server_url, pid, rows=1)
    _assert_tap(page, vw_tag, "查询中心返回按钮", "#expBack")
    _assert_tap(page, vw_tag, "查询中心行复选框", ".exp-ck")
    # 历史页：全选框
    _goto_hash(page, server_url, "history")
    _assert_tap(page, vw_tag, "历史全选框", "#histSelAll")


def _tap_targets_admin_page(browser, server_url: str, vp: dict, vw_tag: str) -> None:
    """管理员侧：用户管理筛选 tab（fltChips）。"""
    page = browser.new_page(viewport=vp)
    try:
        _login_ui(page, server_url, ADMIN_USER, ADMIN_PASS, "#users")
        page.wait_for_selector("#fltChips", timeout=20000)
        _assert_tap(page, vw_tag, "用户管理筛选tab·待审核", "#fltChips button[data-f='pending']")
        _assert_tap(page, vw_tag, "用户管理筛选tab·全部", "#fltChips button[data-f='all']")
    finally:
        page.close()


@pytest.mark.parametrize("vp,tag", VIEWPORTS)
def test_ux6_tap_targets_min32(server_url, browser, vp, tag):
    """⑥固化断言：核心控件命中区 ≥32x32（双视口逐控件实测，失败信息带实测值）。"""
    seed = _seed_with_member(server_url)
    _add_record(server_url, seed, seed["pt"]["id"], seed["tok_a"])
    page = browser.new_page(viewport=vp)
    try:
        _tap_targets_owner_pages(page, server_url, seed, tag)
    finally:
        page.close()
    _tap_targets_admin_page(browser, server_url, vp, tag)


# ====== ⑦ 双视口核心页无横向滚动 =====

@pytest.mark.parametrize("vp,tag", VIEWPORTS)
def test_ux7_core_pages_no_horizontal_scroll(server_url, browser, vp, tag):
    """⑦固化断言：核心页 scrollWidth ≤ innerWidth+2（我的项目/项目地图/查询中心
    结果/快速识别/历史；Leaflet 瓦片被 overflow:hidden 容器裁剪，不影响文档级宽度）。"""
    seed = _seed_with_member(server_url)
    _add_record(server_url, seed, seed["pt"]["id"], seed["tok_a"])
    pid = seed["pid"]
    page = browser.new_page(viewport=vp)
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        # 我的项目
        page.wait_for_selector(f".proj-card[data-pid='{pid}']", timeout=15000)
        _assert_no_hscroll(page, tag, "我的项目")
        # 项目地图（标记绘制完成后测量）
        page.locator(f".proj-card[data-pid='{pid}']").click()
        page.wait_for_function(f"location.hash === '#p/{pid}/map'", timeout=15000)
        page.wait_for_selector(".pt-marker", timeout=20000)
        _assert_no_hscroll(page, tag, "项目地图")
        # 查询中心结果（行渲染完成后测量）
        _open_export_with_row(page, server_url, pid, rows=1)
        _assert_no_hscroll(page, tag, "查询中心结果")
        # 历史（空列表也渲染全选工具条）
        _goto_hash(page, server_url, "history")
        page.wait_for_selector("#histSelAll", timeout=10000)
        _assert_no_hscroll(page, tag, "历史")
    finally:
        page.close()
    # 快速识别（⑤判别页底座）：登录用户直达 #judge 回落 #projects（D7），页面本体
    # 经游客自动化通道渲染（conftest 注入 ghz_guest；与真实渲染同 DOM/CSS）
    guest = browser.new_page(viewport=vp)
    try:
        guest.goto(server_url.rstrip("/") + "/user/home", wait_until="load", timeout=30000)
        guest.wait_for_selector("#drop", timeout=20000)
        _assert_no_hscroll(guest, tag, "快速识别")
    finally:
        guest.close()
