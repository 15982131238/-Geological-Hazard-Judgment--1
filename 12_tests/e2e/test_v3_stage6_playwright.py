# -*- coding: utf-8 -*-
"""12_tests/e2e/test_v3_stage6_playwright.py — Stage 6 结果页真实浏览器契约门禁

为什么必须入库（20261208 Stage 6 终审教训）：
  静态单测与前端正则断言验证的是「代码符合开发者脑中的假设」，而真实浏览器
  联调验证的是「前后端契约是否真的对得上」。本轮正是靠手工 Playwright 抓出两个
  单测全绿时依然存在的生产 Bug：
    ① GET /api/v2/analysis-tasks/{id}/annotations 返回 {task_id,version,items[]}，
       而前端写 r.annotations 且断 Array.isArray —— SVG 标注器在真实链路永不挂载；
    ② project_auth.current_user() 返回 {uid,role,name}，而复核人解析读
       real_name/username —— 红蓝留痕渲染成 "None"。
  不固化这两条，Stage 7 一旦改任务结构或用户信息字段，同类 Bug 会静默复发。

严格约束（本文件的验收底线）：
  - 启动真实生产入口 `13_backend/app.py`（`app:app`），顺带锁死「双入口挂载」
    （app.py 里 mount_v2 + mount_stage6 任一路径坏掉，本文件必红）；
  - 全部数据流走真实 HTTP 接口，**禁止**手工注入 DOM / 喂数组给 window 变量；
  - 断言的是页面 DOM 与后端契约的一致性，不是页面里写死的字面量。

运行（不依赖任何手工启动的本地服务）：
    pytest 12_tests/e2e/test_v3_stage6_playwright.py -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

pytest.importorskip("playwright")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

USER_PASS = "S6-pw-pass#2026"
ADMIN_USER, ADMIN_PASS = "admin", "Geohazard@2026"


# ============================ 隔离服务 ============================

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def s6_server():
    """真实生产入口 app:app（随机空闲端口）。

    环境隔离：users 库与审计库落到临时目录，令牌用测试密钥，零写现网数据。
    """
    tmp = Path(tempfile.mkdtemp(prefix="gea_s6pw_"))
    env = dict(os.environ)
    env["GEA_USERS_DB"] = str(tmp / "users.db")
    env["GEA_AUDIT_DB"] = str(tmp / "audit.sqlite")
    env["GEA_TOKEN_SECRET"] = "s6-playwright-" + uuid.uuid4().hex
    env["PYTHONIOENCODING"] = "utf-8"

    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app",
         "--app-dir", str(ROOT / "13_backend"),
         "--port", str(port), "--log-level", "warning"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                urllib.request.urlopen(url + "health", timeout=2)
                break
            except Exception:
                time.sleep(1)
        else:
            raise RuntimeError("Stage 6 测试服务未在 90s 内就绪")
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        shutil.rmtree(str(tmp), ignore_errors=True)


@pytest.fixture(scope="module")
def s6_browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        # serviceWorkers="block"：生产 SW 带 clients.claim（修真实用户混搭缓存），
        # 接管后请求走 SW 上下文，Playwright 的 response 监听/page.route 会失效。
        # 本文件断言的是页面 DOM 与接口契约，与 SW 缓存行为无关，统一禁用。
        browser = p.chromium.launch(channel="chrome", headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def s6_page(s6_browser):
    ctx = s6_browser.new_context(viewport={"width": 1440, "height": 900},
                                 service_workers="block")
    page = ctx.new_page()
    yield page
    page.close()
    ctx.close()


# ============================ HTTP helpers ============================

def _http(server_url: str, method: str, path: str, token: str = "",
          payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def _status(server_url: str, method: str, path: str, token: str = "",
            payload: dict | None = None) -> int:
    """只取状态码（用于 401/409 断言，不抛异常）。"""
    req = urllib.request.Request(
        server_url.rstrip("/") + path, method=method,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def _mk_user(server_url: str) -> tuple[str, str]:
    name = "s6pw_" + uuid.uuid4().hex[:8]
    resp = _http(server_url, "POST", "/auth/register", payload={
        "username": name, "password": USER_PASS, "confirm_password": USER_PASS,
        "real_name": "Stage6实机", "department": "地质调查所"})
    assert resp.get("ok"), f"注册失败：{resp}"
    return name, USER_PASS


def _login_token(server_url: str, username: str, password: str) -> str:
    resp = _http(server_url, "POST", "/auth/login",
                 payload={"username": username, "password": password})
    assert resp.get("ok"), f"登录失败：{resp}"
    return resp["data"]["token"]


def _approve(server_url: str, usernames: list[str]) -> dict:
    token = _login_token(server_url, ADMIN_USER, ADMIN_PASS)
    users = _http(server_url, "GET", "/admin/users", token=token).get("users", [])
    ids = {}
    for want in usernames:
        row = next((u for u in users if u.get("username") == want), None)
        assert row is not None, f"用户 {want} 不在管理列表"
        resp = _http(server_url, "POST", f"/admin/users/{row['id']}/approve", token=token)
        assert resp.get("ok"), f"审批失败：{resp}"
        ids[want] = row["id"]
    return ids


def _login_ui(page, server_url: str, username: str, password: str) -> None:
    page.goto(server_url.rstrip("/") + "/login", wait_until="load", timeout=30000)
    page.wait_for_selector("#loginForm", state="visible", timeout=15000)
    page.fill("#loginUser", username)
    page.fill("#loginPass", password)
    page.click("#btnLogin")
    page.wait_for_function("location.hash === '#projects'", timeout=25000)


def _fake_jpeg() -> bytes:
    """真实可解码 JPEG（前端 <img> 必须能拿到 naturalWidth，否则标注器不会挂载）。"""
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw
    import io
    img = Image.new("RGB", (640, 420), (196, 208, 200))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 640, 150], fill=(205, 224, 232))
    d.polygon([(0, 150), (400, 90), (640, 170), (640, 420), (0, 420)], fill=(150, 132, 108))
    d.rectangle([0, 370, 640, 420], fill=(30, 50, 46))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def _upload(server_url: str, token: str, fname: str, data: bytes) -> dict:
    boundary = "----s6pw" + uuid.uuid4().hex
    body = (
        ('--%s\r\nContent-Disposition: form-data; name="files"; filename="%s"\r\n'
         "Content-Type: image/jpeg\r\n\r\n" % (boundary, fname)).encode()
        + data + ("\r\n--%s--\r\n" % boundary).encode()
    )
    req = urllib.request.Request(
        server_url.rstrip("/") + "/api/v2/uploads", data=body, method="POST",
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


ANNOTATIONS = [
    {"bbox": [120, 110, 480, 360], "label": "后缘拉张裂缝", "severity": "critical"},
    {"bbox": [330, 210, 700, 520], "label": "坡面危岩体",   "severity": "high"},
]


def _seed_two_tasks(server_url: str) -> dict:
    """建两条记录：open（可重算可留痕）+ locked（状态锁 409）。

    全部经真实接口创建；仅「标注 / 完成态 / 锁定态」这类生产链路由判读流水线
    异步写入的字段，直接改任务 JSON（等价于流水线已跑完，仍由真实 GET 接口下发）。
    """
    name, password = _mk_user(server_url)
    _approve(server_url, [name])
    token = _login_token(server_url, name, password)

    pid = _http(server_url, "POST", "/api/v2/projects", token=token,
                payload={"name": "Stage6实机" + uuid.uuid4().hex[:4]})["project"]["id"]
    pt = _http(server_url, "POST", f"/api/v2/projects/{pid}/points", token=token,
               payload={"lat": 30.89125, "lng": 103.65245,
                        "note_name": "K42+300坡脚"})["point"]

    tasks = []
    for idx, (urgency, hazard) in enumerate([("E3", "崩塌危岩落石"), ("E2", "滑坡")]):
        up = _upload(server_url, token, f"s6pw_{idx}.jpg", _fake_jpeg())
        hashes = [x["image_hash"] for x in up.get("saved", [])]
        tid = _http(server_url, "POST", "/api/v2/analysis-tasks", token=token,
                    payload={"image_hashes": hashes, "project_id": pid,
                             "point_id": pt["id"]})["task_id"]
        _http(server_url, "PATCH", f"/api/v2/analysis-tasks/{tid}/record", token=token,
              payload={"urgency": urgency, "hazard": hazard, "tags": [hazard[:2]]})

        tf = ROOT / "17_运行数据" / "tasks" / f"{tid}.json"
        data = json.loads(tf.read_text(encoding="utf-8"))
        data["status"] = "COMPLETED"
        data["professional_report"] = {
            "emergency_screening": {"level": urgency},
            "risk_assessment": {"urgency_level": urgency},
            "hazard_type": {"primary": hazard},
            "summary": f"Stage 6 实机验证 {idx + 1}。",
            "normative_references": [{
                "standard_number": "GB/T 40112-2021",
                "standard_name": "地质灾害危险性评估规范"}],
            "annotations": {"version": "2.0.0", "items": ANNOTATIONS},
        }
        tf.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tasks.append(tid)

    # 第二条锁定（persist=True 必须 409）
    locked_path = ROOT / "17_运行数据" / "tasks" / f"{tasks[1]}.json"
    data = json.loads(locked_path.read_text(encoding="utf-8"))
    data["status"] = "locked"
    locked_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    return {"pid": pid, "token": token, "name": name, "password": password,
            "open": tasks[0], "locked": tasks[1]}


@pytest.fixture(scope="module")
def seeded(s6_server):
    """种子数据 + 自清理。

    e2e 不参与 conftest 的逐测清盘（长生命周期任务会被误删），因此本 fixture
    必须自行回收：删掉本次创建的任务 JSON，避免污染 17_运行数据。
    """
    data = _seed_two_tasks(s6_server)
    created = [data["open"], data["locked"]]
    try:
        yield data
    finally:
        for tid in created:
            for p in (ROOT / "17_运行数据" / "tasks" / f"{tid}.json",
                      ROOT / "17_运行数据" / "tasks" / f"{tid}.json.lock"):
                try:
                    p.unlink()
                except OSError:
                    pass


def _open_result_page(page, server_url: str, pid: int, tid: str) -> None:
    page.goto(server_url.rstrip("/") + f"/user/home#p/{pid}/result/{tid}",
              wait_until="load", timeout=30000)
    page.wait_for_selector("#resShell", timeout=25000)


# ============================ ① SVG 标注双向联动 ============================

def test_a1_svg_annotation_two_way_link(s6_server, s6_page, seeded):
    """真实契约驱动：GET /annotations → 前端 SVG 组数必须等于后端 items 长度。

    禁止手工注入 —— 断言的是「后端返回几条，页面就画出几个 <g>」。
    """
    pid, tid, token = seeded["pid"], seeded["open"], seeded["token"]

    # 后端契约基线（真实 GET）
    ann = _http(s6_server, "GET", f"/api/v2/analysis-tasks/{tid}/annotations", token=token)
    assert isinstance(ann.get("items"), list), f"annotations 契约变更，顶层应为 items[]：{list(ann)}"
    expected = len(ann["items"])
    assert expected >= 2, f"种子标注过少：{expected}"

    page = s6_page   # fixture：SW 已禁用，退出时随 context 一并关闭
    try:
        _login_ui(page, s6_server, seeded["name"], seeded["password"])
        _open_result_page(page, s6_server, pid, tid)

        # SVG 标注器必须由真实接口驱动挂载（曾经的 Bug：永不挂载）
        page.wait_for_selector(".v3-ann-group", timeout=25000)
        groups = page.evaluate("document.querySelectorAll('.v3-ann-group').length")
        assert groups == expected, (
            f"SVG 组数({groups}) 应等于后端 items 长度({expected})；"
            "不符说明前端未消费真实 /annotations 契约")

        # 隐藏 / 显示切换（真实按钮）
        page.click("[data-toggle-svg]")
        page.wait_for_timeout(250)
        assert page.evaluate(
            "document.querySelector('.v3-annotator-svg').style.display === 'none'"
        ), "点击「隐藏标注」后 SVG 层应 display:none"
        assert page.evaluate(
            "document.querySelector('[data-toggle-svg]').textContent.trim()"
        ) == "显示标注", "隐藏后按钮文案应切换为「显示标注」"

        page.click("[data-toggle-svg]")
        page.wait_for_timeout(250)
        assert page.evaluate(
            "document.querySelector('.v3-annotator-svg').style.display !== 'none'"
        ), "再次点击应恢复显示"

        # 点第 1 个病害框 → 对应证据卡 .is-linked-active
        evidence_count = page.evaluate("document.querySelectorAll('.v3-evidence-item').length")
        assert evidence_count == expected, (
            f"证据卡数({evidence_count}) 应与标注数({expected})一致")
        page.click(".v3-ann-group[data-ann-idx='0']")
        page.wait_for_timeout(350)
        assert page.evaluate(
            "document.querySelectorAll('.v3-evidence-item.is-linked-active').length"
        ) == 1, "点击病害框后应有且仅有 1 条证据高亮"
        assert page.evaluate(
            "document.querySelector('.v3-evidence-item.is-linked-active').dataset.evidenceIdx"
        ) == "0", "高亮的应是第 1 条证据（双向联动序号对齐）"
        assert page.evaluate(
            "document.querySelector('.v3-ann-group.is-highlighted')?.dataset.annIdx"
        ) == "0", "被点击的病害框自身应置 is-highlighted"
    finally:
        page.close()


# ============================ ② 规范胶囊 → 抽屉真实原文 ============================

def test_a2_norm_chip_opens_drawer_with_real_clause(s6_server, s6_page, seeded):
    pid, tid = seeded["pid"], seeded["open"]
    page = s6_page   # fixture：SW 已禁用，退出时随 context 一并关闭
    try:
        _login_ui(page, s6_server, seeded["name"], seeded["password"])
        _open_result_page(page, s6_server, pid, tid)
        page.wait_for_selector(".v3-norm-chip", timeout=20000)

        # 初始态：抽屉不得默认展开
        assert page.evaluate(
            "!document.getElementById('v3ReviewDrawer').classList.contains('is-open')"
        ), "抽屉初始必须关闭（不得默认展开）"

        page.click(".v3-norm-chip")
        page.wait_for_function(
            "() => document.getElementById('v3ReviewDrawer').classList.contains('is-open')",
            timeout=20000)
        page.wait_for_timeout(600)

        # 抽屉必须落在视口内（不是 left:1440 的幽灵抽屉）
        offset = page.evaluate(
            "Math.round(document.getElementById('v3ReviewDrawer').getBoundingClientRect().x)")
        viewport_w = page.evaluate("window.innerWidth")
        assert offset < viewport_w, f"抽屉应在视口内，实测 x={offset} / 视口 {viewport_w}"

        body_text = page.evaluate(
            "document.getElementById('v3ReviewDrawer').querySelector('[data-drawer-body]').innerText")
        assert len(body_text.strip()) > 20, "抽屉正文不得为空"
        # 必须是 FTS5 库里的真实条款文字，而非占位提示
        assert "加载中" not in body_text, "抽屉不得停留在「加载中」占位态"
        assert page.evaluate(
            "!!document.querySelector('#v3ReviewDrawer .v3-stripe-card')"
        ), "抽屉应含原文卡片 .v3-stripe-card"

        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        assert page.evaluate(
            "!document.getElementById('v3ReviewDrawer').classList.contains('is-open')"
        ), "按 Escape 应关闭抽屉"
    finally:
        page.close()


# ============================ ③ 重算交互闭环 ============================

def test_a3_recalc_ui_returns_three_plans_and_no_console_error(s6_server, s6_page, seeded):
    pid, tid = seeded["pid"], seeded["open"]
    page = s6_page   # fixture：SW 已禁用，退出时随 context 一并关闭
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    recalc_status: list[int] = []
    page.on("response", lambda r: recalc_status.append(r.status)
            if "/api/v3/cost/recalculate" in r.url else None)
    try:
        _login_ui(page, s6_server, seeded["name"], seeded["password"])
        _open_result_page(page, s6_server, pid, tid)
        page.wait_for_selector("[data-recalc-submit]", timeout=20000)

        page.fill('[data-recalc-field="slope_height_m"]', "28")
        page.fill('[data-recalc-field="affected_length_m"]', "65")
        page.click("[data-recalc-submit]")
        page.wait_for_function(
            "() => { var o = document.querySelector('[data-recalc-output]');"
            " return o && !o.hidden && o.innerText.includes('万元'); }",
            timeout=20000)

        out = page.evaluate(
            "document.querySelector('[data-recalc-output]').innerText")
        for tier in ("A档", "B档", "C档"):
            assert tier in out, f"三档造价缺 {tier}：{out}"
        assert len(re.findall(r"\d+(?:\.\d+)?~\d+(?:\.\d+)?\s*万元", out)) >= 3, (
            f"应渲染三段「min~max 万元」区间：{out}")

        assert recalc_status, "未拦截到 /api/v3/cost/recalculate 请求"
        assert recalc_status[-1] == 200, f"重算接口应 200，实测 {recalc_status}"
        assert not errors, f"重算交互期间控制台出现错误：{errors}"
    finally:
        page.close()


# ============================ ④ 锁定态红线 ============================

def test_a4_locked_record_disables_recalc_and_returns_409(s6_server, s6_page, seeded):
    pid, tid = seeded["pid"], seeded["locked"]
    page = s6_page   # fixture：SW 已禁用，退出时随 context 一并关闭
    try:
        _login_ui(page, s6_server, seeded["name"], seeded["password"])
        _open_result_page(page, s6_server, pid, tid)
        page.wait_for_selector("[data-recalc-submit]", timeout=20000)

        assert page.evaluate(
            "document.querySelector('[data-recalc-submit]').disabled"
        ), "锁定记录的重算按钮必须 disabled"
        assert page.evaluate(
            "[...document.querySelectorAll('[data-recalc-field]')].every(i => i.disabled)"
        ), "锁定记录的全部参数输入框必须 disabled"
        assert page.evaluate(
            "document.body.innerText.includes('已锁定不可修改')"
        ), "锁定记录应显示「已锁定不可修改」徽章"

        # 直调接口旁路 UI，必须 409
        code = _status(s6_server, "POST", "/api/v3/cost/recalculate", token=seeded["token"],
                       payload={"record_id": tid, "hazard_type": "滑坡",
                                "urgency_level": "E2",
                                "field_parameters": {"slope_height_m": 20},
                                "persist": True})
        assert code == 409, f"锁定记录 persist=True 必须 409，实测 {code}"
    finally:
        page.close()


# ============================ ⑤ 红蓝留痕唯一性 + 复核人契约 ============================

def test_a5_review_diff_single_card_and_reviewer_name(s6_server, s6_page, seeded):
    pid = seeded["pid"]
    open_tid, token = seeded["open"], seeded["token"]

    # 先产生一次真实复核修订（persist=True 落盘 review_audit）
    code = _status(s6_server, "POST", "/api/v3/cost/recalculate", token=token,
                   payload={"record_id": open_tid, "hazard_type": "崩塌危岩落石",
                            "urgency_level": "E4",
                            "field_parameters": {"slope_height_m": 28,
                                                 "affected_length_m": 65},
                            "persist": True,
                            "reason": "现场参数复核（Stage 6 实机门禁）"})
    assert code == 200, f"复核重算应 200，实测 {code}"

    page = s6_page   # fixture：SW 已禁用，退出时随 context 一并关闭
    try:
        _login_ui(page, s6_server, seeded["name"], seeded["password"])
        _open_result_page(page, s6_server, pid, open_tid)
        page.wait_for_selector(".v3-diff-card", timeout=25000)
        page.wait_for_timeout(500)

        # 唯一性：v2_result.js 与 v3_result_enhance.js 不得各插一张
        assert page.evaluate("document.querySelectorAll('.v3-diff-card').length") == 1, (
            "红蓝留痕折叠卡必须唯一（防两处重复挂载）")

        card_text = page.evaluate("document.querySelector('.v3-diff-card').innerText")
        badge = page.evaluate(
            "document.querySelector('.v3-diff-badge')?.textContent.trim() || ''")
        assert re.search(r"\d+\s*处修订", badge), f"修订徽章格式异常：{badge!r}"

        # 复核人契约：必须匹配当前登录用户，且绝不能是 None/null/undefined/空
        assert seeded["name"] in card_text, (
            f"复核人应为当前登录用户 {seeded['name']}，实测卡片：{card_text[:200]}")
        m = re.search(r"已由\s*(\S+?)\s*复核", card_text)
        assert m, f"未找到「已由 X 复核」结构：{card_text[:200]}"
        reviewer = m.group(1)
        assert reviewer not in ("None", "null", "undefined", ""), (
            f"复核人渲染为非法值 {reviewer!r}（current_user 契约回归）")
    finally:
        page.close()


# ============================ ⑥ 401 前置 + SSE 真流 ============================

def test_a6_all_v3_routes_reject_anonymous_and_sse_streams(s6_server, seeded):
    tid = seeded["open"]

    # 4 条 /api/v3/* 未带 Token 全部 401（含不存在的 chunk_id → 鉴权先于 404）
    unauth = {
        "/api/v3/kb/clause-lookup?q=GB": _status(s6_server, "GET",
                                                 "/api/v3/kb/clause-lookup?q=GB"),
        "/api/v3/kb/clause/__no_such_chunk__": _status(
            s6_server, "GET", "/api/v3/kb/clause/__no_such_chunk__"),
        f"/api/v3/tasks/{tid}/stream": _status(s6_server, "GET",
                                               f"/api/v3/tasks/{tid}/stream"),
        "/api/v3/cost/recalculate": _status(s6_server, "POST",
                                            "/api/v3/cost/recalculate",
                                            payload={"field_parameters": {}}),
    }
    assert all(code == 401 for code in unauth.values()), (
        f"全部 /api/v3/* 必须 401 前置，实测 {unauth}")

    # 带 Token 的 SSE 真流
    req = urllib.request.Request(
        s6_server.rstrip("/") + f"/api/v3/tasks/{tid}/stream",
        headers={"Authorization": "Bearer " + seeded["token"]})
    with urllib.request.urlopen(req, timeout=30) as resp:
        ctype = resp.headers.get("Content-Type", "")
        assert "text/event-stream" in ctype, f"SSE Content-Type 异常：{ctype}"
        assert resp.headers.get("X-Accel-Buffering") == "no", (
            "缺少 X-Accel-Buffering: no —— Nginx 会缓冲 SSE，进度条全程不动")
        assert "no-transform" in resp.headers.get("Cache-Control", ""), (
            "Cache-Control 应含 no-transform（防代理改写流）")
        body = resp.read(65536).decode("utf-8", errors="ignore")
    assert "event:" in body, f"SSE 流无事件：{body[:200]}"
    assert "complete" in body, f"已完成任务应含 complete 事件：{body[:400]}"
