#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
16_scripts/smoke_web_project_flow.py - 网页版项目流冒烟（项目制主链 + 网页静态资源在位）

用 FastAPI TestClient 在**单进程内**跑通项目制网页版的业务闭环，逐步打印 ✓/✗，
全部通过退出码 0，否则 1。与 smoke_web_flow.py 的分工：本脚本聚焦**项目流数据面**
（不触 run 产出链，故无模型桩），并经 HTTP 本身断言静态资源在位（GET / 与 /static/*，
127.0.0.1:1003 同源部署形态的真实托管路径 app.py:243/245-247）。

旅程（每步一项 ✓/✗，必需步骤失败即中止）：
  1  登录（A/B/C/D 四用户：注册 → 审批 → /auth/login）
  2  建项目（A owner）
  3  建点位×2（编号自动生成 + 备注名）
  4  挂点位建任务 + 标签（伪 hash QUEUED，标签落 record_tags）
  5  本人改记录（判别人 PATCH urgency/hazard/tags → 点位 last_urgency 随改，D18）
  6  他人（成员 B）修改 → 403 仅判别人可改
  7  四筛选（点位/标签/判别人/时间区间 + 不命中标签）
  8  export.xlsx：openpyxl 表头逐字 == record_routes.EXPORT_COLUMNS 13 列、
     Content-Disposition 双文件名（ASCII 回退带 pid + filename* UTF-8 项目名）、行数 1
  9  邀请搜索三态（必须带 project_id）：B joined / C invited_pending / D invitable；
     出参无 phone 字段（定稿 L213）
 10  网页静态资源在位（经 HTTP 而非读盘——同源部署形态可服务性）：
     10a GET / 返回 index.html 且含主视图容器（#mainWrap/#main）
     10b GET /static/v2_ui.js 含项目列表视图容器（id="projBox"）与创建入口（id="btnNewProj"）
     10c GET /static/app.js 含关键视图函数名（readAndCompress/addImages/renderThumbs/
         buildResultHtml/STAGES）
     10d GET /static/styles.css 存在且含项目卡样式（.proj-card{）

隔离与零出网：临时目录承载 users 库/审计库/17_运行数据 运行期产物（app_v2._abs 与
project_auth._task_json_path 重定向 + 自检）；模型不调用（无 run 步骤）故无 provider 桩，
socket.connect 护栏只放行回环。成功删除临时目录，失败保留打印路径便于排障。

用法：python 16_scripts/smoke_web_project_flow.py
退出码：0=全部通过；1=存在失败项。
"""
from __future__ import annotations

import io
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


def _bootstrap():
    """临时隔离 + 装载 app + 零出网护栏（同 smoke_web_flow 口径，无 run 故无模型桩）。"""
    global _tmp_root
    _tmp_root = Path(tempfile.mkdtemp(prefix="gea_smoke_webproj_"))
    os.environ["GEA_USERS_DB"] = str(_tmp_root / "users.db")
    os.environ["GEA_AUDIT_DB"] = str(_tmp_root / "audit.sqlite")
    os.environ["GEA_TOKEN_SECRET"] = "smoke-webproj-only-" + uuid.uuid4().hex
    from fastapi.testclient import TestClient

    spec = _u.spec_from_file_location("smoke_proj_app", str(ROOT / "13_backend" / "app.py"))
    app_mod = _u.module_from_spec(spec)
    sys.modules["smoke_proj_app"] = app_mod
    spec.loader.exec_module(app_mod)

    # 运行期产物重定向（同 smoke_web_flow 口径）：建任务即落 tasks JSON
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

    # 零出网硬护栏（本脚本无模型调用，护栏兜底仍立）
    import socket
    _orig_connect = socket.socket.connect

    def _guard_connect(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise RuntimeError(f"冒烟脚本禁止外连：{address}")
        return _orig_connect(self, address)

    socket.socket.connect = _guard_connect

    return app_mod, __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(app_mod.app), app_mod.authm


def _register_login(client, am, display_name: str, department: str) -> dict:
    username = "smokeproj_" + uuid.uuid4().hex[:8]
    password = "Smoke-proj-pass#2026"
    r = client.post("/auth/register", json={
        "username": username, "password": password, "confirm_password": password,
        "display_name": display_name, "real_name": display_name,
        "department": department, "org": department})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    uid = next(u["id"] for u in am.list_users(search=username) if u["username"] == username)
    assert am.approve_user(uid, 0), "审批失败"
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    return {"uid": uid, "username": username, "display_name": display_name,
            "department": department,
            "headers": {"Authorization": "Bearer " + r.json()["data"]["token"]}}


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


def _export_columns_from_source() -> list:
    """13 列常量取自源码字面（同源保证，不手抄）。"""
    rr = (ROOT / "13_backend" / "record_routes.py").read_text(encoding="utf-8")
    m = re.search(r"EXPORT_COLUMNS = (\[[^\]]+\])", rr)
    assert m, "record_routes.py 应有 EXPORT_COLUMNS 字面常量"
    ns: dict = {}
    exec(compile("EXPORT_COLUMNS = " + m.group(1), "<const>", "exec"), ns)
    cols = ns["EXPORT_COLUMNS"]
    assert len(cols) == 13, cols
    return cols


def main() -> int:
    print("=" * 52)
    print("网页版项目流冒烟（登录→项目→点位→任务→改记录→筛选→导出→邀请搜索）")
    print("=" * 52)
    try:
        app_mod, client, am = _bootstrap()
        users = [_register_login(client, am, "项目冒烟A", "地灾所"),
                 _register_login(client, am, "项目冒烟B", "地灾所"),
                 _register_login(client, am, "项目冒烟C", "地灾所"),
                 _register_login(client, am, "项目冒烟D", "水工环")]
        owner, member, pending, outsider = users
        must("1", "登录（A/B/C/D 四用户注册→审批→/auth/login）",
             all(client.get("/auth/me", headers=u["headers"]).status_code == 200 for u in users))

        # 2 建项目
        r = client.post("/api/v2/projects", json={"name": "网页项目冒烟" + uuid.uuid4().hex[:5]},
                        headers=owner["headers"])
        must("2", "建项目（A owner）", r.status_code == 200
             and r.json()["project"]["status"] == "active", r.text)
        pid = r.json()["project"]["id"]

        # 3 建点位×2
        pts = []
        for note in ("坡脚", "沟口"):
            r = client.post(f"/api/v2/projects/{pid}/points",
                            json={"lat": 28.45, "lng": 103.55, "note_name": note},
                            headers=owner["headers"])
            must(f"3 建点位（{note}）", r.status_code == 200
                 and r.json()["point"]["id"] and r.json()["point"]["code"], r.text)
            pts.append(r.json()["point"])

        # B 入会（member），C 保持 pending 邀请（步骤 9 三态候选）
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": member["uid"]}, headers=owner["headers"])
        iid_b = r.json().get("invitation", {}).get("id")
        r_ok = client.post(f"/api/v2/invitations/{iid_b}/accept", headers=member["headers"])
        must("2b", "邀请 B → B 接受入会（成员位）", r_ok.status_code == 200
             and r_ok.json().get("ok") is True, r_ok.text)
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": pending["uid"]}, headers=owner["headers"])
        must("2c", "邀请 C（保持 pending，供搜索三态）", r.status_code == 200, r.text)

        # 4 挂点位建任务 + 标签（伪 hash QUEUED）
        task_ids = []
        for i, (pt, tags) in enumerate(((pts[0], ["坡脚"]), (pts[1], ["裂缝"]))):
            r = client.post("/api/v2/analysis-tasks",
                            json={"image_hashes": ["smokeproj-" + uuid.uuid4().hex[:12]],
                                  "project_id": pid, "point_id": pt["id"], "tags": tags},
                            headers=owner["headers"])
            must(f"4 建任务{i + 1}（挂点位 + 标签）", r.status_code == 200
                 and r.json().get("status") == "QUEUED", r.text)
            task_ids.append(r.json()["task_id"])

        # 5 本人（判别人 A）改记录 → 点位 last_urgency 随改（D18）
        r = client.patch(f"/api/v2/analysis-tasks/{task_ids[0]}/record",
                         json={"urgency": "E2", "hazard": "危岩", "tags": ["坡脚", "危岩"]},
                         headers=owner["headers"])
        must("5 本人改记录（urgency/hazard/tags）", r.status_code == 200
             and r.json()["record"]["urgency"] == "E2", r.text)
        pnow = client.get(f"/api/v2/projects/{pid}/points/{pts[0]['id']}",
                          headers=owner["headers"]).json()
        must("5b 点位 last_urgency 随改（摘要列同步）",
             pnow["point"]["last_urgency"] == "E2", str(pnow["point"]))

        # 6 他人（成员 B）修改 → 403
        r = client.patch(f"/api/v2/analysis-tasks/{task_ids[0]}/record",
                         json={"urgency": "E4"}, headers=member["headers"])
        check("6 他人（项目成员 B）修改记录 → 403（仅判别人可改）", r.status_code == 403, r.text[:120])

        # 7 四筛选（与 v2_export buildQuery 同参维度）
        base = f"/api/v2/projects/{pid}/records"
        c_total = lambda q: client.get(base, params=q, headers=owner["headers"]).json()["total"]
        ok7 = (c_total({"point_id": pts[0]["id"]}) == 1           # 点位
               and c_total({"tag": "坡脚"}) == 1                  # 标签（单值）
               and c_total({"tag": "裂缝"}) == 1                  # 标签（B 记录的裂缝）
               and "tag=坡脚&tag=裂缝" not in ""                  # 多值 OR 见 ok7c（dict 不可重复键）
               and c_total({"owner_uid": owner["uid"]}) == 2      # 判别人
               and client.get(base, params={"date_from": "2000-01-01", "date_to": "2099-12-31"},
                              headers=owner["headers"]).json()["total"] == 2   # 时间区间
               and c_total({"tag": "不存在"}) == 0)               # 不命中
        # tag 多值 OR 单独验（URL 重复参数，dict 字面量表达不了）
        r_or = client.get(base, params=[("tag", "坡脚"), ("tag", "裂缝")],
                          headers=owner["headers"])
        ok_or = r_or.json()["total"] == 2
        check("7 四筛选（点位/标签/判别人/时间区间+多值OR/不命中 = 0）", ok7 and ok_or,
              f"multi_tag_total={r_or.json().get('total')}")

        # 8 export.xlsx：13 列表头逐字 + Content-Disposition 双文件名
        r = client.get(f"{base}/export.xlsx", headers=owner["headers"])
        rows = []
        if r.status_code == 200:
            from openpyxl import load_workbook
            ws = load_workbook(io.BytesIO(r.content)).active
            rows = [[c.value for c in row] for row in ws.iter_rows()]
        expected = _export_columns_from_source()
        cd = r.headers.get("content-disposition", "")
        ok8 = (r.status_code == 200
               and rows and rows[0] == expected
               and len(rows) == 3                                   # 表头 + 2 条记录
               and f'filename="records_p{pid}_' in cd
               and "filename*=UTF-8''" in cd)
        check("8 export.xlsx：表头 13 列逐字 + Content-Disposition 双文件名 + 行随记录",
              ok8, f"status={r.status_code} rows={len(rows)} cd={cd[:80]}")

        # 9 邀请搜索三态（必须带 project_id）：B joined / C invited_pending / D invitable
        r = client.get("/api/v2/users/search",
                       params={"q": "项目冒烟", "project_id": pid, "limit": 20},
                       headers=owner["headers"])
        found = {u["user_id"]: u.get("member_status") for u in r.json().get("users", [])}
        no_phone = all("phone" not in u for u in r.json().get("users", []))
        ok9 = (r.status_code == 200
               and found.get(member["uid"]) == "joined"
               and found.get(pending["uid"]) == "invited_pending"
               and found.get(outsider["uid"]) == "invitable"
               and no_phone)
        check("9 邀请搜索三态（joined/invited_pending/invitable）+ 出参无 phone",
              ok9, f"status={r.status_code} states={found}")

        # 隔离补丁自检（同 smoke_web_flow）：project_auth._task_json_path 未重定向则
        # worker/落盘路径直写真实 17_运行数据——显式失败而非静默跳过
        must("10-pre", "隔离补丁自检（project_auth._task_json_path 重定向）",
             bool(globals().get("_PA_PATCHED")))

        # 10 网页静态资源在位（经 HTTP：同源部署形态可服务性）
        r = client.get("/")
        html = r.text if r.status_code == 200 else ""
        check("10a GET / 返回 index.html 且含主视图容器（#mainWrap/#main）",
              r.status_code == 200 and "text/html" in r.headers.get("content-type", "")
              and 'id="mainWrap"' in html and 'id="main"' in html,
              f"status={r.status_code} ct={r.headers.get('content-type')}")
        r = client.get("/static/v2_ui.js")
        v2s = r.text if r.status_code == 200 else ""
        check("10b /static/v2_ui.js 含项目列表视图容器与创建入口（projBox/btnNewProj）",
              r.status_code == 200 and 'id="projBox"' in v2s and 'id="btnNewProj"' in v2s,
              f"status={r.status_code}")
        r = client.get("/static/app.js")
        apps = r.text if r.status_code == 200 else ""
        key_fns = ("function readAndCompress", "function addImages", "function renderThumbs",
                   "function buildResultHtml", "STAGES")
        missing = [f for f in key_fns if f not in apps]
        check("10c /static/app.js 含关键视图函数名（readAndCompress/addImages/"
              "renderThumbs/buildResultHtml/STAGES）", r.status_code == 200 and not missing,
              f"status={r.status_code} missing={missing}")
        r = client.get("/static/styles.css")
        check("10d /static/styles.css 存在且含项目卡样式（.proj-card{）",
              r.status_code == 200 and ".proj-card{" in r.text,
              f"status={r.status_code}")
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
