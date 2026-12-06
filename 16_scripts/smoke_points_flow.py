#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
16_scripts/smoke_points_flow.py - 点位/记录主链路端到端冒烟（W1~W6 收口）

用 FastAPI TestClient 在**单进程内**跑通「点位 → 判别记录 → 修改 → 筛选 → 导出 →
点位改名/废弃 → 邀请搜索」主链路，逐步打印 ✓/✗，全部通过退出码 0，否则 1。

覆盖步骤（每步一项 ✓/✗）：
  1  建用户并登录（注册 → 审批 → 登录取 token；两用户）
  2  建项目
  3  建点位（带经纬度；编号自动生成）
  4  点位列表含最近判别等级字段（last_urgency/task_count，未判别为 ''/0）
  5  创建判别任务（挂 point_id + 标签）
  6  判别人本人修改记录成功（PATCH record 白名单）
  7  生效链路（点位列表 last_urgency / 任务 record / 点位记录三面一致）
  8  他人修改 → 403（经邀请链路入会，非建单人不可改）
  9  时间/判别人不可改 → 400（owner_uid / created_at）
  10 筛选：标签 / 判别人 / 点位 / 时间（含不命中用例）
  11 导出 xlsx：openpyxl 可开、表头逐字 == 定稿 13 列常量、行数与筛选一致
  12 点位重命名：建点人 200、他人 403
  13 点位废弃：建点人 200、他人 403、重复 409、状态变化且记录仍在
  14 邀请搜索：姓名单字模糊 / 部门筛选 / 无手机号字段 / member_status

隔离与零出网（保证可重复执行、零副作用）：
  - 临时目录承载 users 库 / 审计库 / 17_运行数据 运行期产物（tasks JSON 等）：
    设置 GEA_USERS_DB / GEA_AUDIT_DB，并把 app_v2._abs（与 project_auth._task_json_path）
    重定向到临时运行根——**不写仓库 11_runtime/10_audit/17_运行数据**；
    成功则删除临时目录，失败保留并打印路径便于排障。
  - 模型调用打桩：09_model 的 get_default_provider 换成「未配置」本地桩
    （is_configured()=False，chat 抛错）——本链路不触真实模型、不发任何网络请求。

用法：python 16_scripts/smoke_points_flow.py
"""
from __future__ import annotations

import io
import os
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

# 输出编码兜底（Windows 控制台 cp936 下 ✓/✗ 会抛 UnicodeEncodeError）
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

# 定稿 §四⑧ L180 的 13 列清单（与后端 record_routes.EXPORT_COLUMNS 同源，脚本侧再钉一次）
EXPORT_COLUMNS_LITERAL = ['点位编号', '备注名', '经纬度', '点位状态', '判别人', '判别时间',
                          '标签', '紧急等级', '灾种', '专业描述', '成因要点', '治理方案要点',
                          '造价暂估']

_PASS = "✓"
_FAIL = "✗"
_failures: list = []
_tmp_root: Path | None = None
_created_tids: list = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    """单项判定：打印 ✓/✗ 并累计失败（不中断）。"""
    mark = _PASS if ok else _FAIL
    line = f"  {mark} {name}"
    if detail and not ok:
        line += f"  ← {detail}"
    print(line, flush=True)
    if not ok:
        _failures.append(name)
    return bool(ok)


def must(step: str, name: str, ok: bool, detail: str = "") -> None:
    """必需项：失败即抛错中止（后续步骤依赖它）。"""
    if not check(f"{step} {name}", ok, detail):
        raise SystemExit(f"中止：必需步骤失败 → {step} {name} {detail}")


def _bootstrap():
    """临时隔离 + 装载 app + 打桩模型 provider。返回 (app_mod, client, am)。"""
    global _tmp_root
    _tmp_root = Path(tempfile.mkdtemp(prefix="gea_smoke_"))
    os.environ["GEA_USERS_DB"] = str(_tmp_root / "users.db")
    os.environ["GEA_AUDIT_DB"] = str(_tmp_root / "audit.sqlite")
    from fastapi.testclient import TestClient

    spec = _u.spec_from_file_location("smoke_app", str(ROOT / "13_backend" / "app.py"))
    app_mod = _u.module_from_spec(spec)
    sys.modules["smoke_app"] = app_mod
    spec.loader.exec_module(app_mod)

    # 运行期产物重定向到临时目录（app_v2 的所有 _abs(...) 落点）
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
    # project_auth 的 JSON 兜底读路径同口径重定向（本链路有索引行，正常不触发）
    pa = sys.modules.get("project_auth")
    if pa is not None and hasattr(pa, "_task_json_path"):
        pa._task_json_path = lambda tid: (redirect["17_运行数据"] / "tasks" / f"{tid}.json")

    # 模型 provider 打桩（零出网）
    pkg = getattr(app_mod, "model_pkg", None)
    assert pkg is not None and hasattr(pkg, "get_default_provider"), "09_model 应已装载"

    class _NotConfiguredProvider:
        name = "smoke-not-configured"

        def is_configured(self):
            return False

        def chat(self, req):  # pragma: no cover - 本链路不应触达
            raise AssertionError("冒烟脚本不得调用真实模型")

    pkg.get_default_provider = lambda: _NotConfiguredProvider()

    # 零出网硬护栏：本进程只允许回环连接（TestClient 为进程内 ASGI，不开 socket；
    # 若任何代码尝试外连，这里立刻报错，而不是把「零出网」停留在口头约定）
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
    """注册（HTTP）→ 模拟管理员审批 → 登录（HTTP）取 token。"""
    username = "smoke_" + uuid.uuid4().hex[:8]
    password = "Smoke-pass#2026"
    r = client.post("/auth/register", json={
        "username": username, "password": password, "confirm_password": password,
        "display_name": display_name, "department": department, "org": department})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    uid = next(u["id"] for u in am.list_users(search=username) if u["username"] == username)
    assert am.approve_user(uid, 0), "审批失败"          # 模拟管理员审批（无 admin API 直连）
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200 and r.json().get("ok") is True, r.text
    data = r.json()["data"]
    return {"uid": uid, "username": username, "password": password,
            "display_name": display_name, "department": department,
            "headers": {"Authorization": "Bearer " + data["token"]}}


def _xlsx_rows(content: bytes):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb.active
    return [[c.value for c in row] for row in ws.iter_rows()]


def _cleanup_tmp(path: Path, attempts: int = 6) -> bool:
    """删除临时隔离目录（Windows 下 SQLite WAL 句柄可能短暂占用 → gc + 重试）。"""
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


def main() -> int:
    app_mod, client, am = _bootstrap()
    owner = other = None
    pid = None
    task_id = None
    try:
        print("=== 点位主链路端到端冒烟（TestClient / 模型打桩 / 零出网）===")
        tag = uuid.uuid4().hex[:4]

        # 1 建用户并登录
        owner = _register_login(client, am, f"冒烟甲{tag}", f"冒烟一所{tag}")
        other = _register_login(client, am, f"冒烟乙{tag}", f"冒烟二所{tag}")
        r = client.get("/api/v2/projects", headers=owner["headers"])
        must("1", "建用户并登录（注册→审批→登录取 token）",
             r.status_code == 200, f"登录态不可用: {r.status_code} {r.text[:120]}")

        # 2 建项目
        project_name = f"冒烟项目{tag}"
        r = client.post("/api/v2/projects", json={"name": project_name},
                        headers=owner["headers"])
        must("2", "建项目", r.status_code == 200, f"{r.status_code} {r.text[:160]}")
        pid = r.json()["project"]["id"]

        # 3 建点位（带经纬度）
        r = client.post(f"/api/v2/projects/{pid}/points",
                        json={"lat": 30.1234567, "lng": 103.7654321, "note_name": "坡脚"},
                        headers=owner["headers"])
        must("3", "建点位（带经纬度，编号自动生成）", r.status_code == 200,
             f"{r.status_code} {r.text[:160]}")
        point = r.json()["point"]
        pt_id, pt_code = point["id"], point["code"]
        check("3b 编号前缀取项目简称且序号自 1", pt_code == f"{project_name[:2]}-01", pt_code)
        check("3c 坐标 6 位小数入库", (point["lat"], point["lng"]) == (30.123457, 103.765432),
              str((point["lat"], point["lng"])))

        # 4 点位列表含最近判别等级字段
        r = client.get(f"/api/v2/projects/{pid}/points", headers=owner["headers"])
        must("4", "点位列表可读", r.status_code == 200, r.text[:160])
        rows = r.json()["points"]
        p0 = next(p for p in rows if p["id"] == pt_id)
        check("4b 列表含 last_urgency/task_count 字段（未判别 ''/0）",
              p0.get("last_urgency") == "" and p0.get("task_count") == 0
              and "last_urgency" in p0, str(p0))

        # 5 创建判别任务（挂 point_id + 标签）
        r = client.post("/api/v2/analysis-tasks",
                        json={"image_hashes": ["smoke" + uuid.uuid4().hex[:12] + "0" * 47],
                              "project_id": pid, "point_id": pt_id,
                              "tags": ["坡脚", "危岩"]},
                        headers=owner["headers"])
        must("5", "创建判别任务（挂 point_id + 标签）", r.status_code == 200,
             f"{r.status_code} {r.text[:200]}")
        task = r.json()
        task_id = task["task_id"]
        _created_tids.append(task_id)
        check("5b 任务落 point_id 且标签去重写入",
              task.get("point_id") == pt_id and task.get("record", {}).get("tags") == ["坡脚", "危岩"],
              str(task)[:200])

        # 6 判别人本人修改记录成功
        rec_url = f"/api/v2/analysis-tasks/{task_id}/record"
        r = client.patch(rec_url, json={"urgency": "E3", "hazard": "危岩",
                                        "description": "坡脚岩体破碎", "cause_summary": "节理发育",
                                        "plan_summary": "设置警戒", "cost_digest": "5~8万",
                                        "tags": ["坡脚", "危岩"]},
                         headers=owner["headers"])
        must("6", "判别人本人修改记录成功", r.status_code == 200 and r.json().get("changed") is True,
             f"{r.status_code} {r.text[:200]}")
        check("6b 修改响应不含修改痕迹字段（D13）",
              all(w not in r.text for w in ("修改次数", "修改历史", "revision")), r.text[:200])

        # 7 生效链路（列表 last_urgency / 任务 record / 点位记录三面一致）
        lst = client.get(f"/api/v2/projects/{pid}/points", headers=owner["headers"]).json()
        p1 = next(p for p in lst["points"] if p["id"] == pt_id)
        got_rec = client.get(f"/api/v2/analysis-tasks/{task_id}",
                             headers=owner["headers"]).json()["record"]
        detail = client.get(f"/api/v2/projects/{pid}/points/{pt_id}",
                            headers=owner["headers"]).json()
        check("7 生效链路三面一致（last_urgency / record / 点位记录 = E3）",
              p1.get("last_urgency") == "E3" and got_rec.get("urgency") == "E3"
              and detail["records"][0]["urgency"] == "E3",
              f"{p1.get('last_urgency')} / {got_rec.get('urgency')} / "
              f"{detail['records'][0]['urgency']}")

        # 8 他人修改 403（经邀请链路入会）
        r = client.post(f"/api/v2/projects/{pid}/invitations",
                        json={"user_id": other["uid"]}, headers=owner["headers"])
        must("8", "邀请他人入会（为越权用例准备成员身份）", r.status_code == 200,
             f"{r.status_code} {r.text[:160]}")
        iid = r.json()["invitation"]["id"]
        r = client.post(f"/api/v2/invitations/{iid}/accept", headers=other["headers"])
        check("8b 接受邀请成功", r.status_code == 200, f"{r.status_code} {r.text[:160]}")
        r = client.patch(rec_url, json={"urgency": "E1"}, headers=other["headers"])
        check("8c 他人（项目成员）修改记录 → 403", r.status_code == 403,
              f"{r.status_code} {r.text[:160]}")
        r = client.patch(f"/api/v2/analysis-tasks/{task_id}/record",
                         json={"urgency": "E1"}, headers={})
        check("8d 无令牌修改 → 401", r.status_code == 401, f"{r.status_code} {r.text[:160]}")

        # 9 时间/判别人不可改
        r1 = client.patch(rec_url, json={"owner_uid": other["uid"]}, headers=owner["headers"])
        r2 = client.patch(rec_url, json={"created_at": "2026-01-01T00:00:00+0800"},
                          headers=owner["headers"])
        check("9 固有属性（owner_uid / created_at）不可改 → 400",
              r1.status_code == 400 and r2.status_code == 400,
              f"{r1.status_code}/{r2.status_code} {r1.text[:100]}")

        # 10 筛选：标签 / 判别人 / 点位 / 时间
        list_url = f"/api/v2/projects/{pid}/records"
        today = time.strftime("%Y-%m-%d")
        f_tag = client.get(list_url + "?tag=坡脚", headers=owner["headers"]).json()
        f_owner = client.get(list_url + f"?owner_uid={owner['uid']}",
                             headers=owner["headers"]).json()
        f_point = client.get(list_url + f"?point_id={pt_id}",
                             headers=owner["headers"]).json()
        f_date = client.get(list_url + f"?date_from={today}&date_to={today}",
                            headers=owner["headers"]).json()
        f_miss = client.get(list_url + "?tag=不存在的标签", headers=owner["headers"]).json()
        f_other = client.get(list_url + f"?owner_uid={other['uid']}",
                             headers=owner["headers"]).json()
        ok = all(task_id in {x["task_id"] for x in f["records"]}
                 for f in (f_tag, f_owner, f_point, f_date))
        check("10 四类筛选（标签/判别人/点位/时间）均命中该记录", ok,
              f"{[f['total'] for f in (f_tag, f_owner, f_point, f_date)]}")
        check("10b 不命中筛选与未产出记录的判别人 → 0",
              f_miss["total"] == 0 and f_other["total"] == 0,
              f"{f_miss['total']}/{f_other['total']}")

        # 11 导出 xlsx（openpyxl 实开 + 13 列表头逐字）
        r = client.get(f"/api/v2/projects/{pid}/records/export.xlsx?tag=坡脚",
                       headers=owner["headers"])
        must("11", "导出接口返回 xlsx", r.status_code == 200 and
             r.headers.get("content-type", "").startswith(
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
             f"{r.status_code} {r.headers.get('content-type')}")
        rows = _xlsx_rows(r.content)
        record_routes = sys.modules.get("record_routes")
        cols_impl = list(record_routes.EXPORT_COLUMNS) if record_routes else None
        check("11b 表头逐字 == 13 列 + 末列「备注」（脚本常量与后端常量同源）",
              rows[0] == EXPORT_COLUMNS_LITERAL + ["备注"] and cols_impl == EXPORT_COLUMNS_LITERAL,
              f"{rows[0]}")
        check("11c 行数 = 筛选命中数 + 表头，且含已填字段",
              len(rows) - 1 == f_tag["total"] == 1
              and rows[1][6] == "坡脚、危岩" and rows[1][7] == "E3",
              f"rows={len(rows) - 1} total={f_tag['total']} row={rows[1] if len(rows) > 1 else None}")
        check("11d 无「修改次数/最近修改人」列", all(
            w not in rows[0] for w in ("修改次数", "最近修改人")), str(rows[0]))

        # 12 点位重命名（仅建点人）
        r_other = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                               json={"note_name": "越权改名"}, headers=other["headers"])
        r_self = client.patch(f"/api/v2/projects/{pid}/points/{pt_id}",
                              json={"note_name": "坡脚(冒烟)"}, headers=owner["headers"])
        check("12 点位重命名：建点人 200、他人 403",
              r_self.status_code == 200 and r_self.json()["point"]["note_name"] == "坡脚(冒烟)"
              and r_other.status_code == 403,
              f"{r_self.status_code}/{r_other.status_code} {r_other.text[:100]}")

        # 13 点位废弃（状态变化、记录仍在）
        r_other = client.post(f"/api/v2/projects/{pid}/points/{pt_id}/abandon",
                              headers=other["headers"])
        r_self = client.post(f"/api/v2/projects/{pid}/points/{pt_id}/abandon",
                             headers=owner["headers"])
        r_again = client.post(f"/api/v2/projects/{pid}/points/{pt_id}/abandon",
                              headers=owner["headers"])
        after = client.get(f"/api/v2/projects/{pid}/points/{pt_id}",
                           headers=owner["headers"]).json()
        check("13 点位废弃：他人 403、建点人 200、重复 409",
              r_other.status_code == 403 and r_self.status_code == 200
              and r_again.status_code == 409,
              f"{r_other.status_code}/{r_self.status_code}/{r_again.status_code}")
        check("13b 废弃后状态变化且记录仍在（task_count/records 不变）",
              r_self.json()["point"]["status"] == "abandoned"
              and after["point"]["status"] == "abandoned"
              and after["point"]["task_count"] == 1 and after["total"] == 1,
              str({"status": after["point"]["status"], "total": after["total"]}))

        # 14 邀请搜索（姓名单字模糊 / 部门筛选 / 无手机号字段）
        search_url = "/api/v2/users/search"
        q_char = other["display_name"][3]           # 唯一 tag 的首字符（单字模糊）
        r = client.get(search_url,
                       params={"q": q_char, "project_id": pid}, headers=owner["headers"])
        must("14", "邀请搜索（单字模糊 + project_id 三态）", r.status_code == 200,
             f"{r.status_code} {r.text[:160]}")
        users = r.json()["users"]
        hit = next((u for u in users if u["user_id"] == other["uid"]), None)
        check("14b 单字模糊命中本人且 member_status=joined", hit and
              hit["member_status"] == "joined", str(hit))
        check("14c 结果无手机号字段且响应全文无 phone", all("phone" not in u for u in users)
              and "phone" not in r.text, r.text[:200])
        r = client.get(search_url, params={"q": q_char, "department": other["department"]},
                       headers=owner["headers"])
        dept_users = r.json()["users"]
        check("14d 部门筛选只留同部门（含目标用户、不含他人）",
              dept_users and all(u["department"] == other["department"] for u in dept_users)
              and any(u["user_id"] == other["uid"] for u in dept_users)
              and not any(u["user_id"] == owner["uid"] for u in dept_users),
              str([(u["user_id"], u["department"]) for u in dept_users]))
    except SystemExit as e:
        print(str(e), flush=True)
    except Exception as e:  # noqa: BLE001 - 冒烟脚本：任何未预期异常都算失败
        check("未预期异常", False, f"{type(e).__name__}: {e}")
    finally:
        # 收尾：删掉本次任务的 JSON（临时目录内；双保险）并汇总
        for tid in _created_tids:
            try:
                p = (_tmp_root / "runtime" / "tasks" / f"{tid}.json") if _tmp_root else None
                if p and p.exists():
                    p.unlink()
            except OSError:
                pass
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
