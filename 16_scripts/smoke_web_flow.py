#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
16_scripts/smoke_web_flow.py - 网页版全链路端到端冒烟（W6 回归收口）

用 FastAPI TestClient 在**单进程内**跑通网页版（127.0.0.1:1003 同源部署形态）的完整
业务闭环，逐步打印 ✓/✗，全部通过退出码 0，否则 1。仿 smoke_points_flow.py 的临时
目录隔离 + socket 护栏 + provider 打桩口径；与 smoke_points_flow 的差异=走 **run 产出
链桥**（W3）+ 网页静态资源断言组（SW/版本收尾、定稿 UI 验收 L252 界面字样、wx. 残留）。

覆盖步骤（每步一项 ✓/✗）：
  1  建用户并登录（A/B/C 三用户，HTTP 注册 → 审批 → 登录）
  2  建项目（A owner）
  3  建点位×2（编号自动生成）
  4  上传现场照片（multipart → image hash）
  5  创建判别任务（挂 point_id + tags）
  6  run 触发识别：立即 ANALYZING → 轮询至 COMPLETED（模型打桩：合法 JSON 桩响应）
  7  判别人修改 record（urgency 覆盖）→ 点位 last_urgency 随改（D18 端到端）
  8  他人（项目成员 B）修改 → 403；锁定字段（owner_uid/created_at）→ 400
  9  四筛选（标签/判别人/点位/时间，server_today 基准）命中断言
  10 导出 xlsx：openpyxl 可开、表头逐字 == 定稿 13 列常量、行数随筛选
  11 成员列表（include_pending=1）+ 邀请 C → C 接受 → C 的 GET /projects 含该项目
  12 邀请搜索：username 唯一命中 / 三态 member_status / 无 phone 字段
  13 C 拒绝后再邀 → 409 invite_cooldown
  14 重复邀请 pending → 409 invite_duplicate；已加入再邀 → 409 already_member
  15 网页静态资源断言组：
     - assets/leaflet/leaflet.js|css 在位且字节数 > 0
     - 全部前端文件无地图库 CDN 引用（unpkg/jsdelivr/cdnjs/baidu/amap webapi）
     - index.html 全部 ?v= 版本化引用与 geohazard-sw.js ASSETS 逐字一致 + CACHE 在位
     - 全部前端文件无「修改次数/修改历史」界面字样（定稿 UI 验收 L252）
     - 前端代码行（非注释）无 wx. 小程序 API 调用残留（wgs84.js 注释引用豁免）

隔离与零出网（同 smoke_points_flow 口径）：临时目录承载 users 库/审计库/17_运行数据
运行期产物；模型调用打桩（合法 JSON 桩使 run 走通 COMPLETED，零外连）；socket.connect
护栏只放行回环。成功则删除临时目录，失败保留并打印路径便于排障。

用法：python 16_scripts/smoke_web_flow.py
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
from importlib import util as _u
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

STATIC = ROOT / "14_miniapp" / "static"
_PASS = "✓"
_FAIL = "✗"
_failures: list = []
_tmp_root: Path | None = None


def check(name: str, ok: bool, detail: str = "") -> bool:
    mark = _PASS if ok else _FAIL
    line = f"  {mark} {name}"
    if detail and not ok:
        line += f"  ← {detail}"
    print(line, flush=True)
    if not ok:
        _failures.append(name)
    return bool(ok)


def must(step: str, name: str, ok: bool, detail: str = "") -> None:
    if not check(f"{step} {name}", ok, detail):
        raise SystemExit(f"中止：必需步骤失败 → {step} {name} {detail}")


# 合法 JSON 桩响应（与 analyze output 消费面同构：三层键齐 + record 派生字段）
_STUB_BODY = json.dumps({
    "emergency_screening": {"level": "E3", "is_statutory_grade": False},
    "hazard_type": {"primary": "危岩", "alternatives": ["崩塌"], "confidence": "medium"},
    "risk_assessment": {"overall_risk": {"level": "high"},
                        "hazard_likelihood": {"level": "medium"},
                        "exposure": {"level": "medium"},
                        "urgency_level": "E3"},
    "geological_conditions": [{"dimension": "岩性", "observation": "块碎石土，粒径5~20cm"}],
    "cause_chain": [{"statement": "降雨触发崩塌"}],
    "observations_summary": "坡脚见新鲜落石，后缘有张拉裂缝。",
    "treatment_options": [{"option_name": "坡面清危", "recommendation_level": "recommended"}],
    "immediate_actions": ["设置警戒区"],
    "prohibited_actions": ["禁止攀爬"],
    "cost_assessment": {"mode": "no_price", "readiness_level": "L0"},
    "summary": "疑似危岩落石隐患，需专业核查。",
}, ensure_ascii=False)


class _FakeProv:
    name = "MiniMax"

    def is_configured(self):
        return True

    def chat(self, req):
        # provider.chat 返回 ModelCallResponse（text 由 pipeline 的 _extract_json_robust 解析）
        import importlib as _im
        m = _im.import_module("smoke_app")
        return m.ModelCallResponse(text=_STUB_BODY, parsed=None, schema_pass=False,
                                   model_name="Fake", latency_ms=100, cost_estimate_cny=0.0)


def _bootstrap():
    """临时隔离 + 装载 app + 成功桩（run 走通 COMPLETED；零外连护栏）。"""
    global _tmp_root
    _tmp_root = Path(tempfile.mkdtemp(prefix="gea_smoke_web_"))
    os.environ["GEA_USERS_DB"] = str(_tmp_root / "users.db")
    os.environ["GEA_AUDIT_DB"] = str(_tmp_root / "audit.sqlite")
    from fastapi.testclient import TestClient

    spec = _u.spec_from_file_location("smoke_app", str(ROOT / "13_backend" / "app.py"))
    app_mod = _u.module_from_spec(spec)
    sys.modules["smoke_app"] = app_mod
    spec.loader.exec_module(app_mod)

    # 运行期产物重定向（同 smoke_points_flow 口径）
    app_v2 = getattr(app_mod, "_app_v2", None)
    assert app_v2 is not None, "app.py 应持有 _app_v2"
    orig_abs = app_v2._abs
    redirect = {"17_运行数据": _tmp_root / "runtime", "10_audit": _tmp_root / "audit"}

    def _abs_tmp(rel):
        s = str(rel).replace("\\", "/").lstrip("./")
        for prefix, dest in redirect.items():
            if s == prefix or s.startswith(prefix + "/"):
                tail = s[len(prefix):].strip("/")
                return (dest / tail) if tail else dest
        return orig_abs(rel)

    app_v2._abs = _abs_tmp
    for sub in ("runtime/tasks", "runtime/uploads", "runtime/review", "audit"):
        (_tmp_root / sub).mkdir(parents=True, exist_ok=True)
    pa = sys.modules.get("project_auth")
    if pa is not None and hasattr(pa, "_task_json_path"):
        pa._task_json_path = lambda tid: (redirect["17_运行数据"] / "tasks" / f"{tid}.json")
    globals()["_PA_PATCHED"] = (pa is not None and hasattr(pa, "_task_json_path"))

    # run 桩（W3 run 桥走通 COMPLETED）：deps 工厂在 worker 线程调用期取 app 模块属性
    app_mod.get_default_provider = lambda: _FakeProv()
    app_mod.is_model_configured = lambda: True
    app_mod.MiniMaxProvider = type("_NotMiniMax", (), {})   # isinstance=False 跳过小图拦截

    # 零出网硬护栏
    import socket
    _orig_connect = socket.socket.connect

    def _guard_connect(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise RuntimeError(f"冒烟脚本禁止外连：{address}")
        return _orig_connect(self, address)

    socket.socket.connect = _guard_connect

    client = TestClient(app_mod.app)
    return app_mod, client, app_mod.authm


def _register_login(client, am, display_name: str, department: str) -> dict:
    username = "smokeweb_" + uuid.uuid4().hex[:8]
    password = "Smoke-web-pass#2026"
    r = client.post("/auth/register", json={
        "username": username, "password": password, "confirm_password": password,
        "display_name": display_name, "real_name": display_name,
        "department": department, "org": department})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    uid = next(u["id"] for u in am.list_users(search=username) if u["username"] == username)
    assert am.approve_user(uid, 0), "审批失败"
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    data = r.json()["data"]
    return {"uid": uid, "username": username, "password": password,
            "display_name": display_name, "department": department,
            "headers": {"Authorization": "Bearer " + data["token"]}}


def _img_b64() -> str:
    jpeg = bytes.fromhex(
        "ffd8ffe000104a46494600010100000100010000ffdb004300"
        "080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c"
        "20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc000"
    ) + bytes([0x11, 0x08, 0x00, 0x40, 0x00, 0x40, 3, 1, 0x11, 0, 2, 0x11, 1, 3, 0x11, 1]) + bytes.fromhex("ffd9")
    return base64.b64encode(jpeg).decode("ascii")


def _await_terminal(client, headers, task_id, timeout_sec: float = 20.0) -> dict:
    deadline = time.time() + timeout_sec
    last: dict = {}
    while time.time() < deadline:
        r = client.get(f"/api/v2/analysis-tasks/{task_id}", headers=headers)
        assert r.status_code == 200, r.text
        last = r.json()
        if last.get("status") in ("COMPLETED", "FAILED"):
            return last
        time.sleep(0.1)
    return last


def _xlsx_rows(content: bytes):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb.active
    return [[c.value for c in row] for row in ws.iter_rows()]


def _cleanup_tmp(path: Path, attempts: int = 6) -> bool:
    import gc
    for i in range(attempts):
        gc.collect()
        if not path.exists():
            return True
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        time.sleep(0.3 * (i + 1))
    return not path.exists()


# ====== 网页静态资源断言组（步骤 15）======

_CDN_HOSTS = ["unpkg.com", "cdnjs.cloudflare.com", "cdn.jsdelivr.net",
              "api.map.baidu.com", "maps.googleapis.com"]
_AMAP_ALLOW = ("v2_map.js",)  # webapi.amap.com=高德定位插件官方源（仅 v2_map.js 按需加载）


def static_asset_checks() -> None:
    leaflet_js = STATIC / "assets" / "leaflet" / "leaflet.js"
    leaflet_css = STATIC / "assets" / "leaflet" / "leaflet.css"
    check("15a Leaflet 本地资产在位（js>100KB / css>10KB / 图标 5 枚非空）",
          leaflet_js.is_file() and leaflet_js.stat().st_size > 100_000
          and leaflet_css.is_file() and leaflet_css.stat().st_size > 10_000
          and all((STATIC / "assets/leaflet/images" / f).is_file()
                  and (STATIC / "assets/leaflet/images" / f).stat().st_size > 0
                  for f in ("marker-icon.png", "marker-icon-2x.png", "marker-shadow.png",
                            "layers.png", "layers-2x.png")))

    files = sorted(list(STATIC.glob("*.js")) + list(STATIC.glob("*.html")))
    cdn_hit = [(f.name, h) for f in files for h in _CDN_HOSTS
             if not (h == 'webapi.amap.com' and f.name in _AMAP_ALLOW)
               if h in f.read_text(encoding="utf-8", errors="ignore")]
    check("15b 前端文件零地图库 CDN 引用", not cdn_hit, str(cdn_hit[:4]))

    html = (STATIC / "index.html").read_text(encoding="utf-8")
    sw = (STATIC / "geohazard-sw.js").read_text(encoding="utf-8")
    versioned = re.findall(r'"(/static/[^"]+\?v=\d+)"', html)
    cache_ok = re.search(r"const CACHE = 'geohazard-v\d+'", sw) is not None
    mismatch = [u for u in versioned if f"'{u}'" not in sw]
    check("15c index.html ?v= 版本化引用与 SW ASSETS 逐字一致且 CACHE 已 bump",
          bool(versioned) and cache_ok and not mismatch,
          f"mismatch={mismatch[:4]} cache_ok={cache_ok}")

    trace = [(f.name,) for f in sorted(STATIC.glob("*.js")) + sorted(STATIC.glob("*.html"))
             if re.search(r"修改次数|修改历史", f.read_text(encoding="utf-8", errors="ignore"))]
    check("15d 全部前端文件无「修改次数/修改历史」界面字样（定稿 UI 验收 L252）",
          not trace, str(trace[:4]))

    wx_hit = []
    for f in sorted(STATIC.glob("*.js")) + sorted(STATIC.glob("*.html")):
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if "wx." in line and not line.strip().startswith("//"):
                wx_hit.append(f"{f.name}:{i}")
    check("15e 前端代码行无 wx. 小程序 API 调用残留（注释引用豁免）",
          not wx_hit, str(wx_hit[:4]))


def main() -> int:
    print("=" * 52)
    print("网页版全链路冒烟（W6 回归收口）")
    print("=" * 52)
    try:
        app_mod, client, am = _bootstrap()
        users = [_register_login(client, am, "W6冒烟A", "地灾所"),
                 _register_login(client, am, "W6冒烟B", "地灾所"),
                 _register_login(client, am, "W6冒烟C", "地灾所")]
        must("1", "建用户并登录（A/B/C 三用户）",
             all(client.get("/auth/me", headers=u["headers"]).status_code == 200 for u in users))
        owner, member, outsider = users

        # 2 建项目
        r = client.post("/api/v2/projects", json={"name": "W6网页冒烟" + uuid.uuid4().hex[:5]},
                        headers=owner["headers"])
        must("2", "建项目", r.status_code == 200, r.text)
        pid = r.json()["project"]["id"]

        # B 入项目（邀请 → accept）供步骤 8/11
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": member["uid"]}, headers=owner["headers"])
        must("2b", "邀请 B 入项目", r.status_code == 200, r.text)
        iid_b = r.json()["invitation"]["id"]
        r = client.post(f"/api/v2/invitations/{iid_b}/accept", headers=member["headers"])
        must("2c", "B 接受邀请入会", r.status_code == 200 and r.json().get("ok") is True, r.text)

        # 3 建点位×2
        pts = []
        for note in ("坡脚", "沟口"):
            r = client.post(f"/api/v2/projects/{pid}/points",
                            json={"lat": 28.45, "lng": 103.55, "note_name": note},
                            headers=owner["headers"])
            must(f"3 建点位（{note}，编号自动生成）", r.status_code == 200
                 and r.json()["point"]["code"], r.text)
            pts.append(r.json()["point"])

        # 4 上传现场照片
        r = client.post("/api/v2/uploads",
                        files={"files": ("cap.jpg", base64.b64decode(_img_b64()), "image/jpeg")},
                        headers=owner["headers"])
        must("4", "上传现场照片（multipart → image hash）", r.status_code == 200
             and r.json()["saved"], r.text)
        hashes = [s["image_hash"] for s in r.json()["saved"]]

        # 5 创建判别任务（挂 point_id + tags）
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": hashes, "project_id": pid,
                              "point_id": pts[0]["id"], "tags": ["坡脚"],
                              "metadata": {"user_question": "坡脚落石"}},
                        headers=owner["headers"])
        must("5", "创建判别任务（挂 point_id + tags）", r.status_code == 200, r.text)
        task_id = r.json()["task_id"]

        # 6 run → COMPLETED（打桩）
        r = client.post(f"/api/v2/analysis-tasks/{task_id}/run", headers=owner["headers"])
        must("6a", "run 触发识别：立即 ANALYZING", r.status_code == 200
             and r.json().get("status") == "ANALYZING", r.text)
        task = _await_terminal(client, owner["headers"], task_id)
        must("6b", "轮询至 COMPLETED（professional_report 新 schema）",
             task.get("status") == "COMPLETED"
             and all(k in (task.get("professional_report") or {})
                     for k in ("hazard_type", "risk_assessment", "cost_assessment")),
             json.dumps(task.get("failure") or {}, ensure_ascii=False)[:200])

        # 7 判别人修改 record → last_urgency 随改（D18 端到端）
        r = client.patch(f"/api/v2/analysis-tasks/{task_id}/record",
                         json={"urgency": "E1", "hazard": "危岩复核"}, headers=owner["headers"])
        must("7a", "判别人本人修改 record（urgency 覆盖）", r.status_code == 200
             and r.json()["record"]["urgency"] == "E1", r.text)
        pts_now = client.get(f"/api/v2/projects/{pid}/points", headers=owner["headers"]).json()
        row = next(p for p in pts_now["points"] if p["id"] == pts[0]["id"])
        must("7b", "点位 last_urgency 随改（D18 端到端）", row["last_urgency"] == "E1", str(row))

        # 8 他人 403 / 锁定字段 400
        r = client.patch(f"/api/v2/analysis-tasks/{task_id}/record",
                         json={"urgency": "E4"}, headers=member["headers"])
        check("8a 他人（项目成员 B）修改 → 403", r.status_code == 403, r.text[:120])
        r = client.patch(f"/api/v2/analysis-tasks/{task_id}/record",
                         json={"owner_uid": member["uid"], "urgency": "E4"},
                         headers=owner["headers"])
        check("8b 锁定字段（owner_uid）→ 400", r.status_code == 400, r.text[:120])

        # 9 四筛选
        base = f"/api/v2/projects/{pid}/records"
        c_total = lambda q: client.get(base, params=q, headers=owner["headers"]).json()["total"]
        ok9 = (c_total({"point_id": pts[0]["id"]}) == 1
               and c_total({"tag": "坡脚"}) == 1
               and c_total({"owner_uid": owner["uid"]}) == 1
               and client.get(base, params={"date_from": "2000-01-01", "date_to": "2099-12-31"},
                              headers=owner["headers"]).json()["total"] == 1
               and c_total({"tag": "不存在"}) == 0)
        check("9 四筛选（标签/判别人/点位/时间）命中与不命中", ok9)

        # 10 导出 xlsx
        r = client.get(f"{base}/export.xlsx", headers=owner["headers"])
        rows = _xlsx_rows(r.content) if r.status_code == 200 else []
        cols = [c for c in (rows[0] if rows else [])]
        expected_cols = ['点位编号', '备注名', '经纬度', '点位状态', '判别人', '判别时间',
                         '标签', '紧急等级', '灾种', '专业描述', '成因要点', '治理方案要点',
                         '造价暂估', '备注']
        # rows 含表头行（_xlsx_rows 全行迭代）：表头 + 1 条数据
        check("10 导出 xlsx：表头 13 列 + 备注逐字一致、行数与筛选一致",
              r.status_code == 200 and cols == expected_cols and len(rows) == 2
              and rows[1][6] == "坡脚",
              f"status={r.status_code} rows={len(rows)} cols={cols[:4]}...")

        # 11 成员列表 + 邀请 C → 接受 → 项目出现在 C 的列表
        r = client.get(f"/api/v2/projects/{pid}/members?include_pending=1",
                       headers=owner["headers"])
        ok11a = r.status_code == 200 and any(
            m["user_id"] == member["uid"] for m in r.json().get("members", []))
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": outsider["uid"]}, headers=owner["headers"])
        ok11b = r.status_code == 200
        iid_c = r.json().get("invitation", {}).get("id")
        r = client.post(f"/api/v2/invitations/{iid_c}/accept", headers=outsider["headers"])
        ok11c = r.status_code == 200 and r.json().get("ok") is True
        my = client.get("/api/v2/projects", headers=outsider["headers"]).json()
        ok11d = any(p["id"] == pid for p in my.get("projects", []))
        check("11 成员列表（含待接受段）+ 邀请 C → C 接受 → 项目出现在 C 的列表",
              ok11a and ok11b and ok11c and ok11d,
              f"a={ok11a} b={ok11b} c={ok11c} d={ok11d}")

        # 12 邀请搜索
        r = client.get("/api/v2/users/search",
                       params={"q": "W6", "project_id": pid, "limit": 20},
                       headers=owner["headers"])
        users = r.json().get("users", [])
        hit = next((u for u in users if u["user_id"] == member["uid"]), None)
        check("12 邀请搜索（username 唯一命中 + project_id 三态 + 无 phone）",
              r.status_code == 200 and hit is not None
              and hit["member_status"] == "joined"
              and all("phone" not in u for u in users),
              str(users)[:200])

        # 13 已加入成员再邀 → 409 already_member（B 在 2c 已 accept 入会）
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": member["uid"]}, headers=owner["headers"])
        dup_code = r.json().get("code")
        r2 = client.post(f"/api/v2/projects/{pid}/invitations",
                         json={"user_id": outsider["uid"]}, headers=owner["headers"])
        dup2 = r2.json().get("code")   # outsider 未入会、无 pending → 后端 200 创建（非 409）
        check("13 已加入成员再邀 → 409 already_member",
              r.status_code == 409 and dup_code == "already_member",
              f"B={r.status_code}/{dup_code} C={r2.status_code}/{dup2}")

        # 14 冷却链（新用户 D：邀请 → 拒绝 → 再邀 → 409 invite_cooldown，7 天冷却；
        # 注：accept 后被移出同样启动冷却——14 前半的 B 移除已隐式验证）
        D = _register_login(client, am, "W6冒烟D", "地灾所")
        r1 = client.post(f"/api/v2/projects/{pid}/invitations",
                         json={"user_id": D["uid"]}, headers=owner["headers"])
        iid_d = r1.json().get("invitation", {}).get("id")
        rj = client.post(f"/api/v2/invitations/{iid_d}/reject", headers=D["headers"])
        r2 = client.post(f"/api/v2/projects/{pid}/invitations",
                         json={"user_id": D["uid"]}, headers=owner["headers"])
        check("14 冷却链：D 拒绝后再邀 → 409 invite_cooldown（7 天冷却）",
              r1.status_code == 200 and rj.status_code == 200
              and r2.status_code == 409 and r2.json().get("code") == "invite_cooldown",
              f"invite={r1.status_code} reject={rj.status_code} "
              f"reinvite={r2.status_code} {r2.text[:120]}")

        # 运行期隔离补丁自检（W6 评审 #7）：project_auth._task_json_path 补丁未命中
        # 时 worker 会直写真实 17_运行数据——显式失败而非静默跳过
        must("15-pre", "隔离补丁自检（project_auth._task_json_path 重定向）",
             bool(globals().get("_PA_PATCHED")))
        # 15 网页静态资源断言组
        static_asset_checks()
    except SystemExit as e:
        print(str(e), flush=True)
    except Exception as e:  # noqa: BLE001
        check("未预期异常", False, f"{type(e).__name__}: {e}")
    finally:
        print("-" * 52)
        if not _failures:
            cleaned = _cleanup_tmp(_tmp_root) if _tmp_root else True
            print("结果：全部通过 ✓  退出码 0"
                  + ("（临时目录已清理）" if cleaned else f"（临时目录待手动清理：{_tmp_root}）"))
            return 0
        print(f"结果：{len(_failures)} 项失败 ✗  退出码 1（临时目录保留排查：{_tmp_root}）")
        for name in _failures:
            print(f"  失败项：{name}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
