"""
13_backend/project_routes.py - 项目/成员/转让接口（W3/方案 7.2 项目与成员两表）

路由（全部前缀 /api/v2，经 _auth_v2+_require_task_access 两条契约 guard）：
- POST   /projects                      建项目（自建 owner 成员行）
- GET    /projects                      我的项目列表（scope=all|owner|member）
- GET    /projects/{pid}                项目详情（project/my_role/members/stats）
- PATCH  /projects/{pid}                改名/描述/归档恢复/invite_policy/转让 transfer_to
- DELETE /projects/{pid}                软删（保留期 restore 见后续票）
- GET    /projects/{pid}/members        成员列表
- PATCH  /projects/{pid}/members/{uid}  {role:'owner'} 等价转让（【补缺 #R18】）
- DELETE /projects/{pid}/members/{uid}  移出成员（owner 不可移出 → 409；移出自己
                                       仅 owner/admin 管理面可达 → 409，member 先 403）
- POST   /projects/{pid}/leave          退出项目（owner → 409）
- GET    /projects/{pid}/tasks          项目记录列表（读 project_tasks 索引不扫盘）
- GET    /my-tasks                      个人空间记录列表（【补缺 #R9】，评审2#R14）

权限判定全部经 project_auth（唯一入口）；错误码按方案 7.1【评审修订 #5】：
不可见 → 404、可见不允许 → 403、状态冲突 → 409、参数非法 → 400。
"""
from __future__ import annotations

import sys as _sys
from importlib import util as _u
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request

if _sys.modules.get("project_auth") is not None:
    _pa = _sys.modules["project_auth"]
else:
    _spec = _u.spec_from_file_location(
        "project_auth", str(Path(__file__).resolve().parent / "project_auth.py"))
    _pa = _u.module_from_spec(_spec)
    _sys.modules["project_auth"] = _pa
    _spec.loader.exec_module(_pa)


router = APIRouter(
    prefix="/api/v2", tags=["v2-projects"],
    dependencies=[Depends(_pa._auth_v2), Depends(_pa._require_task_access)])


def _payload_obj(payload: Any, allowed: set) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown fields: {sorted(unknown)}")
    return payload


def _member_view(pid: int, uid: int) -> Dict[str, Any]:
    for m in _pa.list_members(pid):
        if int(m.get("user_id") or 0) == int(uid):
            return m
    return {"user_id": int(uid), "role": "member"}


# ====== 项目 ======

@router.post("/projects")
async def create_project(request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """建项目（方案 7.2）：{name, description?} → {project}；自建 project_members(owner)。
    name 2-50 字、description ≤500（4.2 字段要点）；同一 owner 不可重名 → 409。"""
    caller = _pa.current_user(request)
    _payload_obj(payload, {"name", "description"})
    project = _pa.create_project(caller["uid"], payload.get("name"), payload.get("description"))
    return {"project": project}


@router.get("/projects")
async def list_projects(request: Request, scope: str = "all", limit: Optional[int] = None,
                        offset: int = 0, order: str = "") -> Dict[str, Any]:
    """我的项目列表（方案 7.2）：?scope=all|owner|member&limit=&offset=&order=，
    出参 {total, projects:[{id,name,status,my_role,owner_name,member_count,
    task_count,point_count,short_name,members_preview,last_task_at}]}；默认
    last_task_at 倒序（【补缺 #R32】）。point_count=项目点位数、short_name=点位
    编号前缀（W1/定稿① L57-60 与§三③ L91 的③屏编号预览取数面，
    project_auth.list_projects 为出参唯一定义处）；members_preview=前 3 位
    active 成员展示名（【补缺 #R50】）。"""
    caller = _pa.current_user(request)
    return _pa.list_projects(caller["uid"], scope=scope, limit=limit, offset=offset, order=order)


@router.get("/projects/{pid}")
async def get_project(request: Request, pid: int) -> Dict[str, Any]:
    """项目详情（方案 7.2）：{project, my_role, members, stats}；stats 定死
    {task_count, member_count, last_task_at, open_invites}（【补缺 #R51】，
    open_invites 随邀请票落地前恒 0）。非成员/软删 → 404。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    return _pa.project_detail(pid, caller["uid"])


@router.patch("/projects/{pid}")
async def patch_project(request: Request, pid: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    """改项目（方案 7.2）：{name?, description?, status?, transfer_to?, invite_policy?}。
    owner/admin 可调（member → 403）；status 仅 active/archived（软删走 DELETE）；
    archived 项目只放行「置回 active」（状态机），其余写 → 403；
    transfer_to=转让（目标须 active 成员且非现任 owner，否则 400/409，决策 #51）。
    混传（{name,…,transfer_to}）先预检转让目标再写任何字段（评审2#R2），且字段
    更新与转让走 apply_project_patch 单事务（评审3#2）：转让遇并发换主/目标
    并发退出失败时已写字段整体回滚，不留半请求态。"""
    caller = _pa.current_user(request)
    _payload_obj(payload, {"name", "description", "status", "transfer_to", "invite_policy"})
    row = _pa.get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    # 身份先于值（错误序契约：403 优先于 400）；归档项目只放行「置回 active」
    unarchive = ("status" in payload and payload.get("status") == "active"
                 and row["status"] == "archived" and set(payload) <= {"status"})
    _pa.require_project_admin(caller["uid"], pid, allow_archived=unarchive)
    fields = dict(payload)
    transfer_to = fields.pop("transfer_to", None)
    if transfer_to is not None:
        _pa.check_transfer_target(pid, transfer_to)   # 写前预检（评审2#R2）
    if fields or transfer_to is not None:
        project = _pa.apply_project_patch(pid, caller["uid"], fields, transfer_to)
    else:
        project = _pa._project_row_out(row)
    return {"project": project}


@router.delete("/projects/{pid}")
async def delete_project(request: Request, pid: int) -> Dict[str, Any]:
    """软删项目（方案 7.2/4.6）：{ok:true, deleted:1}；owner/admin（member → 403）；
    保留 30 天可由 admin restore（【补缺 #R25】治理接口登记后续票）。重复删除
    幂等（云端实测反馈①）：创建者/admin 对已软删项目重复 DELETE 仍 200；
    其余调用者维持 404 不可见口径。软删后：列表不含、成员访问 404、pending
    邀请置 revoked；点位/记录数据保留可审计。"""
    caller = _pa.current_user(request)
    return _pa.soft_delete_project(pid, caller["uid"])


# ====== 成员 ======

@router.get("/projects/{pid}/members")
async def list_members(request: Request, pid: int, limit: Optional[int] = None,
                       offset: int = 0, include_pending: int = 0) -> Dict[str, Any]:
    """成员列表（方案 7.2 + W4 收口/定稿 §四⑨ L193-194）：{total, members:[{user_id,
    username, display_name, org, department, role, role_label, joined_at, status}]}
    （org/department 单位展示【补缺 #R13】；仅 active 成员行；role_label='创建者'/'成员'）。
    `?include_pending=1` → 追加 `pending:[{user_id, display_name, department, username,
    invitation_id, invited_at}]`（该项目**未过期** pending 邀请=⑨「待接受」条目；
    读取前惰性过期）——**不传该参数时出参保持原样**（既有调用方零感知）。
    非成员/软删 → 404（权限矩阵：查看成员列表=项目成员）。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    members = _pa.list_members(pid)
    total = len(members)
    if limit is not None:
        members = members[int(offset or 0):int(offset or 0) + int(limit)]
    out: Dict[str, Any] = {"total": total, "members": members}
    if include_pending:
        # W4 收口：⑨ 屏「待接受」条目（定稿 L194）；不传参数时出参不变
        out["pending"] = _pa.list_pending_invites(pid)
    return out


@router.patch("/projects/{pid}/members/{uid}")
async def patch_member(request: Request, pid: int, uid: int,
                       payload: Dict[str, Any]) -> Dict[str, Any]:
    """转让承载二（方案 7.2【补缺 #R18】）：MVP 仅接受 {role:'owner'} 且语义等价
    transfer_to（走 4.4 转让事务）；其余 role 取值/未知字段 → 400；仅 owner/admin
    可调（member → 403，防自我提权）。"""
    caller = _pa.current_user(request)
    _payload_obj(payload, {"role"})
    if payload.get("role") != "owner":
        raise HTTPException(status_code=400,
                            detail="only role='owner' (transfer) is supported in MVP")
    _pa.require_project_admin(caller["uid"], pid, allow_archived=False)
    project = _pa.transfer_owner(pid, uid, caller["uid"])
    return {"member": _member_view(int(project["id"]), uid), "project": project}


@router.delete("/projects/{pid}/members/{uid}")
async def delete_member(request: Request, pid: int, uid: int) -> Dict[str, Any]:
    """移出成员（方案 7.2【补缺 #R3】）：status='removed'；uid==owner 或 uid==调用者
    → 409（owner 不可被移出/不可移出自己，admin 移出 owner 前须先转让）；
    目标非 active 成员 → 404；archived 项目只读 → 403（写操作全拒，状态机）。"""
    caller = _pa.current_user(request)
    _pa.require_project_admin(caller["uid"], pid, allow_archived=False)
    return _pa.remove_member(pid, uid, caller["uid"])


@router.post("/projects/{pid}/leave")
async def leave_project(request: Request, pid: int) -> Dict[str, Any]:
    """退出项目（方案 7.2）：owner → 409（须先转让或删除，决策 #51）；
    非 active 成员 → 404。退出只改调用者自身成员行（active→left），归档项目
    亦放行（矩阵「退出项目 member✓」无 archived 例外）。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    return _pa.leave_project(pid, caller["uid"])


# ====== 项目内记录（读 project_tasks 索引，决策 #12） ======

@router.get("/projects/{pid}/tasks")
async def list_project_tasks(request: Request, pid: int, status: str = "",
                             limit: Optional[int] = None, offset: int = 0,
                             order: str = "") -> Dict[str, Any]:
    """项目记录列表（方案 7.2【补缺 #R33】/决策 #12）：读 project_tasks 归属索引的
    结构化摘要列，**不扫 17_运行数据/tasks 盘**；?status= 逗号多值过滤；
    ?order=created_at_desc|asc；分页 limit/offset + total。非成员/软删 → 404。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    statuses: List[str] = [s.strip() for s in str(status or "").split(",") if s.strip()]
    return _pa.list_project_tasks(pid, statuses, limit=limit, offset=offset, order=order)


@router.get("/my-tasks")
async def my_tasks(request: Request, status: str = "", limit: Optional[int] = None,
                   offset: int = 0, order: str = "") -> Dict[str, Any]:
    """个人空间记录列表（方案 7.2【补缺 #R9】，评审2#R14）：只列调用者名下
    project_id IS NULL 的记录（他人调用只返回自己名下）；出参同
    GET /projects/{pid}/tasks（含 finalized）；?status= 逗号多值；
    ?order=created_at_desc|asc；分页 limit/offset + total。"""
    caller = _pa.current_user(request)
    statuses: List[str] = [s.strip() for s in str(status or "").split(",") if s.strip()]
    return _pa.list_my_tasks(caller["uid"], statuses, limit=limit, offset=offset, order=order)


def mount_project_routes(app) -> None:
    app.include_router(router)
