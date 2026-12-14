# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_web_capture_result_edit.py - W3 ⑤⑥⑦三屏结构测试（Playwright+真实后端）

与 12_tests/e2e/test_web_run_task.py（打桩全链，COMPLETED 后的渲染数据面）互补：
真实模型调用（约 1 分钟/需密钥）无法自动化——本文件验收口径=结构断言：
- ⑤屏：点位信息常显（capTitle/capPointBox）、上传区/标签输入/建议 chips/润色按钮在位
- ⑥屏：判别人条/标签条在位；修改按钮仅判别人本人可见（owner_uid===CURRENT.id），
  非判别人账号显示只读说明「仅判别人可修改」（前端隐藏+后端 403 双保险的前端半边）
- ⑦屏：非判别人路由守卫不可达（edit-denied 拒绝页）；判别人表单在位且
  无时间/判别人输入控件（静态 grep 表单字段）；保存按钮在位
- 机器码→中文映射表逐码覆盖 app_v2.py:628-632 的 11 个 code（静态断言）
- ⑦提交体键集断言：恒不含 owner_uid/created_at；tags 恒提交（[]即清空语义）、
  文本 6 槽恒提交、urgency 仅改动时提交（缺键=不改，与后端空语义同文）
- 全部新文件 grep 无「修改次数|修改历史」（定稿 UI 验收 L252/D13）

造数：HTTP 注册→默认管理员审批→建项目/建点/伪 hash 建任务（QUEUED，不经 run——
frontend 子进程无模型桩，渲染断言只依赖任务元数据与 record 出参，不依赖
professional_report 内容；⑥速览卡对空报告按默认骨架渲染即可）。
"""
from __future__ import annotations

import json
import re
import urllib.request
import uuid
from pathlib import Path

import pytest

pytest.importorskip("playwright")

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
ADMIN_USER, ADMIN_PASS = "admin", "Geohazard@2026"
USER_PASS = "W3-capture-pass#2026"

# app_v2.py:628-632 失败机器码全清单（11 个）
ALL_CODES = ["not_author", "frozen", "locked_field", "unknown_fields", "tags_invalid",
             "tags_limit", "tag_invalid", "tag_too_long", "urgency_invalid",
             "field_invalid", "field_too_long"]


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _http(server_url: str, method: str, path: str, token: str = "", payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _mk_user(server_url: str, tag: str) -> str:
    name = f"w3{tag}_" + uuid.uuid4().hex[:8]
    resp = _http(server_url, "POST", "/auth/register", payload={
        "username": name, "password": USER_PASS, "confirm_password": USER_PASS,
        "real_name": "W3测试" + tag.upper(), "department": "地灾所"})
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


def _login_ui(page, server_url: str, username: str, password: str, expect_hash: str) -> None:
    page.goto(server_url.rstrip("/") + "/login", wait_until="load", timeout=30000)
    page.wait_for_selector("#loginForm", state="visible", timeout=15000)
    page.fill("#loginUser", username)
    page.fill("#loginPass", password)
    page.click("#btnLogin")
    page.wait_for_function(f"location.hash === '{expect_hash}'", timeout=20000)


def _seed(server_url: str, tag: str) -> dict:
    """A 建项目+点位+伪 hash 任务（QUEUED）；B 经真实邀请链入项目（成员但非判别人
    ——非判别人守卫/只读说明的可测前提：非成员 GET 任务 404 根本到不了守卫页）。
    返回 {pid, ptid, task_id, name_a, name_b}。"""
    name_a = _mk_user(server_url, tag + "a")
    name_b = _mk_user(server_url, tag + "b")
    ids = _approve(server_url, [name_a, name_b])
    token = _login_token(server_url, name_a, USER_PASS)
    pid = _http(server_url, "POST", "/api/v2/projects", token=token,
                payload={"name": "W3三屏验证" + uuid.uuid4().hex[:5]})["project"]["id"]
    ptid = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=token,
                 payload={"lat": 28.45, "lng": 103.55, "note_name": "危岩坡脚"})["point"]["id"]
    t = _http(server_url, "POST", "/api/v2/analysis-tasks", token=token,
              payload={"image_hashes": ["w3e2synth-" + uuid.uuid4().hex[:12]],
                       "project_id": pid, "point_id": ptid, "tags": ["坡脚"]})
    # B 入项目：A 定向邀请 → B 接受（invite_routes.py:57/:101 全程真实端点）
    token_b = _login_token(server_url, name_b, USER_PASS)
    inv = _http(server_url, "POST", f"/api/v2/projects/{pid}/invitations", token=token,
                payload={"user_id": ids[name_b]})["invitation"]
    acc = _http(server_url, "POST", f"/api/v2/invitations/{inv['id']}/accept", token=token_b)
    assert acc.get("ok", True), f"B 接受邀请失败：{acc}"
    return {"pid": pid, "ptid": ptid, "task_id": t["task_id"],
            "name_a": name_a, "name_b": name_b, "token_a": token}


# ====== 静态断言：映射表/提交键集/修改痕迹 ======

def test_edit_code_map_covers_all_machine_codes():
    src = _read("v2_edit.js")
    m = re.search(r"var CODE_MSG = \{(.*?)\};", src, re.S)
    assert m, "v2_edit.js 应有 CODE_MSG 映射表"
    for code in ALL_CODES:
        assert f"{code}:" in m.group(1), f"机器码映射缺 {code}（app_v2.py:628-632 清单）"
    # HTTP 状态兜底：403/400 各有非映射文案路径
    assert "st === 403" in src and "st === 400" in src


def test_edit_submit_body_keyset_never_locked_fields():
    src = _read("v2_edit.js")
    # 提交体构造：tags 恒提交（[] 即清空语义）+ 文本 5 槽恒提交 + urgency 条件提交
    assert "tags: tags" in src, "tags 应恒提交（[] 即清空，与后端空语义同文）"
    for field in ("hazard:", "description:", "cause_summary:", "plan_summary:", "cost_digest:"):
        assert field in src, f"提交体缺文本槽 {field}"
    assert "if (u) body.urgency = u;" in src, "urgency 未改动时不得提交（缺键=不改，同文实现）"
    # 时间与判别人恒不提交（locked_field 400 兜底的前端半边）：锚定提交体构造段
    # （owner_uid/created_at 允许出现在文件头说明性注释里，提交代码中不得出现）
    submit = re.search(r"var body = \{.*?if \(u\) body\.urgency = u;", src, re.S)
    assert submit, "提交体构造段应存在"
    assert "owner_uid" not in submit.group(0), "⑦提交体不得含 owner_uid（locked_field）"
    assert "created_at" not in submit.group(0), "⑦提交体不得含 created_at（locked_field）"
    # 非判别人路由守卫：edit-denied 拒绝页 + 双保险文案
    assert "edit-denied" in src and "仅判别人可修改" in src


def test_no_revision_trace_words_in_w3_files():
    for name in ("v2_capture.js", "v2_result.js", "v2_edit.js"):
        text = _read(name)
        assert "修改次数" not in text and "修改历史" not in text, \
            f"{name} 出现修改痕迹字样（定稿 UI 验收 L252/D13）"
    # ⑦无时间/判别人输入控件：draw 表单段不渲染 input/textarea 绑定 created_at/owner
    src = _read("v2_edit.js")
    body = re.search(r"function draw\(pid, taskId, task\) \{.*?\n  \}", src, re.S)
    assert body, "draw 函数应存在"
    for forbidden in ("editCreatedAt", "editOwnerUid", 'id="editOwner"'):
        assert forbidden not in body.group(0), f"⑦表单出现时间/判别人输入控件：{forbidden}"


# ====== ⑤屏：点位常显 + 标签/润色/上传入口 ======

def test_capture_screen_structure(server_url, browser):
    seed = _seed(server_url, "cap")
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/capture/{seed['ptid']}",
                  wait_until="load", timeout=30000)
        # 点位信息常显（定稿⑤：判别结果自动挂该点位）
        page.wait_for_selector("#capPointBox", timeout=15000)
        page.wait_for_function(
            "document.getElementById('capPointBox') && document.getElementById('capPointBox').innerText.indexOf('危岩坡脚') >= 0",
            timeout=15000)
        assert "危岩坡脚" in page.inner_text("#capPointBox")
        # 上传区 / 标签输入+建议 / 润色按钮
        assert page.locator("#drop").count() == 1
        assert page.locator("#capTagInput").count() == 1 and page.locator("#capTagAdd").count() == 1
        assert page.locator("#capPolish").inner_text().strip().startswith("✨ 润色描述")
        # 建议标签来自 /records/options（A 无历史标签时为空属正常；输入框功能在位即可）
        assert page.locator("#capStart").count() == 1, "⑤主按钮「开始识别」在位"
    finally:
        page.close()


# ====== ⑥屏：判别人/标签条 + 修改按钮权限可见性 ======

def test_result_screen_meta_and_edit_visibility(server_url, browser):
    seed = _seed(server_url, "res")
    # A（判别人）视角
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/result/{seed['task_id']}",
                  wait_until="load", timeout=30000)
        # QUEUED 伪 hash 任务无报告：⑥渲染「报告尚未生成」占位（W3 评审：不渲染伪造 E1 速览）
        page.wait_for_selector(".res-pending", timeout=20000)
        page.wait_for_selector(".res-meta", timeout=15000)
        meta = page.inner_text(".res-meta")
        assert "W3测试" in meta, "⑥判别人条应显示判别人名（显示名=W3测试+注册段前缀）"
        # 20261127 用户反馈翻转：展示标签去「#」前缀（编辑输入框 chips 仍带 #，见下文断言）
        assert "坡脚" in meta, "⑥标签条应显示标签"
        assert "#坡脚" not in meta, "⑥展示标签不得带「#」前缀"
        # 20261213：无报告时没有内容可修改，判别人只看到主操作「重新识别」
        assert page.locator("#resEdit").count() == 0, "无报告时不显示「修改」（没有结果可改）"
        assert page.locator("#resRerun").count() == 0, "无报告时不重复显示「再次识别」"
        assert page.locator("#resRetryNow").count() == 1, "判别人本人应见「重新识别」"
        assert page.locator(".res-readonly-note").count() == 0, "判别人不应看到只读说明"
        assert page.locator(".res-pending").count() == 1, "空报告应显示占位卡（非伪造 E1 速览）"
        assert page.locator("[data-v3-recalc-card]").count() == 0, "无报告时不显示造价重算面板"
    finally:
        page.close()

    # B（非判别人）视角：无修改按钮，只读说明在位（定稿 L149 前端半边）
    page2 = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page2, server_url, seed["name_b"], USER_PASS, "#projects")
        page2.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/result/{seed['task_id']}",
                   wait_until="load", timeout=30000)
        page2.wait_for_selector(".res-meta", timeout=20000)
        assert page2.locator("#resEdit").count() == 0, "非判别人不得见「修改」按钮"
        # 20261213：非判别人既不能修改，也不能替他人重新识别；给出说明
        assert page2.locator("#resRetryNow").count() == 0, "非判别人不得替他人重新识别"
        page2.wait_for_selector(".res-readonly-note", timeout=10000)
        assert "仅识别人可重新识别" in page2.inner_text(".res-readonly-note")
    finally:
        page2.close()


# ====== ⑦屏：判别人可达表单在位；非判别人路由守卫不可达 ======

def test_edit_screen_guard_and_form(server_url, browser):
    seed = _seed(server_url, "edt")
    # B（非判别人）直达 #edit → 拒绝页（路由守卫不可达）
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_b"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/edit/{seed['task_id']}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".edit-denied", timeout=20000)
        assert "仅判别人可修改" in page.inner_text(".edit-denied"), "非判别人应被守卫拒绝"
        assert page.locator("#editSave").count() == 0, "拒绝页不得渲染保存按钮"
    finally:
        page.close()

    # A（判别人）：表单在位；时间/判别人只读展示（无输入控件）
    page2 = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page2, server_url, seed["name_a"], USER_PASS, "#projects")
        page2.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/edit/{seed['task_id']}",
                   wait_until="load", timeout=30000)
        page2.wait_for_selector("#editSave", timeout=20000)
        assert page2.locator("#editUrgency").count() == 1, "紧急等级下拉在位"
        assert page2.locator("#editHazard").count() == 1, "灾种输入在位"
        for fid in ("editDesc", "editCause", "editPlan", "editCost"):
            assert page2.locator(f"#{fid}").count() == 1, f"文本槽 {fid} 在位"
        # 时间与判别人为只读展示（pt-form__v span），无对应输入控件
        assert page2.locator("#editCreatedAt").count() == 0 and page2.locator("#editOwner").count() == 0
        assert "W3测试" in page2.inner_text("#editBox"), "判别人名只读展示（显示名前缀）"
        # 标签 chips 初值来自 record.tags
        # 20261127 用户反馈翻转：编辑页标签 chips 也去「#」前缀（用户要求"标签前面不要 #"）
        _chips = page2.inner_text("#editTags")
        assert "坡脚" in _chips, "标签 chips 应带初值"
        assert "#坡脚" not in _chips, "编辑页 chips 不得带「#」前缀"
    finally:
        page2.close()


# ====== W3 评审回归锁：SW 直通 API / ④条目跳⑥ / ⑤继续添加 ======

def test_sw_bypasses_api_poll_freshness(server_url, browser):
    """W3 评审 high 回归锁：SW 受控页面同 URL 二次 GET 必须取到新数据（API 直通）。
    做法：page1 打开页面触发 SW 注册并等 activated；page2（同 context=受控）对同一
    任务 URL 先 GET 一次，PATCH 改 urgency 后再 GET——若被缓存命中会返回旧值。"""
    seed = _seed(server_url, "sw")
    token = _login_token(server_url, seed["name_a"], USER_PASS)
    page1 = browser.new_page()
    try:
        page1.goto(server_url.rstrip("/") + "/login", wait_until="load")
        # 等 SW activated（注册于 load 事件；本页受控与否不重要，激活即可）
        page1.wait_for_function(
            "navigator.serviceWorker.getRegistration().then(r => !!(r && (r.active || r.installing)))",
            timeout=20000)
        page1.wait_for_timeout(1500)   # activate 收尾
        page2 = browser.new_page()
        page2.goto(server_url.rstrip("/") + f"/user/home#projects", wait_until="load")
        page2.evaluate("token => localStorage.setItem('ghz_token', token)", token)
        url = f"/api/v2/analysis-tasks/{seed['task_id']}"
        first = page2.evaluate(
            "u => fetch(u, {headers:{Authorization:'Bearer '+localStorage.getItem('ghz_token')}}).then(r=>r.json())", url)
        assert first["record"]["tags"] == ["坡脚"], first["record"]
        # 改数据后同 URL 二次 GET：API 直通则拿到新值（若缓存命中则旧值，断言失败）
        _http(server_url, "PATCH", f"/api/v2/analysis-tasks/{seed['task_id']}/record",
              token=token, payload={"tags": ["坡脚", "复核后"]})
        second = page2.evaluate(
            "u => fetch(u, {headers:{Authorization:'Bearer '+localStorage.getItem('ghz_token')}}).then(r=>r.json())", url)
        assert second["record"]["tags"] == ["坡脚", "复核后"],             f"同 URL 二次 GET 命中陈旧缓存（SW 未直通 API）：{second['record']['tags']}"
        page2.close()
    finally:
        page1.close()


def test_records_screen_item_click_opens_result(server_url, browser):
    """W3 评审 high 回归锁：④条目可点 → ⑥（判别人见修改按钮）——D2「可再改」闭环
    不能只有⑤自动跳转这一个入口。评审 W3#6 修订：非 COMPLETED 条目加状态标注（识别中/识别失败，
    「禁点或标注」取标注案）但全部可点——QUEUED 造数直接覆盖该交互边。"""
    seed = _seed(server_url, "clk")
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/records/{seed['ptid']}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector(".rec-item", timeout=20000)
        page.click(".rec-item")
        page.wait_for_function("location.hash.indexOf('/result/') > 0", timeout=10000)
        page.wait_for_selector(".res-meta", timeout=20000)
        # 20261213：该记录尚未识别（无报告），判别人看到的是「重新识别」而非「修改」
        assert page.locator("#resRetryNow").count() == 1, "判别人经④条目进⑥应见重新识别"
        assert page.locator("#resEdit").count() == 0, "无报告时不显示修改按钮"
    finally:
        page.close()


def test_capture_add_more_button_wired(server_url, browser):
    """W3 评审 medium 回归锁：⑤「＋继续添加」回调指向的 #file 在⑤ DOM 内（renderThumbs
    同 id 复用），有图态点击不抛错、大拖拽区随有图隐藏。"""
    seed = _seed(server_url, "add")
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        _login_ui(page, server_url, seed["name_a"], USER_PASS, "#projects")
        page.goto(server_url.rstrip("/") + f"/user/home#p/{seed['pid']}/capture/{seed['ptid']}",
                  wait_until="load", timeout=30000)
        page.wait_for_selector("#drop", timeout=15000)
        assert page.locator("#file").count() == 1, "⑤文件输入应复用 #file（renderThumbs 同源）"
        # 注入一张 ready 图（模拟 addImages 产物）后 renderThumbs → addMore 出现
        page.evaluate(
            "() => { const G = window.__ghz; G.state.images.push({b64:'a'.repeat(80), thumb:'',"
            " name:'x.jpg', status:'ready'}); G.renderThumbs(); }")
        page.wait_for_selector("#addMore", timeout=10000)
        page.click("#addMore")   # 修复前此处 #file 为 null 抛 TypeError
        assert page.evaluate("!!document.getElementById('file')"), "点击继续添加后 #file 仍在"
        assert page.locator("#drop").is_hidden(), "有图态大拖拽区应隐藏（与旧判别页一致）"
    finally:
        page.close()
