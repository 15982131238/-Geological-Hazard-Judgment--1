"""
13_backend/invite_routes.py - 邀请/用户搜索接口（W4/方案 7.2 邀请与搜索两表）

路由（全部前缀 /api/v2，经 _auth_v2+_require_task_access 两条契约 guard）：
- POST   /projects/{pid}/invitations     发起定向邀请（绑定 invitee_id，决策 #5）
- GET    /projects/{pid}/invitations     我发出的（owner/admin 可读，【补缺 #R18】）
- GET    /invitations                    我收到的（出参含 invite_code/status，
                                         【补缺 #R34】）
- GET    /invitations/by-code            按邀请码解析（仅本人 pending 命中，
                                         【补缺 #R34】）
- POST   /invitations/{iid}/accept       接受（invitee_id==uid 且 pending 否则
                                         404/409，决策 #6；无二次审批，决策 #7）
- POST   /invitations/{iid}/reject       拒绝（同 accept 约束）
- DELETE /invitations/{iid}              撤销（owner/admin/inviter，【补缺 #R44】）
- GET    /users/search                   邀请候选搜索（防枚举，决策 #23）

业务与权限判定全部经 project_auth（唯一入口）；用户搜索经 auth_module.
search_users_brief（防枚举口径）。错误码按方案 7.1【评审修订 #5】：不可见 →
404、可见不允许 → 403、状态冲突 → 409、参数非法 → 400、频控超限 → 429。
所有 /api/v2 请求携带 Authorization: Bearer 头。
"""
from __future__ import annotations

import sys as _sys
from importlib import util as _u
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

if _sys.modules.get("project_auth") is not None:
    _pa = _sys.modules["project_auth"]
else:
    _spec = _u.spec_from_file_location(
        "project_auth", str(Path(__file__).resolve().parent / "project_auth.py"))
    _pa = _u.module_from_spec(_spec)
    _sys.modules["project_auth"] = _pa
    _spec.loader.exec_module(_pa)


router = APIRouter(
    prefix="/api/v2", tags=["v2-invites"],
    dependencies=[Depends(_pa._auth_v2), Depends(_pa._require_task_access)])


def _payload_obj(payload: Any, allowed: set) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown fields: {sorted(unknown)}")
    return payload


# ====== 邀请 ======

@router.post("/projects/{pid}/invitations")
def post_invitation(request: Request, pid: int,
                    payload: Dict[str, Any]) -> Dict[str, Any]:
    """发起邀请（方案 7.2）：{user_id, role?} → {invitation}；定向绑定 invitee_id
    （决策 #5）；role 缺省 member、MVP 仅接受 member（【补缺 #R18】）。
    防骚扰（工单 W4③）：拒绝/被移出后 7 天冷却、目标 pending 上限 50、
    expires_at=now+GEA_INVITE_EXPIRE_DAYS 天；频控 429（方案 9.6）。"""
    caller = _pa.current_user(request)
    _payload_obj(payload, {"user_id", "role"})
    if "user_id" not in payload:
        raise HTTPException(status_code=400, detail="user_id required")
    inv = _pa.create_invitation(pid, caller["uid"], payload.get("user_id"),
                                payload.get("role"))
    return inv


@router.get("/projects/{pid}/invitations")
def get_outgoing(request: Request, pid: int, status: str = "",
                 limit: Optional[int] = None,
                 offset: int = 0) -> Dict[str, Any]:
    """我发出的（方案 7.2）：{total, invitations}；仅 owner/admin 可读（member →
    403，【补缺 #R18】）；?status= 逗号多值、?limit=&offset= + total（【补缺 #R32】）。"""
    caller = _pa.current_user(request)
    return _pa.list_outgoing(pid, caller["uid"], status, limit, offset)


@router.get("/invitations")
def get_incoming(request: Request, status: str = "",
                 limit: Optional[int] = None,
                 offset: int = 0) -> Dict[str, Any]:
    """我收到的（方案 7.2）：{total, invitations}；出参含 invite_code/status
    （【补缺 #R34】）；惰性过期后读取。"""
    caller = _pa.current_user(request)
    return _pa.list_incoming(caller["uid"], status, limit, offset)


@router.get("/invitations/by-code")
def get_by_code(request: Request, code: str = Query("")) -> Dict[str, Any]:
    """按邀请码解析（【补缺 #R34】）：{invitation, project}；仅本人 pending 命中
    （非本人/非 pending/码不存在 → 404，唯一索引保证单命中）；缺 code → 400。"""
    caller = _pa.current_user(request)
    return _pa.invitation_by_code(code, caller["uid"])


@router.post("/invitations/{iid}/accept")
def post_accept(request: Request, iid: int) -> Dict[str, Any]:
    """接受（方案 7.2/决策 #6/#7）：invitee_id==token.uid 且 status='pending' 否则
    404；复操作 409；过期 accept → 409（工单 W4③）；accept 落 project_members
    active 行（无二次审批）；项目非 active → 409（【补缺 #R24】）。"""
    caller = _pa.current_user(request)
    return _pa.respond_invitation(iid, caller["uid"], accept=True)


@router.post("/invitations/{iid}/reject")
def post_reject(request: Request, iid: int) -> Dict[str, Any]:
    """拒绝（方案 7.2/决策 #6）：约束同 accept；置 rejected（起算 7 天冷却，
    工单 W4③）。"""
    caller = _pa.current_user(request)
    return _pa.respond_invitation(iid, caller["uid"], accept=False)


@router.delete("/invitations/{iid}")
def delete_invitation(request: Request, iid: int) -> Dict[str, Any]:
    """撤销（方案 7.2【补缺 #R44】）：owner/admin 可撤项目内任意 pending；
    inviter 可撤自己发出的；受邀人自撤 → 403（走 reject）；其余 → 404；
    非 pending 复操作 → 409。"""
    caller = _pa.current_user(request)
    return _pa.revoke_invitation(iid, caller["uid"])


# ====== 用户搜索/部门下拉（防枚举，决策 #23；W4 收口） ======
# 路由：GET /users/search（模糊搜索+部门筛选+三态）、GET /users/departments
# （⑩ 屏部门下拉数据源，W4 增量登记：必须带 project_id，见端点 docstring）

@router.get("/users/search")
def users_search(request: Request,
                 q: str = Query(""),
                 limit: int = 10,
                 department: str = Query(""),
                 project_id: str = Query("")) -> Dict[str, Any]:
    """邀请候选搜索（W4 收口/定稿 D17、§四⑩ L210-217）：
    - **模糊搜索**：display_name / real_name / username 三列 contains（`q='张'`
      即命中所有含「张」的已审批用户，定稿 L212）；q 与 department **同时**为空/纯空白
      → 400（全目录枚举闸门）；**q 为空但 department 非空 → 200**，返回该部门
      全部已审批用户（G2 部门联动，owner 2026-11-15 裁决：枚举面由「全目录」收窄为
      「单部门锚点」，见下方 G2 段）；q 里的 %/_ 转义按字面匹配；
    - `department` 精确匹配 COALESCE(department, org)（定稿 L212 部门下拉）；
    - **`project_id` 授权（本期必做）**：非空时先 require_project(caller, pid, 'read')
      ——非成员/软删项目 → 404，封死「探测某用户是否已加入/待接受某项目」的枚举面；
      带 pid 时出参 member_status = joined / invited_pending / invitable（定稿 L214
      「已加入 / 待接受 / 可邀请，不可重复邀请」）；不传 pid 时 member_status 恒 ''
      （无项目上下文不泄露）——⚠ **文档口径缺口（W4 评审 #21）**：定稿 L218 数据行写
      `GET /users/search?q=&department=` 未含 pid、⑩ 屏说明也未写「必须带来源项目」，
      W6 照 L218 实现会把已加入/待接受者渲染成「可邀请」（点击才由 409 兜住）；
      需文档 owner 把数据行补为 `…&project_id=`（⑩ 由⑨进入，pid 天然可得）；
      **第 4 态（W4 评审 #22）**：拒邀/被移出后 7 天冷却内 member_status='invitable'
      （定稿 L214 只列三态），W6 需把 409 code=invite_cooldown 映射为「近期拒绝过，
      7 天后方可再邀」；是否补 cooldown 态另立票。
    - 手机号面（决策 #23）不动：≥8 位纯数字仅精确匹配 users.phone 且唯一命中才展开
      身份（0/多命中空列表）；出参恒不含 phone；
    - 出参 {users:[{…六字段}], has_more}（定稿 L213 姓名+部门+账号名、**不显示手机号** L213）；
    - limit 上限 20（封顶；定稿 L212 单字命中面大）；频控 GEA_RATE_SEARCH_PER_MIN=10
      次/分钟/用户，超限 429（方案 9.6）——校验序：q/department 双空(400) → limit(400)
      → project_id(400/404) → 频控(429) → 查询（非法请求不耗额度）。
    **G2 部门联动（owner 2026-11-15 裁决，防枚举契约最小让步）**：⑩ 屏「选好部门
    立即见人」是 owner 原始需求；为满足它，校验从「q 必非空」改为「q 与 department
    不同时为空」——department 非空时即使用户未输关键词也返回该部门全部已审批用户
    （姓名+部门/单位+账号名，恒无 phone）。枚举面因此从「全目录」收窄为「单部门
    锚点」：部门值须取自 /users/departments（本项目上下文内下发）、仍受 project_id
    鉴权（非成员/软删 404）、频控 10 次/分与既有三态口径零变化。合规专家保留否决权
    （若判定让步过度，打回总专家裁定）。
    admin 口径：本域沿用 admin 超集（决策 #50，project_auth.get_project_role → 'admin'；
    与 W1 点位域「admin 也 403」故意不同——成员/邀请域 admin 可代管）。"""
    caller = _pa.current_user(request)
    q_empty = not (q or "").strip()
    dept_empty = not (department or "").strip()
    if q_empty and dept_empty:
        # 全目录枚举闸门（G2 裁决保留）：q 与 department 双空 → 400，不耗额度。
        # 校验序保留「此项先于 limit/project_id」——既有断言
        # test_w4_members_invites_boundaries.py:211-214 锁的就是这个次序语义。
        raise HTTPException(status_code=400,
                            detail="q and department must not both be empty")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        # 分页统一口径（评审 W4#5）：search ?limit=0/负值 → 400，不静默取缺省
        raise HTTPException(status_code=400, detail="invalid limit")
    pid: Optional[int] = None
    if project_id not in (None, ""):
        try:
            pid = int(project_id)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid project_id")
        _pa.require_project(caller["uid"], pid, "read")   # 非成员/软删 → 404（防枚举）
    am = _pa._auth_module()
    if not am.rate_limit_check(caller["uid"], "search", am.RATE_SEARCH_PER_MIN):
        raise _pa.APIError(status_code=429, detail="search rate limit exceeded",
                           code="search_rate_limit")
    users, has_more = am.search_users_brief(q, limit=limit, viewer_uid=caller["uid"],
                                            department=department)
    if pid is not None:
        status_map = _pa.member_statuses(pid, [u["user_id"] for u in users])
        for u in users:
            u["member_status"] = status_map.get(int(u["user_id"]), "invitable")
    # has_more（W4 评审 #24）：命中超过本页 → ⑩ 屏提示「仅显示前 N 条，请用部门筛选
    # 收窄」（定稿 L210「一定要找得到人」；避免 L215 兜底文案误导）。users[] 条目
    # 形状不变，仅响应包多一个布尔位。
    return {"users": users, "has_more": bool(has_more)}


@router.get("/users/departments")
def users_departments(request: Request, project_id: str = Query("")) -> Dict[str, Any]:
    """部门下拉数据源（定稿 L212「部门筛选下拉（数据来自注册时填的单位/部门）」；
    定稿未定义该数据源，**W4 增量登记**）：{departments:[名]}——仅 approved 用户、
    去重非空、字典序；**只回部门名**，不含人数/身份/账号（沿用防枚举口径，决策 #23）。
    **必须带 ?project_id=**（W4 评审 #2：与 /users/search 同一防枚举口径，收紧不放宽）：
    缺省/非法 → 400；非成员/软删项目 → 404——部门名属项目上下文内的邀请辅助数据，
    不向任意已审批用户开放全量枚举面（⑩ 屏由⑨进入，pid 天然可得）。
    频控同 search 档（GEA_RATE_SEARCH_PER_MIN，超限 429 code=search_rate_limit）。
    口径登记（供 W6）：本端点与 /users/search 共用同一额度——⑩ 屏应对输入做防抖
    （≥300ms）、部门下拉进屏只取一次并本地缓存；429 显示「搜索过于频繁，请稍候重试」
    （定稿⑩ 尚无该状态，需文档 owner 补状态清单）。"""
    caller = _pa.current_user(request)
    if project_id in (None, ""):
        raise HTTPException(status_code=400, detail="project_id required")
    try:
        pid = int(project_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid project_id")
    _pa.require_project(caller["uid"], pid, "read")   # 非成员/软删 → 404
    am = _pa._auth_module()
    if not am.rate_limit_check(caller["uid"], "search", am.RATE_SEARCH_PER_MIN):
        raise _pa.APIError(status_code=429, detail="search rate limit exceeded",
                           code="search_rate_limit")
    return {"departments": am.list_departments_brief()}


def mount_invite_routes(app) -> None:
    _pa.install_api_error_handler(app)   # 409/429 带机器可读 code（评审 W4#20）
    app.include_router(router)
