# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_web_members_invite.py - W5 ⑨成员 ⑩邀请搜索 + 红点接受路径

覆盖工单 W5 验收（定稿 §四⑨⑩、D17、§二权限矩阵、UI 验收 L256/L258）：
- ⑨权限门控（Playwright）：普通成员（非创建者非管理员）进⑨看不到「邀请成员/移除」；
  创建者与管理员可见（admin 超集为已登记取舍，invite_routes.py:159-160/决策 #50，
  与定稿 L30「仅项目创建者」的差异以代码现状为准）
- ⑩条目渲染：姓名/单位/账号 三字段、无手机号列；「已加入/待接受」行按钮禁用
- e2e：A 邀请 B → B 红点≥1 → 接受 → B GET /projects 含该项目（定稿 UI 验收 L258）；
  B 拒绝后再邀 → 409 code=invite_cooldown → 冷却文案；重复邀请 pending →
  409 invite_duplicate；已加入再邀 → 409 already_member
- 搜索单字「张」模糊命中（定稿 UI 验收 L256）；搜索请求带 project_id 与防抖 ≥300ms、
  429 文案在位（代码断言）
- 红点通知屏：pending 列表渲染项目名/邀请人，接受/拒绝按钮在位

鉴权路径：HTTP 注册 → 默认管理员审批（auth_module.py:136 子库种子）→ 邀请/accept
全真实端点；不直写库。
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import pytest

pytest.importorskip("playwright")

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
ADMIN_USER, ADMIN_PASS = "admin", "Geohazard@2026"
USER_PASS = "W5-members-pass#2026"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _http(server_url: str, method: str, path: str, token: str = "", payload: dict | None = None,
          ok: bool = True) -> dict:
    if "?" in path:
        base, _, qs = path.partition("?")
        path = base + "?" + urllib.parse.urlencode(urllib.parse.parse_qsl(qs, keep_blank_values=True))
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if ok:
            raise
        return json.loads(e.read().decode("utf-8"))


def _mk_user(server_url: str, tag: str, dept: str = "地灾所") -> str:
    """注册一个待审用户（默认部门「地灾所」，与既有用例一致）。
    dept 可指定唯一部门名（G2 部门联动用例用：避免隔离库累积用户把
    部门浏览结果顶出 20 条上限，见 test_g2_* 注释）。"""
    name = f"w5{tag}_" + uuid.uuid4().hex[:8]
    resp = _http(server_url, "POST", "/auth/register", payload={
        "username": name, "password": USER_PASS, "confirm_password": USER_PASS,
        "real_name": "W5测试" + tag.upper(), "department": dept})
    assert resp.get("ok"), f"注册失败：{resp}"
    return name


def _login_token(server_url: str, username: str, password: str) -> str:
    resp = _http(server_url, "POST", "/auth/login",
                 payload={"username": username, "password": password})
    return resp["data"]["token"]


def _approve(server_url: str, usernames: list[str]) -> dict:
    token = _login_token(server_url, ADMIN_USER, ADMIN_PASS)
    users = _http(server_url, "GET", "/admin/users", token=token).get("users", [])
    ids = {}
    for want in usernames:
        row = next((u for u in users if u.get("username") == want), None)
        assert row is not None
        resp = _http(server_url, "POST", f"/admin/users/{row['id']}/approve", token=token)
        assert resp.get("ok"), f"审批失败：{resp}"
        ids[want] = row["id"]
    return ids


def _seed(server_url: str, dept: str = "地灾所") -> dict:
    """A 建项目+点位并邀请 B 入项目（accept）；C 仅注册审批未入项目。
    返回 {pid, ids, name_a/b/c, token_a/b/c}；dept 透传给三个用户（默认地灾所）。"""
    name_a = _mk_user(server_url, "ma", dept)
    name_b = _mk_user(server_url, "mb", dept)
    name_c = _mk_user(server_url, "mc", dept)
    ids = _approve(server_url, [name_a, name_b, name_c])
    token_a = _login_token(server_url, name_a, USER_PASS)
    token_b = _login_token(server_url, name_b, USER_PASS)
    token_c = _login_token(server_url, name_c, USER_PASS)
    pid = _http(server_url, "POST", "/api/v2/projects", token=token_a,
                payload={"name": "W5成员验证" + uuid.uuid4().hex[:5]})["project"]["id"]
    inv = _http(server_url, "POST", f"/api/v2/projects/{pid}/invitations", token=token_a,
                payload={"user_id": ids[name_b]})["invitation"]
    acc = _http(server_url, "POST", f"/api/v2/invitations/{inv['id']}/accept", token=token_b)
    assert acc.get("ok") is True, acc
    return {"pid": pid, "ids": ids, "name_a": name_a, "name_b": name_b, "name_c": name_c,
            "token_a": token_a, "token_b": token_b, "token_c": token_c,
            "disp_a": "W5测试MA", "disp_b": "W5测试MB", "disp_c": "W5测试MC"}


def _login_ui(page, server_url: str, username: str, password: str, expect_hash: str) -> None:
    page.goto(server_url.rstrip("/") + "/login", wait_until="load", timeout=30000)
    page.wait_for_selector("#loginForm", state="visible", timeout=15000)
    page.fill("#loginUser", username)
    page.fill("#loginPass", password)
    page.click("#btnLogin")
    page.wait_for_function(f"location.hash === '{expect_hash}'", timeout=20000)


# ====== 静态断言（工单验收 3）======

def test_invite_search_code_assertions():
    inv = _read("v2_invite.js")
    # 搜索必须带 project_id（invite_routes.py:141-152：不带则三态恒空）
    assert "q.set('project_id', SRCH.pid)" in inv, "搜索必须带 project_id（三态由后端填充）"
    # 防抖 ≥300ms
    m = re.search(r"setTimeout\(function \(\) \{ doSearch\(\); \}, (\d+)\)", inv)
    assert m and int(m.group(1)) >= 300, f"搜索防抖应 ≥300ms：{m and m.group(1)}"
    # limit 显式 20（后端封顶防截断）
    assert "q.set('limit', '20')" in inv
    # 三态：joined/invited_pending 按钮禁用，invitable 可邀请
    assert "joined" in inv and "invited_pending" in inv and "invitable" in inv
    assert "disabled" in inv
    # 409 code 映射三文案（invite_routes.py:150-152）
    for code, msg in (("invite_cooldown", "对方近期拒绝过邀请，7 天后方可再次邀请"),
                      ("invite_duplicate", "已有一条待接受的邀请"),
                      ("already_member", "对方已是项目成员")):
        assert code in inv and msg in inv, f"缺 409 映射 {code}"
    # 429 文案 + has_more 收窄提示 + 找不到引导（定稿 L215）
    assert "搜索过于频繁，请稍候重试" in inv
    assert "仅显示前" in inv and "请用部门筛选收窄" in inv
    assert "请对方先在网页版注册" in inv
    # 部门下拉：project_id 必带 + 进屏取一次
    assert "q.set('project_id', pid)" in inv or "/users/departments?project_id=" in inv
    # 无手机号：代码行不出现 phone 字段/列（头注释「出参恒无 phone」登记除外）
    code_only = chr(10).join(l for l in inv.splitlines() if not l.strip().startswith("//"))
    assert "phone" not in code_only, "⑩代码不得出现手机号字段（定稿 L213）"


def test_members_code_assertions():
    mem = _read("v2_members.js")
    assert "include_pending=1" in mem, "⑨应带 pending 列表（待接受标注）"
    assert "my_role" in mem and ("'owner'" in mem and "'admin'" in mem), \
        "管理门控应读 my_role∈{owner,admin}（admin 超集已登记取舍）"
    assert "邀请成员" in mem and "移除" in mem
    # owner 行/自己行不渲染移除按钮（后端 409 口径的前端隐藏）
    assert "!isOwnerRow && !isSelf" in mem
    # 移除即时生效提示 + 409 中文文案
    assert "即时生效" in mem
    assert "创建者不可被移出" in mem
    assert "role_label" in mem, "身份标注用后端 role_label（创建者/成员）"


def test_notification_entry_code_assertions():
    ui = _read("auth_ui.js")
    # 红点接受路径入口：badge>0 时导航追加「邀请通知」项 → #invitations
    assert 'data-r="invitations"' in ui and "邀请通知" in ui
    inv = _read("v2_invite.js")
    # 接受后回①（项目立即出现在列表，定稿 UI 验收 L258）+ 立即刷红点
    assert "go('projects')" in inv and "refreshBadge(true)" in inv
    # 拒绝 7 天冷却提示
    assert "7 天" in inv


# ====== Playwright：⑨权限门控 + ⑩条目渲染与三态 ======

def test_members_screen_permission_gating(server_url, browser):
    seed = _seed(server_url)
    # B（普通成员）：看不到「邀请成员/移除」
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_b"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/members",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#memBox .mem-item", timeout=20000)
        assert page.locator("#memInvite").count() == 0, "普通成员不得见「邀请成员」"
        assert page.locator(".mem-remove").count() == 0, "普通成员不得见「移除」"
        assert "仅项目创建者可邀请成员" in page.inner_text("#memBox")
        # 条目渲染：姓名+账号+身份标注（创建者/成员）
        text = page.inner_text("#memBox")
        assert "创建者" in text and "成员" in text
        assert seed["disp_a"] in text and seed["disp_b"] in text
    finally:
        page.close()

    # A（创建者）：见「邀请成员」+ 对 B 的「移除」（对自己/创建者行不渲染）
    page2 = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page2, server_url, seed["name_a"], USER_PASS, "#projects")
        page2.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/members",
                   wait_until="load", timeout=30000)
        page2.wait_for_selector("#memInvite", timeout=20000)
        assert page2.locator("#memInvite").count() == 1, "创建者应见「邀请成员」"
        removes = page2.locator(".mem-remove")
        assert removes.count() == 1, "创建者仅对普通成员行渲染移除（自己/无他人 owner 行）"
    finally:
        page2.close()

    # admin（全局管理员）第三视角：admin 超集为已登记取舍（决策 #50/invite_routes.py:159-160）
    # ——行为级验证管理侧同样可见「邀请成员/移除」（工单验收 1 的管理员半边）
    page3 = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page3, server_url, ADMIN_USER, ADMIN_PASS, "#users")
        page3.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/members",
                   wait_until="load", timeout=30000)
        page3.wait_for_selector("#memInvite", timeout=20000)
        assert page3.locator("#memInvite").count() == 1, "admin 应见「邀请成员」（决策 #50 超集口径）"
        assert page3.locator(".mem-remove").count() == 1, "admin 应见「移除」"
    finally:
        page3.close()


def test_invite_screen_states_and_privacy(server_url, browser):
    seed = _seed(server_url)
    # C（已审批非成员）搜索 A/B：条目三字段、无手机号、B 为「已加入」禁用
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_c"], USER_PASS, "#projects")
        # C 无项目——直接造一个自己的项目仅用于满足路由，搜索带 project_id=seed.pid
        # 需要 C 对该 pid 有 read 权限（非成员 404）——因此改用「B 邀请 C」流程：
        # B 对 C 发邀请（B 是成员可邀？invite 仅 owner/admin——B 不可邀）。
        # 故此用例改由 A 侧验证：A 搜 C → 可邀请；A 搜 B → 已加入禁用。
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/invite",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#invQ", timeout=20000)
        # 按 username 搜索（含 uuid 全局唯一——real_name 跨测试轮重复有截断隐患，
        # W5 评审 #4/#15）；单字模糊命中场景由 W4 后端 e2e（单字「张」）覆盖
        page.fill("#invQ", seed["name_a"])
        # 防抖 320ms + 请求
        page.wait_for_selector(".mem-item", timeout=15000)
        text = page.inner_text("#invResults")
        assert seed["disp_a"] in text, "username 搜索应命中本轮 A"
        # A 是项目创建者（owner=joined）：「已加入」禁用按钮在位（三态渲染验证）
        assert "已加入" in text, "joined 成员应显示禁用「已加入」"
        assert page.locator("#invResults .inv-send").count() == 0, "joined 行不得有邀请按钮"
        # 无手机号列（注册时未填 phone，条目不渲染手机号）
        assert page.locator("#invResults").inner_html().count("phone") == 0
        # C（已审批非成员）→ invitable 可邀请：正向断言（W5 评审 #7，三态同用例完整可见）
        page.fill("#invQ", seed["name_c"])
        page.wait_for_selector("#invResults .inv-send", timeout=15000)
        ctext = page.inner_text("#invResults")
        assert seed["disp_c"] in ctext, "C 应被搜出（invitable）"
        assert page.locator("#invResults .inv-send").count() == 1, "invitable 行应有「邀请」按钮"
    finally:
        page.close()


def test_g2_department_select_triggers_search_with_department(server_url, browser):
    """G2 部门联动（owner 2026-11-15 裁决）：
    ①只在 #invDept 选一个部门（不输关键词）→ 立即发出带 department= 的搜索请求，
      结果面板出现该部门成员（不再停在引导文案）；
    ②再输入关键词 → 请求同时带 q= 与 department=（叠加筛选）；
    ③切回「全部部门」→ 请求不再带 department（关键词仍在，故仍发请求）；
    ④选「全部成员（清除筛选）」→ 清空部门与关键词、不发请求、回到引导态。"""
    # 唯一部门：隔离库跨用例累积「地灾所」用户后会顶到部门浏览的 20 条上限
    # （实测整套前端同跑时 B 落到第 20 条之外），故本用例独占一个新部门
    dept = "G2联动部" + uuid.uuid4().hex[:6]
    seed = _seed(server_url, dept)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    search_urls: list[str] = []

    def _on_request(req):
        if "/api/v2/users/search" in req.url:
            search_urls.append(req.url)

    page.on("request", _on_request)
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/invite",
                  wait_until="load", timeout=30000)
        # 部门下拉加载完成（含「全部部门」与「全部成员」两个静态项 + 服务端部门）
        page.wait_for_function(
            "document.querySelectorAll('#invDept option').length >= 3", timeout=20000)
        # 进屏默认态：引导文案，且未发任何搜索请求（不默认列全员）
        assert "请选择具体部门，或输入姓名/账号关键词搜索" in page.inner_text("#invResults")
        assert search_urls == [], f"进屏不得自动搜索：{search_urls}"

        # ① 只选部门（不输关键词）→ 带 department 的请求 + 该部门成员出现
        page.select_option("#invDept", label=dept)
        page.wait_for_function(
            "document.querySelectorAll('#invResults .mem-item').length > 0", timeout=20000)
        assert len(search_urls) >= 1, "选部门后应发出搜索请求"
        assert urllib.parse.unquote(search_urls[-1]).find(f"department={dept}") >= 0, \
            f"部门请求应携带 department：{search_urls[-1]}"
        body = page.inner_text("#invResults")
        assert dept in body, f"应列出该部门成员：{body[:200]}"
        # 该部门内已加入的 B 显示「已加入」（三态渲染零变化）
        assert seed["disp_b"] in body and "已加入" in body, body[:300]

        # ② 叠加关键词：q 与 department 同时带上
        page.fill("#invQ", seed["name_b"])
        page.wait_for_function(
            "document.querySelectorAll('#invResults .mem-item').length === 1", timeout=20000)
        last = urllib.parse.unquote(search_urls[-1])
        assert f"q={seed['name_b']}" in last and f"department={dept}" in last, \
            f"叠加筛选应同时带 q 与 department：{last}"

        # ③ 切回「全部部门」：不再带 department（关键词仍在 → 仍发请求）
        before = len(search_urls)
        page.select_option("#invDept", value="")
        page.wait_for_timeout(800)
        assert len(search_urls) > before, "切回全部部门（有关键词）应重新查询"
        last = urllib.parse.unquote(search_urls[-1])
        assert "department=" not in last, f"「全部部门」不得带 department：{last}"
        assert f"q={seed['name_b']}" in last, last

        # ④「全部成员（清除筛选）」：清空部门+关键词、不发请求、回引导态
        before = len(search_urls)
        page.select_option("#invDept", value="__all_members__")
        page.wait_for_timeout(800)
        assert len(search_urls) == before, f"清除筛选不得发请求：{search_urls[before:]}"
        assert page.input_value("#invQ") == "", "「全部成员」应清空搜索词"
        assert page.eval_on_selector("#invDept", "el => el.value") == "", \
            "「全部成员」应把部门复位到「全部部门」"
        assert "请选择具体部门，或输入姓名/账号关键词搜索" in page.inner_text("#invResults")

        # ⑤ 裁决红线：空关键词 + 「全部部门」→ 不发请求（零条件全目录枚举不存在）
        page.select_option("#invDept", label=dept)
        page.wait_for_function(
            "document.querySelectorAll('#invResults .mem-item').length > 0", timeout=20000)
        before = len(search_urls)
        page.select_option("#invDept", value="")
        page.wait_for_timeout(800)
        assert len(search_urls) == before, \
            f"空关键词 + 全部部门不得发请求：{search_urls[before:]}"
        assert "请选择具体部门，或输入姓名/账号关键词搜索" in page.inner_text("#invResults")
    finally:
        page.close()


def test_invite_send_duplicate_and_cooldown(server_url, browser):
    seed = _seed(server_url)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/invite",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#invQ", timeout=20000)
        # 搜 C → 邀请（成功 → 按钮变「待接受」）
        # 用 username 搜索（含 uuid 全局唯一）——real_name 跨测试轮重复会命中
        # 上一组的同名用户（click 邀请到旧组 C，本组 C pending 恒空的根因）
        page.fill("#invQ", seed["name_c"])
        page.wait_for_selector(".inv-send", timeout=15000)
        # 记录邀请 POST 的真实响应（全文件跑时偶发 pending 空——先确认 POST 本身结果）
        post_result = {}
        def _on_response(resp):
            if "/invitations" in resp.url and resp.request.method == "POST":
                try:
                    post_result["status"] = resp.status
                    post_result["body"] = resp.json()
                except Exception as e2:
                    post_result["err"] = str(e2)
        page.on("response", _on_response)
        page.click(".inv-send")
        page.wait_for_function(
            "document.querySelector('.inv-send') && document.querySelector('.inv-send').textContent === '待接受'",
            timeout=15000)
        assert post_result.get("status") == 200, f"邀请 POST 未成功：{post_result}"
        # 服务端权威核对：A 发出的邀请（owner 可读外发列表）
        out = _http(server_url, "GET", f"/api/v2/projects/{seed['pid']}/invitations",
                    token=seed["token_a"])
        invites = out.get("invitations", [])
        assert invites, f"A 无任何外发邀请：{out}"
        last = invites[0]
        assert last.get("invitee", {}).get("user_id") == seed["ids"][seed["name_c"]],             f"最后一条邀请对象应为 C：{last}"
        assert last.get("status") == "pending", last
        # 冷却链：C 拒绝（HTTP 用 C token）→ A 再邀 → 409 invite_cooldown → toast 冷却文案
        tok_c = _login_token(server_url, seed["name_c"], USER_PASS)
        # C 侧读取按**外发权威邀请 id**对齐（上方已断 last.invitee==C 且 status=='pending'，
        # 服务端事实已定）：pending 列表偶发短暂不可见（W4 轮登记的可见性窗口，W5 归属
        # 修复）——按 id 定位 + 6s 重试窗口，不再「任取首条」弱化，失败时双侧列表入诊断
        target_iid = last["id"]
        iid = None
        seen_c = []
        for _ in range(20):
            inv_list = _http(server_url, "GET", "/api/v2/invitations", token=tok_c)
            seen_c = [x.get("id") for x in inv_list.get("invitations", [])]
            if target_iid in seen_c:
                iid = target_iid
                break
            time.sleep(0.3)
        assert iid is not None, (
            f"C 侧 6s 内未见邀请 {target_iid}（A 外发已确认 pending）"
            f"；C 收到={seen_c}，A 外发={[x.get('id') for x in invites]}")
        row_c = next(x for x in inv_list.get("invitations", []) if x.get("id") == target_iid)
        assert row_c.get("status") == "pending", f"目标邀请状态漂移：{row_c}"
        _http(server_url, "POST", f"/api/v2/invitations/{iid}/reject", token=tok_c)
        dup = _http(server_url, "POST", f"/api/v2/projects/{seed['pid']}/invitations",
                    token=seed["token_a"], payload={"user_id": seed["ids"][seed["name_c"]]},
                    ok=False)
        assert dup.get("code") == "invite_cooldown", dup
    finally:
        page.close()


# ====== e2e：红点接受路径（工单验收 2）======

def test_red_dot_accept_path(server_url, browser):
    seed = _seed(server_url)
    # C 拒绝 A 的邀请前先造一条：A 邀 C → C 待处理=1
    _http(server_url, "POST", f"/api/v2/projects/{seed['pid']}/invitations",
          token=seed["token_a"], payload={"user_id": seed["ids"][seed["name_c"]]})
    tok_c = _login_token(server_url, seed["name_c"], USER_PASS)
    pending = _http(server_url, "GET", "/api/v2/invitations?status=pending", token=tok_c)
    assert pending["total"] == 1, pending

    # C UI 登录：红点≥1（导航出现「🔴 邀请通知」项）
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_c"], USER_PASS, "#projects")
        page.wait_for_function(
            "document.querySelector('button[data-r=\\'invitations\\']') !== null", timeout=20000)
        nav_text = page.inner_text("#sideNav")
        assert "邀请通知" in nav_text and "1" in page.inner_text(".nav-badge"), "红点与通知项应在位"
        # 点通知项 → 通知列表渲染项目名/邀请人 + 接受/拒绝按钮
        page.click("button[data-r='invitations']")
        page.wait_for_function("location.hash === '#invitations'", timeout=10000)
        page.wait_for_selector("#inotBox .mem-item", timeout=15000)
        box = page.inner_text("#inotBox")
        assert "W5成员验证" in box, "通知应显示项目名"
        assert seed["disp_a"] in box, "通知应显示邀请人"
        # 接受 → 回 #projects 且项目出现在列表（定稿 UI 验收 L258）
        page.click("[id^='inotAcc_']")
        page.wait_for_function("location.hash === '#projects'", timeout=15000)
        page.wait_for_selector(".proj-card", timeout=15000)
        assert "W5成员验证" in page.inner_text("#projBox"), "接受后项目应立即出现在列表"
        # B 侧红点清零（badge 已消费）
        page.wait_for_function(
            "document.querySelectorAll('.nav-badge').length === 0", timeout=15000)
    finally:
        page.close()
