#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""16_scripts/smoke_v2_project_flow.py - V2 项目全链路端到端冒烟（FastAPI TestClient）

用例旅程（工单 W6 后回归口径，覆盖 W2/W3/W4/W5 落地能力的联通性）：
  登录/注册审批 → 创建项目 → 邀请成员并接受 → 项目内创建识别任务 →
  任务状态推进（QUEUED→PENDING_REVIEW→COMPLETED，含 RETURNED 打回环）→
  提交复核 → 出具结论（owner pass）→ 记录列表可见性（成员可见、非成员 404）→
  越权用例（member 写 verdict 403、伪造 COMPLETED 被拒：create 400 / PATCH 403）。

约束：
- 模型调用打桩：全程仅走规则化端点（summary/professional-report 为服务端
  派生占位，app_v2.py:529/:557），并以 socket 守卫断言旅程内零出网连接
  （不耗真实额度、不触真实模型密钥）。
- 不依赖外部服务与真实密钥：users/audit 库落 tempfile（GEA_USERS_DB /
  GEA_AUDIT_DB，auth_module.py:23 与 app_v2._audit_db 的 env 口径），令牌
  密钥用一次性随机 GEA_TOKEN_SECRET，admin 账号由 init_db 以 ADMIN_USERNAME/
  ADMIN_PASSWORD 种子。
- 可重复执行：任务 JSON 落 17_运行数据/tasks/（path_safety 无数据根 env），
  脚本 finally 逐个清点删除；临时目录 atexit 回收。重复运行互不干扰。

用法：python 16_scripts/smoke_v2_project_flow.py [-v]
退出码：0=全部通过；1=存在失败项。
"""
from __future__ import annotations

import argparse
import atexit
import os
import shutil
import socket
import sys
import tempfile
import traceback
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:   # Windows 控制台 GBK 下 ✓/✗ 防编码崩
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

# ====== 1) 隔离环境（必须先于 app 装载设置 env） ======
_TMP = Path(tempfile.mkdtemp(prefix="gea_smoke_"))
atexit.register(shutil.rmtree, str(_TMP), ignore_errors=True)
os.environ["GEA_USERS_DB"] = str(_TMP / "users.db")
os.environ["GEA_AUDIT_DB"] = str(_TMP / "audit.sqlite")
os.environ["GEA_TOKEN_SECRET"] = "smoke-only-secret-" + uuid.uuid4().hex
os.environ["ADMIN_USERNAME"] = "smoke_admin"
os.environ["ADMIN_PASSWORD"] = "Smoke-Admin#2026"
os.environ.setdefault("GEA_WX_STUB", "1")           # 微信登录走打桩（9.6 不出网）
os.environ.pop("GEA_WX_SECRET", None)
os.environ.pop("GEA_WX_APPID", None)

from importlib import util as _u   # noqa: E402

_spec = _u.spec_from_file_location("smoke_app", str(ROOT / "13_backend" / "app.py"))
app_mod = _u.module_from_spec(_spec)
sys.modules["smoke_app"] = app_mod
_spec.loader.exec_module(app_mod)

from fastapi.testclient import TestClient   # noqa: E402

client = TestClient(app_mod.app)
TASK_DIR = ROOT / "17_运行数据" / "tasks"
created_task_files: list[Path] = []


class NetGuard:
    """socket 守卫：旅程内任何**非回环**出网连接尝试都计数并拒绝（零外网证明）。

    回环（127.0.0.1/::1）放行——TestClient/ProactorEventLoop 的自管道属进程内
    机制，不是外呼；模型/API 域名等真实外连一律计数+阻断。"""

    def __init__(self) -> None:
        self.attempts = 0
        self._orig = None

    @staticmethod
    def _host_of(address) -> str:
        if isinstance(address, tuple) and address:
            return str(address[0] or "")
        return str(address or "")

    def __enter__(self):
        self._orig = socket.socket.connect
        orig = self._orig
        guard = self

        def _guarded(sock, address):
            host = guard._host_of(address)
            if host in ("127.0.0.1", "::1", "localhost") or host.startswith("127."):
                return orig(sock, address)      # 回环：放行，不计出网
            guard.attempts += 1
            raise OSError(f"smoke guard: outbound connect blocked -> {address!r}")

        socket.socket.connect = _guarded
        return self

    def __exit__(self, *exc):
        socket.socket.connect = self._orig
        return False


RESULTS: list[tuple[bool, str, str]] = []


def step(no: int, name: str, fn):
    """执行一个冒烟步骤：✓/✗ 逐项打印，失败不中断后续（依赖缺失自然连带失败）。"""
    label = f"{no:>2}. {name}"
    try:
        detail = fn()
        RESULTS.append((True, label, detail or ""))
        print(f"  ✓ {label}" + (f"  —— {detail}" if detail else ""))
    except Exception as e:  # noqa: BLE001
        RESULTS.append((False, label, f"{type(e).__name__}: {e}"))
        print(f"  ✗ {label}  —— {type(e).__name__}: {e}")
        if "-v" in sys.argv or "--verbose" in sys.argv:
            traceback.print_exc()


def hdr(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


def jget(r, *keys, default=None):
    d = r.json()
    for k in keys:
        if isinstance(d, dict) and k in d:
            d = d[k]
        else:
            return default
    return d


# ====== 2) 冒烟旅程 ======

def run_journey(guard: NetGuard) -> None:
    ctx: dict = {}

    # ---- 登录/注册审批 ----
    def _register():
        names = {}
        for role in ("owner", "member", "outsider"):
            uname = f"smoke_{role}_" + uuid.uuid4().hex[:6]
            r = client.post("/auth/register", json={
                "username": uname, "password": "Smoke-User#2026",
                "display_name": f"冒烟{role}"})
            assert r.status_code == 200 and r.json().get("ok") is True, r.text
            names[role] = uname
        ctx["names"] = names
        return f"3 账号注册成功（pending 待审）：{', '.join(names.values())}"

    step(1, "注册 owner/member/outsider（进入 pending 待审）", _register)

    def _admin_approve():
        r = client.post("/auth/login", json={
            "username": os.environ["ADMIN_USERNAME"],
            "password": os.environ["ADMIN_PASSWORD"]})
        assert r.status_code == 200 and r.json().get("ok") is True, r.text
        ctx["admin_token"] = r.json()["data"]["token"]
        r = client.get("/admin/approval", headers=hdr(ctx["admin_token"]))
        assert r.status_code == 200, r.text
        pending = {u["username"]: u["id"] for u in r.json().get("users", [])}
        for role, uname in ctx["names"].items():
            assert uname in pending, f"{uname} 不在待审列表：{sorted(pending)}"
            r = client.post(f"/admin/users/{pending[uname]}/approve",
                            headers=hdr(ctx["admin_token"]))
            assert r.status_code == 200 and r.json().get("ok") is True, r.text
            ctx[f"uid_{role}"] = pending[uname]
        return f"admin 审批通过 3 账号（uid: {ctx['uid_owner']}/{ctx['uid_member']}/{ctx['uid_outsider']}）"

    step(2, "admin 登录并审批通过 3 账号", _admin_approve)

    def _login_all():
        for role in ("owner", "member", "outsider"):
            r = client.post("/auth/login", json={
                "username": ctx["names"][role], "password": "Smoke-User#2026"})
            assert r.status_code == 200 and r.json().get("ok") is True, r.text
            ctx[f"token_{role}"] = r.json()["data"]["token"]
        # 负例：错误密码登录被拒
        r = client.post("/auth/login", json={
            "username": ctx["names"]["owner"], "password": "wrong-pass"})
        assert r.json().get("ok") is False, r.text
        return "3 账号登录取 token；错密码登录被拒（ok=false）"

    step(3, "三账号登录成功；错误密码登录被拒", _login_all)

    # ---- 创建项目 ----
    def _create_project():
        r = client.post("/api/v2/projects", json={"name": "冒烟项目-" + uuid.uuid4().hex[:6]},
                        headers=hdr(ctx["token_owner"]))
        assert r.status_code == 200, r.text
        pid = jget(r, "project", "id")
        assert pid, r.text
        ctx["pid"] = int(pid)
        return f"project_id={ctx['pid']}"

    step(4, "owner 创建项目", _create_project)

    # ---- 邀请成员并接受 ----
    def _invite_and_accept():
        r = client.post(f"/api/v2/projects/{ctx['pid']}/invitations",
                        json={"user_id": ctx["uid_member"]}, headers=hdr(ctx["token_owner"]))
        assert r.status_code == 200, r.text
        inv = r.json().get("invitation", {})
        assert inv.get("status") == "pending" and inv.get("invitee", {}).get("user_id") == ctx["uid_member"], inv
        ctx["iid"] = inv["id"]
        # member 查收邀请
        r = client.get("/api/v2/invitations", headers=hdr(ctx["token_member"]))
        assert r.status_code == 200 and r.json().get("total", 0) >= 1, r.text
        # member 接受
        r = client.post(f"/api/v2/invitations/{ctx['iid']}/accept",
                        headers=hdr(ctx["token_member"]))
        assert r.status_code == 200, r.text
        # 入会确认
        r = client.get(f"/api/v2/projects/{ctx['pid']}", headers=hdr(ctx["token_member"]))
        assert r.status_code == 200, r.text
        my_role = r.json().get("my_role") or (r.json().get("project") or {}).get("my_role")
        assert my_role == "member", r.text
        return f"invitation#{ctx['iid']} pending→accepted；member my_role=member"

    step(5, "owner 邀请 member → member 查收并接受入会", _invite_and_accept)

    # ---- 项目内创建识别任务 ----
    def _create_tasks():
        h1 = uuid.uuid4().hex + "0" * 32   # 64 位合成哈希（不落上传文件，零物理图）
        h2 = uuid.uuid4().hex + "1" * 32
        for tag, h in (("t1", h1), ("t2", h2)):
            r = client.post("/api/v2/analysis-tasks", json={
                "image_hashes": [h], "project_id": ctx["pid"],
                "metadata": {"user_question": f"冒烟识别-{tag}：坡面危岩排查"}},
                headers=hdr(ctx["token_member"]))
            assert r.status_code == 200, r.text
            task = r.json()
            assert task["status"] == "QUEUED" and task["owner_uid"] == ctx["uid_member"], task
            assert task["project_id"] == ctx["pid"], task
            ctx[tag] = task["task_id"]
            created_task_files.append(TASK_DIR / f"{task['task_id']}.json")
        # 越权③：create 伪造 COMPLETED → 400（状态服务端管控，决策 #43）
        r = client.post("/api/v2/analysis-tasks", json={
            "image_hashes": [uuid.uuid4().hex + "2" * 32], "project_id": ctx["pid"],
            "status": "COMPLETED", "metadata": {}},
            headers=hdr(ctx["token_member"]))
        assert r.status_code == 400, r.text
        return f"t1={ctx['t1']} t2={ctx['t2']}（QUEUED）；伪造 status=COMPLETED 创建 → 400"

    step(6, "member 项目内创建识别任务 ×2；伪造 COMPLETED 创建被拒", _create_tasks)

    # ---- 任务状态推进：submit ----
    def _submit_t1():
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t1']}/submit",
                        headers=hdr(ctx["token_member"]))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "PENDING_REVIEW" and body["review"]["round"] == 1, body
        return "t1: QUEUED → PENDING_REVIEW（round=1 留痕）"

    step(7, "member 提交复核（submit）→ PENDING_REVIEW", _submit_t1)

    # ---- 越权用例①：member 写 verdict ----
    def _member_verdict_403():
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t1']}/review",
                        json={"verdict": "pass"}, headers=hdr(ctx["token_member"]))
        assert r.status_code == 403, r.text
        return "member POST review → 403（manage 仅 owner/admin，决策 #26）"

    step(8, "越权：member 写 verdict → 403", _member_verdict_403)

    # ---- 出具结论：owner pass ----
    def _owner_pass_t1():
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t1']}/review",
                        json={"verdict": "pass", "comment": "冒烟通过"},
                        headers=hdr(ctx["token_owner"]))
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "COMPLETED" and r.json()["review"]["verdict"] == "pass", r.text
        # 结论唯一落 review_records：history finalized=true
        r = client.get(f"/api/v2/analysis-tasks/{ctx['t1']}/review-history",
                       headers=hdr(ctx["token_owner"]))
        assert r.status_code == 200 and r.json().get("finalized") is True, r.text
        # pass 锁：定稿后不可再 submit → 409
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t1']}/submit",
                        headers=hdr(ctx["token_member"]))
        assert r.status_code == 409, r.text
        return "t1: PENDING_REVIEW → COMPLETED；finalized=true；重复 submit → 409（pass 锁）"

    step(9, "owner 出具结论 pass → COMPLETED（finalized；pass 锁 409）", _owner_pass_t1)

    # ---- RETURNED 打回环（t2）----
    def _return_loop_t2():
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t2']}/submit",
                        headers=hdr(ctx["token_member"]))
        assert r.status_code == 200 and r.json()["status"] == "PENDING_REVIEW", r.text
        # return 缺 reason → 400（决策 #45）
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t2']}/review",
                        json={"verdict": "return"}, headers=hdr(ctx["token_owner"]))
        assert r.status_code == 400, r.text
        # 带 reason → RETURNED
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t2']}/review",
                        json={"verdict": "return", "reason": "冒烟：补清晰裂缝照"},
                        headers=hdr(ctx["token_owner"]))
        assert r.status_code == 200 and r.json()["status"] == "RETURNED", r.text
        # RETURNED 可再 submit（不入 pass 锁）→ round=2 → pass → COMPLETED
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t2']}/submit",
                        headers=hdr(ctx["token_member"]))
        assert r.status_code == 200 and r.json()["review"]["round"] == 2, r.text
        r = client.post(f"/api/v2/analysis-tasks/{ctx['t2']}/review",
                        json={"verdict": "pass"}, headers=hdr(ctx["token_owner"]))
        assert r.status_code == 200 and r.json()["status"] == "COMPLETED", r.text
        return "t2: submit→return(RETURNED)→再 submit(round2)→pass(COMPLETED)"

    step(10, "状态推进 RETURNED 打回环（t2 全环走通）", _return_loop_t2)

    # ---- 记录列表可见性 ----
    def _visibility():
        for role, token in (("member", ctx["token_member"]), ("owner", ctx["token_owner"])):
            r = client.get(f"/api/v2/projects/{ctx['pid']}/tasks", headers=hdr(token))
            assert r.status_code == 200, (role, r.text)
            total = jget(r, "total", default=0)
            assert total >= 2, (role, r.text)
        # 非成员 → 404（决策 #16 不可见优先）
        r = client.get(f"/api/v2/projects/{ctx['pid']}/tasks", headers=hdr(ctx["token_outsider"]))
        assert r.status_code == 404, r.text
        r = client.get(f"/api/v2/analysis-tasks/{ctx['t1']}", headers=hdr(ctx["token_outsider"]))
        assert r.status_code == 404, r.text
        return "项目任务列表：member/owner 200（total≥2）；outsider 404；任务详情 outsider 404"

    step(11, "记录列表可见性：成员可见、非成员 404", _visibility)

    # ---- 越权用例②：伪造 COMPLETED 被拒 ----
    def _forge_completed_rejected():
        # PATCH status 白名单外仅放 CANCELLED：COMPLETED → 403（封死绕过复核闸门）
        r = client.patch(f"/api/v2/analysis-tasks/{ctx['t2']}/status",
                         json={"status": "COMPLETED"}, headers=hdr(ctx["token_owner"]))
        assert r.status_code == 403, r.text
        r = client.patch(f"/api/v2/analysis-tasks/{ctx['t2']}/status",
                         json={"status": "COMPLETED"}, headers=hdr(ctx["token_member"]))
        assert r.status_code == 403, r.text
        # 状态未被伪造改写
        r = client.get(f"/api/v2/analysis-tasks/{ctx['t2']}", headers=hdr(ctx["token_owner"]))
        assert r.status_code == 200 and r.json().get("status") == "COMPLETED", r.text
        # 终态复操作：CANCELLED 也被 409 拒（COMPLETED 已终态）
        r = client.patch(f"/api/v2/analysis-tasks/{ctx['t2']}/status",
                         json={"status": "CANCELLED"}, headers=hdr(ctx["token_owner"]))
        assert r.status_code == 409, r.text
        return "PATCH status COMPLETED（owner/member）→ 403；状态保持 COMPLETED；终态 CANCELLED → 409"

    step(12, "越权：伪造 COMPLETED（PATCH）被拒 403；终态不可取消", _forge_completed_rejected)

    # ---- 摘要/专业报告（服务端派生占位 = 打桩，零模型） ----
    def _report_stub():
        r = client.get(f"/api/v2/analysis-tasks/{ctx['t1']}/summary",
                       headers=hdr(ctx["token_member"]))
        assert r.status_code == 200, r.text
        r = client.get(f"/api/v2/analysis-tasks/{ctx['t1']}/professional-report",
                       headers=hdr(ctx["token_member"]))
        assert r.status_code == 200, r.text
        rep = r.json()
        assert rep.get("task_id") == ctx["t1"], rep.get("task_id")
        return "summary/professional-report 200（服务端派生占位报告）"

    step(13, "摘要/专业报告可取（内置派生占位 = 模型打桩）", _report_stub)

    # ---- 零出网证明 ----
    def _no_network():
        assert guard.attempts == 0, f"旅程内出现 {guard.attempts} 次出网尝试"
        return "socket 守卫计数=0（全程零外网、零真实额度）"

    step(14, "模型调用打桩证明：全程零出网连接", _no_network)


def cleanup() -> int:
    """清点删除本次创建的任务 JSON（17_运行数据 零残留，可重复执行）。"""
    removed = 0
    for p in created_task_files:
        try:
            if p.is_file():
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print("=" * 72)
    print("V2 项目全链路端到端冒烟（TestClient · 模型打桩 · 临时隔离库）")
    print("=" * 72)
    guard = NetGuard()
    try:
        with guard:
            run_journey(guard)
    finally:
        removed = cleanup()
    ok = [r for r in RESULTS if r[0]]
    bad = [r for r in RESULTS if not r[0]]
    print("-" * 72)
    if removed:
        print(f"清理：已删除本次创建的任务 JSON ×{removed}（17_运行数据 零残留）；"
              f"临时库 {TMP_NAME} 已登记 atexit 回收")
    if bad:
        print(f"结果：FAILED {len(ok)}/{len(RESULTS)} 通过，失败项：")
        for _, label, detail in bad:
            print(f"  ✗ {label} —— {detail}")
        return 1
    print(f"结果：PASSED {len(ok)}/{len(RESULTS)} 全部通过")
    return 0


TMP_NAME = _TMP.name


if __name__ == "__main__":
    sys.exit(main())
