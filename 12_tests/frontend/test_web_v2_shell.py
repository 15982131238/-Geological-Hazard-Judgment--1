# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_web_v2_shell.py - W1 导航骨架与主界面项目化（web 版）

覆盖工单 W1 验收（定稿①screen-main + §三导航树 + D7 下线快速识别）：
- 代码断言：登录落地 ROUTE 恒为 projects（普通用户）、#judge 不在导航项数组、
  v2 hash 路由树全部注册（#projects 与 #p/{pid}/… 十一条）
- 真实路径（HTTP 注册 → admin 审批 → UI 登录表单）：普通用户登录后
  location.hash='#projects'，项目卡容器/创建入口/空态引导在位；
  sidenav 不含「灾害判断」「我的历史记录」（D7/D3）
- 创建项目：POST /api/v2/projects 成功出卡（「N个点位 · M名成员」），同名 409 文案
- admin 登录仍落 #users（导航终态含「我的项目」，D7 对 admin 导航同样生效）
- 邀请红点：A 建项目邀请 B 后，B 登录主界面红点可见且数字=total（GET /invitations）

测试全程走真实接口：注册走 POST /auth/register（等价 UI 注册表单）、审批走
POST /admin/users/{id}/approve（等价管理后台「同意注册」按钮，账号为子进程
uvicorn 首启动 init_db 种下的默认管理员 admin/Geohazard@2026，auth_module.py:136），
不直写 users 库——frontend/conftest.py 的 uvicorn 子进程与 pytest 进程是两个
进程两份连接，进程内造号会落错库（12_tests/conftest.py 的 users_db 隔离另一库）。
游客通道（ghz_guest 注入 → judge）由既有 8 个前端测试覆盖，此处不重复。
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
import uuid
from pathlib import Path

import pytest

pytest.importorskip("playwright")

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
ADMIN_USER, ADMIN_PASS = "admin", "Geohazard@2026"   # auth_module.py:136 默认管理员
USER_PASS = "W1-shell-pass#2026"


# ====== HTTP helpers（全程真实端点）======

def _http(server_url: str, method: str, path: str, token: str = "", payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _register(server_url: str, tag: str) -> str:
    """POST /auth/register（等价 UI 注册表单，auth_ui.js doRegister 字段口径）。"""
    name = f"w1{tag}_" + uuid.uuid4().hex[:8]
    resp = _http(server_url, "POST", "/auth/register", payload={
        "username": name, "password": USER_PASS, "confirm_password": USER_PASS,
        "real_name": "W1测试" + tag.upper(), "department": "地灾所"})
    assert resp.get("ok"), f"注册失败：{resp}"
    return name


def _login_ui(page, server_url: str, username: str, password: str, expect_hash: str) -> None:
    """真实登录表单路径：/login 分支先于游客分支（auth_ui.js DOMContentLoaded），
    故 ghz_guest 注入不影响本流程。"""
    page.goto(server_url.rstrip("/") + "/login", wait_until="load", timeout=30000)
    page.wait_for_selector("#loginForm", state="visible", timeout=15000)
    page.fill("#loginUser", username)
    page.fill("#loginPass", password)
    page.click("#btnLogin")
    page.wait_for_function(f"location.hash === '{expect_hash}'", timeout=20000)


def _approve_via_admin(page, server_url: str, usernames: list[str]) -> dict:
    """UI 登录默认管理员 → 取其 token → 走真实审批端点放行待审用户；
    返回 {username: user_id}（供邀请 API 用 user_id 定向绑定）。"""
    _login_ui(page, server_url, ADMIN_USER, ADMIN_PASS, "#users")
    token = page.evaluate("localStorage.getItem('ghz_token')")
    assert token, "admin 登录后应持有 ghz_token"
    users = _http(server_url, "GET", "/admin/users", token=token).get("users", [])
    ids = {}
    for want in usernames:
        row = next((u for u in users if u.get("username") == want), None)
        assert row is not None, f"用户 {want} 不在管理列表"
        resp = _http(server_url, "POST", f"/admin/users/{row['id']}/approve", token=token)
        assert resp.get("ok"), f"审批失败：{resp}"
        ids[want] = row["id"]
    return ids


# ====== 代码断言（工单验收 2）======

def test_w1_code_assertions():
    ui = (STATIC / "auth_ui.js").read_text(encoding="utf-8")
    v2 = (STATIC / "v2_ui.js").read_text(encoding="utf-8")

    # 登录落地 ROUTE 恒为 projects（普通用户；admin 落 users；游客通道保留 judge）
    assert "isAdmin() ? 'users' : (CURRENT.role === 'guest' ? 'judge' : 'projects')" in ui, \
        "登录落地路由必须为：admin→users / 用户→projects（游客通道 judge 保留）"

    # #judge 不在导航项数组：截取 navItems 函数体判定
    m = re.search(r"function navItems\(\) \{.*?\n  \}", ui, re.S)
    assert m, "navItems 函数应存在"
    assert "灾害判断" not in m.group(0), "D7：导航项不得含「灾害判断」"
    assert "'judge'" not in m.group(0), "D7：导航项数组不得含 judge"
    assert "我的历史记录" not in m.group(0), "D3：导航项不得含「我的历史记录」"

    # v2 路由树全部注册（定稿§三导航树 + 工单 W1 hash 形态清单）
    for r in ("projects", "map", "point", "records/", "capture", "result/", "edit/",
              "export", "members", "invite", "invitations"):
        assert r in v2, f"v2 路由树缺少 {r}"
    # 红点数据源接线（GET /api/v2/invitations）
    assert "/api/v2/invitations?status=pending" in v2, "红点数据源应为待处理邀请接口"


# ====== 主界面落地与结构（工单验收 1）======

def test_user_lands_on_projects_shell(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        name = _register(server_url, "a")
        _approve_via_admin(page, server_url, [name])
        # 新开独立 page（新 context，localStorage 隔离）以普通用户登录
        page2 = browser.new_page(viewport={"width": 1440, "height": 900})
        try:
            _login_ui(page2, server_url, name, USER_PASS, "#projects")
            assert page2.evaluate("location.hash") == "#projects"

            # 项目卡容器 / 创建入口 / 空态引导（定稿①：空态→引导创建）
            page2.wait_for_selector("#projBox", timeout=15000)
            page2.wait_for_selector("#btnNewProj", timeout=15000)
            assert "还没有项目" in page2.inner_text("#projBox"), "空态应显示引导创建文案"

            # sidenav 文本：D7 下线「灾害判断」、D3 移出「我的历史记录」，新导航在位
            nav_text = page2.inner_text("#sideNav")
            assert "灾害判断" not in nav_text, "D7：sidenav 不得再出现「灾害判断」"
            assert "我的历史记录" not in nav_text, "D3：「我的历史记录」应移出导航"
            for label in ("我的项目", "个人信息", "退出登录"):
                assert label in nav_text, f"导航缺「{label}」"

            # D7 收口（评审 W1#14）：登录用户经旧书签 hash 直达 #judge 应被拦回主界面；
            # 拦回后主界面异步加载，等到空态/列表任一渲染完成再断言
            page2.evaluate("location.hash='#judge'")
            page2.wait_for_function("location.hash === '#projects'", timeout=10000)
            page2.wait_for_selector(".proj-empty, .proj-card", timeout=15000)
            assert "还没有项目" in page2.inner_text("#projBox") or \
                "我的项目" in page2.inner_text("#projBox"), "拦回后应渲染主界面"
        finally:
            page2.close()
    finally:
        page.close()


def test_create_project_flow(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        name = _register(server_url, "c")
        _approve_via_admin(page, server_url, [name])
        page2 = browser.new_page(viewport={"width": 1440, "height": 900})
        try:
            _login_ui(page2, server_url, name, USER_PASS, "#projects")
            page2.click("#btnNewProj")
            page2.wait_for_selector("#projForm", state="visible", timeout=10000)
            proj_name = "马边地质灾害调查" + uuid.uuid4().hex[:6]
            page2.fill("#projName", proj_name)
            page2.click("#projSave")
            page2.wait_for_selector(".proj-card", timeout=15000)
            card = page2.inner_text(".proj-card")
            assert proj_name in card, "项目卡应显示项目名"
            assert "0个点位 · 1名成员" in card, "项目卡应显示「N个点位 · M名成员」（定稿①）"

            # 同 owner 重名 → 409 → 可操作文案（project_routes.py:64）
            page2.click("#btnNewProj")
            page2.fill("#projName", proj_name)
            page2.click("#projSave")
            page2.wait_for_timeout(800)
            assert "已存在同名项目" in page2.inner_text("#projMsg"), "重名应提示换名称"

            # 项目卡可点：进入项目内路由（#p/{pid}/map，W1 骨架占位屏）
            page2.click(".proj-card")
            page2.wait_for_function("location.hash.indexOf('#p/') === 0", timeout=10000)
        finally:
            page2.close()
    finally:
        page.close()


# ====== admin 落地（工单验收 1）======

def test_admin_lands_on_users(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, ADMIN_USER, ADMIN_PASS, "#users")
        assert page.evaluate("location.hash") == "#users"
        nav_text = page.inner_text("#sideNav")
        assert "灾害判断" not in nav_text, "D7 对 admin 导航同样生效"
        for label in ("用户管理", "使用情况统计", "我的项目", "个人信息", "退出登录"):
            assert label in nav_text, f"admin 导航缺「{label}」"
    finally:
        page.close()


# ====== 邀请红点（工单验收 3）======

def test_invitation_badge_on_main(server_url, browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        name_a = _register(server_url, "pa")
        name_b = _register(server_url, "pb")
        ids = _approve_via_admin(page, server_url, [name_a, name_b])

        # A 登录 → 建 pending 邀请（A 建项目 + 定向邀请 B，invite_routes.py:57）
        page2 = browser.new_page(viewport={"width": 1440, "height": 900})
        try:
            _login_ui(page2, server_url, name_a, USER_PASS, "#projects")
            token_a = page2.evaluate("localStorage.getItem('ghz_token')")
            assert token_a, "A 登录后应持有 ghz_token"
            proj = _http(server_url, "POST", "/api/v2/projects", token=token_a,
                         payload={"name": "红点验证项目" + uuid.uuid4().hex[:6]})
            pid = proj["project"]["id"]
            inv = _http(server_url, "POST", f"/api/v2/projects/{pid}/invitations", token=token_a,
                        payload={"user_id": ids[name_b]})
            assert inv, "邀请应创建成功"
        finally:
            page2.close()

        # B 登录 → 主界面「个人信息」项旁红点可见且数字=1（GET /invitations total）
        page3 = browser.new_page(viewport={"width": 1440, "height": 900})
        try:
            _login_ui(page3, server_url, name_b, USER_PASS, "#projects")
            page3.wait_for_selector(".nav-badge", timeout=15000)
            badge = page3.inner_text(".nav-badge").strip()
            assert badge == "1", f"红点数字应为 1（total），实际 {badge!r}"
        finally:
            page3.close()
    finally:
        page.close()
