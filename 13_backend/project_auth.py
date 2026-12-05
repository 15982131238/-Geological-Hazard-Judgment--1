"""
13_backend/project_auth.py - 项目权限唯一判定入口（W3/方案 4.3/决策 #15/#50）

职责：
- get_project_role(uid, pid) -> 'owner'|'member'|None|'admin'
- require_project(uid, pid, need: 'read'|'write'|'manage') -> 判定角色
- require_project_admin / transfer_owner / remove_member / leave_project 等
  项目管理面策略（含 owner 保护与转让事务，决策 #51）
- 任务归属三元判定（决策 #14/#15/#16）：require_task_access + task_write_ok /
  task_manage_ok，供 _require_task_access 与 app_v2 各写入口复用
- _auth_v2 / _require_task_access：/api/v2 全路由的两条契约 guard（方案 7.3，
  test_auth_coverage.py 的挂载门禁按这两个名字识别）

所有 /api/v2 项目内权限判定只经本模块函数，不散写 if；角色值比较（owner/member/
admin 判定）只在本文件与 auth_module.normalize_role/is_admin_role 两个归一化
函数体内出现（工单 A1：grep "role ==|role in" 作下限 + AST Compare 级检测
（Name id/Attribute attr/Subscript slice 命中 role 即报）双门禁，豁免面=本文件
全文 + 上述两函数体，见 test_w3_static_contracts.py）。admin 旁路口径（决策
#50【补缺 #R2】）：get_project_role 对全局 admin 返回 'admin'；require_project
对 admin 的 read/write/manage 全放行，但 archived 项目拒 write/manage（仅
read）、deleted 项目一律 404。

V2_AUTH 开关（决策 #9）：strict（默认）| off（仅本地调试）——off 仅短路
guard 1（_auth_v2）的认证：无 Authorization 头按匿名（uid=0）放行，伪造/
过期令牌仍 401；guard 2（_require_task_access）与 handler 层判定不随之短路，
归属三元判定仍按 uid=0/真实 uid 执行（匿名对他人个人任务/项目任务一律 404），
off 不等于鉴权旁路（评审2#R1）。仅用于本地排障，不作默认，不为迁就旧测试
降低安全默认。

【后续票登记（工单 W3 取舍）】
- delete_user 级联处置（决策 #24：owner 强制转让/无成员软删/pending 邀请置
  expired/members 置 removed/openid 释放/个人任务硬删）——本期不做，本期无
  DELETE users 端点消费方。
- admin 专用治理接口（决策 #25：/admin/projects、/admin/orphan-tasks、强制
  转让/软删/restore、记录级强制处置）——本期不做：本期无承载（接口与
  16_scripts 脚本均不落地，方案 4.5 的 MVP 脚本承载本期明确放弃），直接由
  后续票实现（评审2#R19）。
- project_tasks 结构化摘要列（【补缺 #R33】urgency/hazard/confidence/
  risk_level/summary_text/cost_tier/thumb_ref）回填——**W2 起已运行期回填**
  （报告端点 sync_task_summary + PATCH record 的 apply_record_edit，取数面=
  task_summary_cols）；W5 迁移侧仅对存量行按同一 _summary_cols 口径落值，
  两处同口径、不漂移。thumb_ref（除 image_refs 派生口径外）与记录卡
  degraded 标记仍无生产者，保持留空/不显示。
- 记录卡「演示」角标 degraded 数据源（方案 6.5）——#R33 摘要列集不含 degraded
  标记，列表禁扫盘（决策 #12）亦无派生面；随 W5 摘要列回填补 degraded 列/出参
  或由 professional_report 派生，本期缺省不显示，禁止前端猜值（评审2#R16）。

【后续票登记（工单 W1 点位域取舍）】
- 点位「废弃恢复」——定稿 D11 只定义单向废弃（L114 记录保留可查、不可再判
  别），未定义恢复；本期不做，废弃为单向状态机（重复废弃 409）。
- 坐标系转换——定稿未定义坐标系：坐标按小程序 wx.getLocation({type:'gcj02'})
  原值入库（6 位小数），不做 gcj02→WGS84 转换；即小程序端与后端全程同一坐标系，
  日后如需入库 WGS84 另立后续票（含存量点位移库口径）。
- 点位域与成员/邀请域的 admin 口径差异（工单 W1 硬口径）：点位重命名/废弃
  **仅建点人本人**（全局 admin 亦 403，定稿 L27）；成员移除/邀请撤销等
  成员/邀请域仍沿用 admin 超集（决策 #50，get_project_role → 'admin'）。
  两域口径不同是定稿明文，非实现漂移。
- record_tags/record_revisions 的**写入**面（W2：判别记录打标签、修改留痕）
  与 desc_digest/cause_digest/plan_digest/cost_digest 四摘要列回填、按
  点位/判别人/标签/时间筛选与 Excel 导出（W3）——本期（W1）只立 DDL 与读侧，
  W2 不再动 schema。
- D18 地图着色的端到端验收在 W2（经判别/修改链路产生 last_urgency），本期
  只保证读侧 last_urgency 取数正确且不猜值（无记录/全在途 → ''）；着色优先级
  status=='abandoned' → 灰，优先于 last_urgency 等级色（定稿 L114 优于 L257）。
- 废弃点「不可再判别」的**记录创建面**（在废弃点位建单应被拒）——本期无记录
  创建接口（属 W2 判别页建单链路），W1 只在读侧保证废弃点记录仍可查；W2 需在
  建单时校验 point 存在且 status=='active'，并补端到端用例。
- 记录内容修改的**判别人本人口径**（目标澄清§七.4：非判别人改记录 → 403，本人
  改后即时生效、可二次修改、后台留痕不外显）——本期无记录修改接口（W2），
  W1 只立 record_tags/record_revisions DDL 与读侧过滤；W2 需落 PATCH 记录接口
  并补 403/200/二次修改/响应无 revision 字样四类用例。
- 建点人离开/被移除后的**点位处置**（W1 评审 #15）：点位重命名/废弃仅建点人本人
  （定稿 L27），而 remove_member/leave_project 不处置其名下点位——建点人退项目或
  被移除后该点位既不能改名也不能废弃（owner 与全局 admin 均 403），②地图上会
  长期留死点。本期不做，后续票需定夺口径（点位移交 / owner 或 admin 兜底处置 /
  随成员移除一并废弃）并同步定稿 D11。
- **删除点位**（云端实测反馈②，工单 W1 删除能力；口径落点 delete_point）两项
  登记：①「无记录的废弃（abandoned）点同样可硬删」——工单口径只限定
  task_count==0、无 status 过滤；硬删后废弃留痕 abandoned_at/abandoned_by 一并
  物理消失，若后续要求废弃动作可追溯，另立票（废弃记录单独落表或废弃点禁硬删
  改 409 引导），本期维持现口径。②归档（archived）项目下点位域删除/废弃/改名
  一律 403（require_project('write') 既有只读口径，rename 同样受限）——建点人
  须先由 owner 置回 active 才能清理杂点；若现场常在归档后整理点位，后续票可
  考虑「归档项目放行点位域删除/废弃」，本期不改（口径确认项）。

【后续票登记（工单 W2 记录层口径）】
- **真实识别报告生产者**（写 professional_report 的那一步）——本期不做：全仓
  professional_report 唯一写入点仍是 app_v2 的占位骨架缓存，无真实识别报告
  生产者；后果（用户知情）：②地图未填点为灰、④条目等级/灾种为空、⑧导出对应列
  为「—」，唯一能产生真实值的路径是⑦修改页人工填写（record 覆盖层）。
  **约束（W2 评审 #7）**：报告生产者若绕过报告端点直接写 task["professional_report"]
  （如 cost-estimate 直写 task["cost_estimate"] 的做法），摘要列不会回填——因此
  报告生产者必须 ① 经 GET …/professional-report 回写，或 ② 在写完报告后显式调用
  本模块 sync_task_summary(task)（同一任务锁内），否则②仍为灰、⑧仍为「—」。产出链
  落地后由报告端点缓存回写（app_v2._fill → 本模块 sync_task_summary）按迁移侧
  口径自动派生，无需改本模块。
- **记录删除**（决策 #18 内容删除锁/SQLite 与 JSON 双删）——本期不做，无接口承载。
- **urgency 覆盖层清空**（PATCH urgency 仅收 E0~E4，'' 亦 400）——本期不做；
  如需「取消人工等级、回落报告派生值」另立票（并与⑥展示口径联动）。
- **个人空间记录的标签/摘要**：personal（project_id IS NULL）任务也可写 record，
  但其记录不进点位/项目筛选与导出（W3 口径）；是否开放个人空间标签筛选待 W3 定。
- **record_tags 与 task JSON 的人工修复工具**：允许的不一致窗口（表已写、JSON 未
  写且补偿也失败，进程被杀）以 task JSON 为事实重建——自动重建本期不做，登记。
- **前端票约定（W2 评审 #12/#23/#24，写入前端票验收）**：
  ① ⑦ 与 ⑥ 的「三种空」语义：#tags:[] = 清空标签、文本 '' = 清空覆盖层回落报告值、
    不提交 urgency 键 = 不改等级（**不得提交空 urgency**，接口一律 400）；
  ② ⑥ 对 finalized==true 的记录隐藏【修改】按钮并复用 §四⑥「仅判别人可修改」只读
     文案位（⑦ 直达亦按 finalized 拦截）——后端 403（code='frozen'）为兜底；
  ③ ④ 空等级/灾种条目与 ⑥ 空值区提供「补充判定」入口直达⑦（D13：页面不得出现
     「修改次数/修改历史」字样）；
  ④ ⑥ 渲染键位集合须 == RECORD_EDIT_SLOTS 的 ui_slots 集合（本模块常量，可静态断言）。
- **测试基建（W2 评审 #10，登记）**：12_tests 与现网共用 17_运行数据/{tasks,uploads}
  目录，conftest._clean_runtime_products 会删除「非本进程快照」的新增文件——同一
  工作树并发跑两个 pytest（或有服务在同一目录写产物）会出现「任务 404」假失败。
  本期以「跑全量前独占工作区」为前置条件；进程级隔离（GEA_TASKS_DIR 等）另立票
  （需同步改造十余处测试内的 TASK_DIR 常量，超出 W2 面）。
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

_ROOT = Path(__file__).resolve().parent.parent


def _auth_module():
    """取 auth_module 实例（与 app_v2._auth_module 同款：共用 sys.modules 单例，
    users 库落点由 auth_module.USERS_DB/GEA_USERS_DB 决定，测试隔离网兜住）。"""
    import sys as _sys
    from importlib import util as _u
    mod = _sys.modules.get("auth_module")
    if mod is not None:
        return mod
    spec = _u.spec_from_file_location("auth_module", str(_ROOT / "13_backend" / "auth_module.py"))
    mod = _u.module_from_spec(spec)
    _sys.modules["auth_module"] = mod
    spec.loader.exec_module(mod)
    return mod


def _conn() -> sqlite3.Connection:
    c = _auth_module()._conn()
    _auth_module()._ensure_project_tables(c)
    _auth_module()._ensure_invite_tables(c)   # W4：invitations/rate_limits 运行期同源
    _auth_module()._ensure_point_tables(c)    # W1：project_points/record_tags/record_revisions 运行期同源
    return c


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class APIError(HTTPException):
    """业务错误（HTTPException 子类）：在 detail 之外输出机器可读 code（评审
    W4#20：409/429 同码多成因，客户端与排障需可判别）；extra 平铺进响应体。"""

    def __init__(self, status_code: int, detail: str, code: str,
                 extra: Optional[Dict[str, Any]] = None):
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.extra = dict(extra or {})


def install_api_error_handler(app) -> None:
    """注册 APIError 处理器：响应体 {detail, code, ...extra}（随 mount_invite_routes
    挂载，与邀请域错误码同期启用）。"""
    async def _on_api_error(request: Request, exc: APIError) -> JSONResponse:
        body: Dict[str, Any] = {"detail": exc.detail, "code": exc.code}
        body.update(exc.extra)
        return JSONResponse(status_code=exc.status_code, content=body)

    app.add_exception_handler(APIError, _on_api_error)


# ====== V2_AUTH 兼容开关（决策 #9：strict 默认，off 仅本地调试） ======

AUTH_MODE = (os.environ.get("V2_AUTH") or "strict").strip().lower()


def auth_off() -> bool:
    """V2_AUTH=off 时 guard 1 短路认证（无头按匿名 uid=0）；guard 2 三元判定
    不随之短路（本地调试用；默认 strict）。"""
    return AUTH_MODE == "off"


# ====== 全局角色 ======

def is_admin(role: Any) -> bool:
    """全局 admin 判定（本文件是角色判定唯一入口，工单 A1）。"""
    return _auth_module().normalize_role(role) == "admin"


def is_admin_uid(uid: int) -> bool:
    u = _auth_module().get_user(int(uid))
    return bool(u) and is_admin(u.get("role"))


# ====== 请求身份（Bearer → verify_token → get_user + approved，方案 7.3） ======

def current_user(request: Request) -> Dict[str, Any]:
    """Bearer 身份解析；缺失/无效令牌、用户不存在或未审批 → 401。
    全局角色一律取 get_user 回库的 users.role 实时值（【补缺 #R46】令牌内 role
    不作鉴权依据）。V2_AUTH=off 且无 Authorization 头时按匿名返回 uid=0。"""
    header = request.headers.get("Authorization") or ""
    if not header.lower().startswith("bearer "):
        if auth_off():
            return {"uid": 0, "role": "user", "name": "anonymous"}
        raise HTTPException(status_code=401, detail="missing bearer token")
    am = _auth_module()
    payload = am.verify_token(header[7:].strip())
    if not payload:
        raise HTTPException(status_code=401, detail="invalid token")
    u = am.get_user(int(payload.get("uid") or 0))
    if not u or u.get("status") != "approved":
        raise HTTPException(status_code=401, detail="user not available")
    return {"uid": int(u["id"]), "role": am.normalize_role(u.get("role")),
            "name": u.get("username") or ""}


# ====== 两条契约 guard（方案 7.3；挂载于全部 /api/v2 路由） ======

def _action_for(method: str, path: str) -> str:
    """HTTP 方法/路径 → read|write|manage（guard 层动作归类）。

    GET→read、DELETE→manage、POST …/review→manage（verdict=manage，决策 #26），
    其余写方法→write（submit/cancel/内容写在 handler 内再细分创建者/owner/admin）。
    """
    m = (method or "").upper()
    if m == "GET":
        return "read"
    if m == "DELETE":
        return "manage"
    if m == "POST" and path.rstrip("/").endswith("/review"):
        return "manage"
    return "write"


def _auth_v2(request: Request) -> Dict[str, Any]:
    """guard 1（方案 7.3）：Bearer + verify_token + get_user status=='approved'，
    否则 401（等价 app._auth_user 的校验口径）。V2_AUTH=off 放行匿名。"""
    caller = current_user(request)
    request.state.caller = caller
    return caller


def _require_task_access(request: Request) -> None:
    """guard 2（方案 7.3/决策 #14/#15）：带 task_id 的路由做归属三元判定，
    不带 task_id 的路由（uploads/create/projects 等）只认证即返回（创建路径的
    项目校验由 create 内 require_project 承担，决策 #17）。

    错误码（决策 #16）：不可见（缺失/他人个人任务/未归属非 admin/非成员/软删
    项目）→ 404；可见不允许（archived 写、未归属写）→ 403。细粒度（创建者/
    owner/admin）在 handler 内按各端点语义二次判定，保持既有错误序契约。

    V2_AUTH=off 不短路本 guard（评审2#R1）：认证短路只发生在 guard 1；三元判定
    始终按 request.state.caller（off 无头时 uid=0）执行。
    """
    task_id = request.path_params.get("task_id") if request.path_params else None
    if not task_id:
        return None
    caller = getattr(request.state, "caller", None) or current_user(request)
    require_task_access(str(task_id), caller, _action_for(request.method, request.url.path))
    return None


# ====== 项目行查询 ======

def get_project(pid: Any) -> Optional[Dict[str, Any]]:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid project id")
    c = _conn()
    try:
        row = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        return dict(row) if row else None
    finally:
        c.close()


def get_project_role(uid: Any, pid: Any) -> Optional[str]:
    """项目角色唯一判定：'owner'|'member'|None|'admin'。

    全局 admin 一律 'admin'（平台兜底可看可管全部项目、不计成员数，决策 #50）；
    其余按 project_members（status='active'）判定——权限判定以 members 表为唯一
    源（方案 4.2；projects.owner_id 仅作双写冗余）；非 active 成员行（left/removed，
    即被移出者/退出者）视同非成员 → None。
    """
    try:
        uid, pid = int(uid), int(pid)
    except (TypeError, ValueError):
        return None
    if is_admin_uid(uid):
        return "admin"
    c = _conn()
    try:
        row = c.execute(
            "SELECT m.role AS mrole, m.status AS mstatus FROM project_members m"
            " WHERE m.project_id=? AND m.user_id=?",
            (pid, uid)).fetchone()
    finally:
        c.close()
    if not row or row["mstatus"] != "active":
        return None
    return "owner" if row["mrole"] == "owner" else "member"


def require_project(uid: Any, pid: Any, need: str) -> str:
    """项目权限唯一入口（决策 #15/#50）：need ∈ read|write|manage。

    - 不可见（不存在/软删/非成员/被移出）→ 404（防探测，决策 #16）；
    - archived 项目拒 write/manage（仅 read）——admin 同样受限；
    - deleted 项目一律 404（含 admin）；
    - manage=owner/全局 admin（成员 → 403）；read/write=成员/owner/admin。
    成功返回判定角色。"""
    if need not in ("read", "write", "manage"):
        raise HTTPException(status_code=400, detail="invalid permission need")
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    role = get_project_role(uid, row["id"])
    if role is None:
        raise HTTPException(status_code=404, detail="project not found")
    if need == "manage" and role == "member":
        raise HTTPException(status_code=403, detail="manage requires project owner/admin")
    if need in ("write", "manage") and row["status"] == "archived":
        raise HTTPException(status_code=403, detail="project archived; read-only")
    return role


def require_project_admin(uid: Any, pid: Any, allow_archived: bool = False) -> str:
    """项目管理面（改项目/成员/转让/软删）：owner/全局 admin；member → 403；
    不可见/软删 → 404。allow_archived=True 供「归档→active 恢复」与软删路径
    （状态机允许 owner 对 archived 项目恢复/删除，其余写操作拒）。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    role = get_project_role(uid, row["id"])
    if role is None:
        raise HTTPException(status_code=404, detail="project not found")
    if role == "member":
        raise HTTPException(status_code=403, detail="owner/admin only")
    if row["status"] == "archived" and not allow_archived:
        raise HTTPException(status_code=403, detail="project archived; read-only")
    return role


def check_transfer_target(pid: Any, to_uid: Any) -> None:
    """转让目标预检（只读，评审2#R2）：供 PATCH 混传（{name,…,transfer_to}）在
    任何写入前先行失败，避免 transfer 校验 400/409 时其他字段已落库的半请求态。
    语义与 transfer_owner 内校验一致：目标须 active 成员且非现任 owner。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    try:
        to_uid = int(to_uid)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid transfer target")
    if to_uid == int(row["owner_id"]):
        raise HTTPException(status_code=409, detail="target is current owner")
    c = _conn()
    try:
        target = c.execute(
            "SELECT id, status FROM project_members WHERE project_id=? AND user_id=?",
            (row["id"], to_uid)).fetchone()
    finally:
        c.close()
    if not target or target["status"] != "active":
        raise HTTPException(status_code=400,
                            detail="transfer target must be an active member")


# ====== 项目写操作（策略 + SQL 同源，事务化） ======

_NAME_MIN, _NAME_MAX, _DESC_MAX = 2, 50, 500
_INVITE_POLICIES = ("owner_only", "all_members")


def _project_row_out(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "description": row.get("description") or "",
        "status": row["status"], "owner_id": row["owner_id"],
        "invite_policy": row.get("invite_policy") or "owner_only",
        # 点位编号前缀（W1/D5；W1 评审 #14）：③选点屏在建点前显示「项目简称-序号」，
        # 暴露 short_name 免得前端复制 auth_module._project_short_name 规则；
        # 具体序号由服务端建点时分配（并发下预览值仅供参考）
        "short_name": row.get("short_name") or _auth_module()._project_short_name(row.get("name")),
        "created_at": row.get("created_at"), "updated_at": row.get("updated_at"),
        "archived_at": row.get("archived_at"), "deleted_at": row.get("deleted_at"),
    }


def _validate_name_desc(name: Any, description: Any) -> tuple:
    name = str(name or "").strip()
    description = str(description or "")
    if not (_NAME_MIN <= len(name) <= _NAME_MAX):
        raise HTTPException(status_code=400,
                            detail=f"name must be {_NAME_MIN}-{_NAME_MAX} chars")
    if len(description) > _DESC_MAX:
        raise HTTPException(status_code=400,
                            detail=f"description must be <= {_DESC_MAX} chars")
    return name, description


def create_project(owner_id: int, name: Any, description: Any) -> Dict[str, Any]:
    """建项目（方案 7.2）：自建 project_members(owner) 行；同一 owner 不可重名
    （非软删范围内重名 → 409）；projects.owner_id 与 members(owner) 行双写一致。
    同时写 projects.short_name = _project_short_name(name)（W1/D5：点位编号前缀，
    生成规则单点定义在 auth_module；D19 改名本期不做，故仅创建时点取值）。"""
    name, description = _validate_name_desc(name, description)
    owner_id = int(owner_id)
    short_name = _auth_module()._project_short_name(name)
    now = _now_iso()
    c = _conn()
    try:
        dup = c.execute(
            "SELECT id FROM projects WHERE owner_id=? AND name=? AND status!='deleted'",
            (owner_id, name)).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail="project name already exists")
        with c:
            try:
                cur = c.execute(
                    "INSERT INTO projects(name, description, status, owner_id, invite_policy,"
                    " short_name, created_at, updated_at)"
                    " VALUES(?,?, 'active', ?, 'owner_only', ?, ?, ?)",
                    (name, description, owner_id, short_name, now, now))
                pid = int(cur.lastrowid)
                c.execute(
                    "INSERT INTO project_members(project_id, user_id, role, status, joined_at)"
                    " VALUES(?,?, 'owner', 'active', ?)", (pid, owner_id, now))
            except sqlite3.IntegrityError:
                # 同名唯一索引兜底并发查改竞态（评审2#R6）：与前置查重同错误码
                raise HTTPException(status_code=409, detail="project name already exists")
        row = get_project(pid)
        assert row is not None
        return _project_row_out(row)
    finally:
        c.close()


def _update_project_on_conn(c: sqlite3.Connection, row: Dict[str, Any],
                            fields: Dict[str, Any]) -> None:
    """字段更新（校验+SQL）在调用方事务内执行（评审3#2 拆出）：供 update_project
    单独事务与 apply_project_patch 混传单事务复用；查改竞态由同 owner 同名唯一
    索引兜底（IntegrityError → 409，评审2#R6）。"""
    sets: List[str] = []
    args: List[Any] = []
    if "name" in fields or "description" in fields:
        name, description = _validate_name_desc(
            fields.get("name", row["name"]), fields.get("description", row.get("description")))
        dup = c.execute(
            "SELECT id FROM projects WHERE owner_id=? AND name=? AND status!='deleted' AND id!=?",
            (row["owner_id"], name, row["id"])).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail="project name already exists")
        sets += ["name=?", "description=?"]
        args += [name, description]
    if "status" in fields:
        st = fields.get("status")
        if st not in ("active", "archived"):
            raise HTTPException(status_code=400, detail="status must be active/archived")
        sets.append("status=?")
        args.append(st)
        if st == "archived":
            sets.append("archived_at=?")
            args.append(_now_iso())
            # 方案 4.2 状态机【补缺 #R24】：项目归档 → 其 pending 邀请批量置
            # expired（与项目状态同事务，评审 W4#3/#18）；软删/恢复批量 revoked
            # 见 soft_delete_project（恢复不复活旧邀请）
            c.execute(
                "UPDATE invitations SET status='expired', responded_at=?"
                " WHERE project_id=? AND status='pending'",
                (_now_iso(), row["id"]))
        else:
            sets.append("archived_at=NULL")
    if "invite_policy" in fields:
        pol = fields.get("invite_policy")
        if pol not in _INVITE_POLICIES:
            raise HTTPException(status_code=400, detail="invalid invite_policy")
        sets.append("invite_policy=?")
        args.append(pol)
    if not sets:
        return
    sets.append("updated_at=?")
    args.append(_now_iso())
    args.append(row["id"])
    try:
        c.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id=?", args)
    except sqlite3.IntegrityError:
        # 同名唯一索引兜底并发查改竞态（评审2#R6）
        raise HTTPException(status_code=409, detail="project name already exists")


def update_project(pid: Any, uid: Any, fields: Dict[str, Any]) -> Dict[str, Any]:
    """PATCH /projects/{pid}（转让除外；混传走 apply_project_patch 单事务）：
    name/description/status/invite_policy 逐项校验（7.1：参数非法 → 400）。
    status 仅接受 active/archived（软删走 DELETE，决策 #25 restore 后续票）；
    archived→active 恢复由 allow_archived 路径放行（状态机）。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    # 归档项目只放行「置回 active」；其余字段改动拒（archived 只读）
    unarchive = ("status" in fields and fields.get("status") == "active"
                 and row["status"] == "archived" and
                 set(fields) <= {"status"})
    require_project_admin(uid, row["id"], allow_archived=unarchive)
    c = _conn()
    try:
        with c:
            _update_project_on_conn(c, row, fields)
    finally:
        c.close()
    return _project_row_out(get_project(row["id"]) or row)


def _transfer_owner_on_conn(c: sqlite3.Connection, row: Dict[str, Any],
                            to_uid: Any, actor_uid: Any) -> None:
    """转让落账（函数内复核 + CAS）在调用方事务内执行（评审3#2 拆出）：供
    transfer_owner 单独事务与 apply_project_patch 混传单事务复用；中途失败由
    调用方事务整体回滚，不留半态。"""
    require_project_admin(actor_uid, row["id"], allow_archived=False)
    try:
        to_uid = int(to_uid)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid transfer target")
    cur_row = c.execute("SELECT owner_id FROM projects WHERE id=?",
                        (row["id"],)).fetchone()
    old_owner = int(cur_row[0]) if cur_row else int(row["owner_id"])
    if to_uid == old_owner:
        raise HTTPException(status_code=409, detail="target is current owner")
    target = c.execute(
        "SELECT id, status FROM project_members WHERE project_id=? AND user_id=?",
        (row["id"], to_uid)).fetchone()
    if not target or target["status"] != "active":
        raise HTTPException(status_code=400,
                            detail="transfer target must be an active member")
    now = _now_iso()
    cur = c.execute(
        "UPDATE projects SET owner_id=?, updated_at=? WHERE id=? AND owner_id=?",
        (to_uid, now, row["id"], old_owner))
    if cur.rowcount != 1:   # 并发转让已换主 → 整事务回滚
        raise HTTPException(status_code=409, detail="transfer failed; state unchanged")
    c.execute(
        "UPDATE project_members SET role='member' WHERE project_id=? AND user_id=?",
        (row["id"], old_owner))
    cur = c.execute(
        "UPDATE project_members SET role='owner' WHERE project_id=? AND user_id=?"
        " AND status='active'", (row["id"], to_uid))
    if cur.rowcount != 1:   # 目标行异常（并发移出等）→ 整事务回滚
        raise HTTPException(status_code=409, detail="transfer failed; state unchanged")


def transfer_owner(pid: Any, to_uid: Any, actor_uid: Any) -> Dict[str, Any]:
    """转让 owner（方案 4.4/【补缺 #R28】/决策 #51）：目标须 project_members
    status='active' 成员且非现任 owner（非 active → 400；本人 → 409）；
    事务内双写 projects.owner_id + 原 owner 行降 member + 目标行升 owner，
    以 members 表为权限判定源，即时生效无需目标方确认。中途失败整事务回滚，
    不留半态；owner 换主走条件更新（CAS）——并发转让至多一票落账，输家 409
    且状态不变，恒恰一条 owner 成员行。函数内 require_project_admin 复核
    （评审2#R3，与 update_project 同款）：路由层检查仅作快速失败，落账前二次
    判定 actor 仍具 owner/admin（收窄过闸后被换主/降权的 TOCTOU 窗口）。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    c = _conn()
    try:
        with c:
            _transfer_owner_on_conn(c, row, to_uid, actor_uid)
    finally:
        c.close()
    return _project_row_out(get_project(row["id"]) or row)


def apply_project_patch(pid: Any, uid: Any, fields: Dict[str, Any],
                        transfer_to: Any = None) -> Dict[str, Any]:
    """PATCH /projects/{pid} 单事务承载（评审3#2）：字段更新与 transfer_to 转让
    在同一事务提交，任一步失败整体回滚——转让遇并发换主（目标已被升主 → 409）/
    目标并发退出（→ 400）时已写字段一并撤销，A5「中途失败不留半态」在并发路径
    同样成立。身份/状态机判定同 update_project；混传 archived→active 不放行
    unarchive（set 含 transfer_to 时拒绝恢复，保持既有 403 口径）。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    unarchive = (transfer_to is None and "status" in fields
                 and fields.get("status") == "active"
                 and row["status"] == "archived" and set(fields) <= {"status"})
    require_project_admin(uid, row["id"], allow_archived=unarchive)
    c = _conn()
    try:
        with c:
            if fields:
                _update_project_on_conn(c, row, fields)
            if transfer_to is not None:
                _transfer_owner_on_conn(c, row, transfer_to, uid)
    finally:
        c.close()
    return _project_row_out(get_project(row["id"]) or row)


def remove_member(pid: Any, uid: Any, actor_uid: Any) -> Dict[str, Any]:
    """移出成员（方案 7.2【补缺 #R3】）：status='removed'；uid==projects.owner_id
    或 uid==调用者 → 409（owner 不可被移出、不可移出自己；admin 移出 owner 前须
    先转让，决策 #51）；目标须 active 成员 → 否则 404。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    require_project_admin(actor_uid, row["id"], allow_archived=False)  # 函数内复核（评审2#R3）
    uid, actor_uid = int(uid), int(actor_uid)
    if uid == int(row["owner_id"]):
        raise HTTPException(status_code=409, detail="owner cannot be removed; transfer first")
    if uid == actor_uid:
        raise HTTPException(status_code=409, detail="cannot remove yourself; use leave")
    c = _conn()
    try:
        m = c.execute(
            "SELECT id, status FROM project_members WHERE project_id=? AND user_id=?",
            (row["id"], uid)).fetchone()
        if not m or m["status"] != "active":
            raise HTTPException(status_code=404, detail="member not found")
        with c:
            c.execute(
                "UPDATE project_members SET status='removed', left_at=?"
                " WHERE project_id=? AND user_id=?", (_now_iso(), row["id"], uid))
    finally:
        c.close()
    return {"ok": True, "removed_uid": uid}


def soft_delete_project(pid: Any, uid: Any) -> Dict[str, Any]:
    """软删项目（方案 4.6/状态机）：status='deleted' + deleted_at；保留 30 天
    （GEA_DELETED_RETENTION_DAYS）可由 admin restore（【补缺 #R25】——admin 治理
    接口登记后续票）；对其 pending 邀请批量置 revoked（【补缺 #R24】，随 W4
    invitations 落地联动）。owner/admin 均可（allow_archived=True 路径，
    archived 项目亦可删）。点位行与 project_tasks/记录索引**不物理清除**
    （软删只改 projects.status，审计面保留，验收 A5）。

    幂等（云端实测反馈①）：已软删项目重复 DELETE——创建者（owner）/全局
    admin 幂等返回 200 {ok, deleted:1}（不重复落账）；其余调用者维持 404
    不可见口径（软删项目对非 owner/admin 不存在，不泄漏项目存在性，决策 #16）。
    """
    row = get_project(pid)
    if row is None:
        raise HTTPException(status_code=404, detail="project not found")
    if row["status"] == "deleted":
        role = get_project_role(uid, row["id"])
        if role in ("owner", "admin"):
            return {"ok": True, "deleted": 1}
        raise HTTPException(status_code=404, detail="project not found")
    require_project_admin(uid, row["id"], allow_archived=True)
    now = _now_iso()
    c = _conn()
    try:
        with c:
            c.execute(
                "UPDATE projects SET status='deleted', deleted_at=?, updated_at=?"
                " WHERE id=? AND status!='deleted'", (now, now, row["id"]))
            c.execute(
                "UPDATE invitations SET status='revoked', responded_at=?"
                " WHERE project_id=? AND status='pending'", (now, row["id"]))
    finally:
        c.close()
    return {"ok": True, "deleted": 1}


def leave_project(pid: Any, uid: Any) -> Dict[str, Any]:
    """退出项目（方案 7.2）：owner 返 409（须先转让或删除，决策 #51）；
    非 active 成员 → 404。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    uid = int(uid)
    if uid == int(row["owner_id"]):
        raise HTTPException(status_code=409, detail="owner cannot leave; transfer first")
    c = _conn()
    try:
        m = c.execute(
            "SELECT id, status FROM project_members WHERE project_id=? AND user_id=?",
            (row["id"], uid)).fetchone()
        if not m or m["status"] != "active":
            raise HTTPException(status_code=404, detail="member not found")
        with c:
            c.execute(
                "UPDATE project_members SET status='left', left_at=?"
                " WHERE project_id=? AND user_id=?", (_now_iso(), row["id"], uid))
    finally:
        c.close()
    return {"ok": True}


# ====== 项目读聚合（列表/详情/成员/任务索引） ======

def _member_display(u: Optional[Dict[str, Any]]) -> str:
    if not u:
        return "已注销用户"   # 创建者账号被删的显示口径（【补缺 #R23】）
    return (u.get("display_name") or u.get("real_name") or u.get("username") or "").strip()


def list_members(pid: Any) -> List[Dict[str, Any]]:
    """active 成员列表（历史 left/removed 行保留但不出现在成员列表）。
    出参含账号状态 status（【补缺 #R27】：rejected/disabled 由前端标灰「已停用」，
    已注销用户 status 空串显示「已注销用户」占位，评审2#R20）；
    W4 收口（定稿 L193-194）补 department（=COALESCE(department, org)）与
    role_label（'创建者'/'成员'，⑨ 屏身份标注；「待接受」由 pending 列表承载）。"""
    c = _conn()
    try:
        rows = c.execute(
            "SELECT m.user_id, m.role AS mrole, m.joined_at, m.status AS mstatus,"
            " u.username, u.display_name, u.real_name, u.org, u.status AS ustatus,"
            " COALESCE(u.department, u.org) AS dept"
            " FROM project_members m LEFT JOIN users u ON u.id=m.user_id"
            " WHERE m.project_id=? AND m.status='active' ORDER BY m.joined_at, m.id",
            (int(pid),)).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        u = ({"display_name": r["display_name"], "real_name": r["real_name"],
              "username": r["username"]} if r["username"] is not None else None)
        out.append({
            "user_id": r["user_id"], "username": r["username"] or "",
            "display_name": _member_display(u),
            "org": r["org"] or "",
            "department": r["dept"] or "",
            "role": r["mrole"],
            "role_label": "创建者" if r["mrole"] == "owner" else "成员",
            "joined_at": r["joined_at"],
            "status": r["ustatus"] or "",
        })
    return out


def member_statuses(pid: Any, uids: Sequence[int]) -> Dict[int, str]:
    """搜索出参三态（W4/定稿 §四⑩ L214「已加入 / 待接受 / 可邀请，不可重复邀请」）：
    project_members.status=='active' → 'joined'；该项目对该用户有**未过期 pending**
    邀请 → 'invited_pending'；其余 → 'invitable'（含「拒邀/被移出后 7 天冷却内」——
    定稿只定义三态，第 4 态 cooldown 由 W6 按 409 code=invite_cooldown 文案兜住，
    见 invite_routes 模块头登记）。
    **安全口径**：只允许在调用方已 require_project(caller, pid, 'read') 之后调用
    （invite_routes.users_search 的 project_id 授权分支）——否则会变成「某用户是否
    已加入/待接受某项目」的枚举 oracle。"""
    out: Dict[int, str] = {}
    wanted = [int(u) for u in uids if u is not None]
    if not wanted:
        return out
    ph = ",".join("?" * len(wanted))
    c = _conn()
    try:
        for r in c.execute(
                "SELECT user_id FROM project_members WHERE project_id=?"
                f" AND status='active' AND user_id IN ({ph})",
                [int(pid)] + wanted).fetchall():
            out[int(r["user_id"])] = "joined"
        for r in c.execute(
                "SELECT invitee_id FROM invitations WHERE project_id=?"
                f" AND status='pending' AND expires_at>=? AND invitee_id IN ({ph})",
                [int(pid), _now_iso()] + wanted).fetchall():
            uid = int(r["invitee_id"])
            if out.get(uid) != "joined":
                out[uid] = "invited_pending"
    finally:
        c.close()
    for uid in wanted:
        out.setdefault(uid, "invitable")
    return out


def list_pending_invites(pid: Any) -> List[Dict[str, Any]]:
    """该项目**未过期 pending** 邀请（⑨ 屏「待接受」条目的数据源，定稿 L194）：
    [{user_id, display_name, department, username, invitation_id, invited_at}]；
    读取前惰性过期（_expire_stale，已过期项不得出现在待接受列表里）。"""
    c = _conn()
    try:
        with c:
            _expire_stale(c, " AND project_id=?", (int(pid),))
        rows = c.execute(
            "SELECT i.id AS iid, i.invitee_id, i.created_at, u.username, u.display_name,"
            " u.real_name, u.department, u.org"
            " FROM invitations i LEFT JOIN users u ON u.id=i.invitee_id"
            " WHERE i.project_id=? AND i.status='pending' AND i.expires_at>=?"
            " ORDER BY i.id", (int(pid), _now_iso())).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        u = ({"display_name": r["display_name"], "real_name": r["real_name"],
              "username": r["username"]} if r["username"] is not None else None)
        out.append({
            "user_id": int(r["invitee_id"]), "username": r["username"] or "",
            "display_name": _member_display(u),
            "department": (r["department"] or r["org"] or ""),
            "invitation_id": int(r["iid"]), "invited_at": r["created_at"],
        })
    return out


def _stats(pid: int) -> Dict[str, Any]:
    """stats 字段定死（【补缺 #R51】）：task_count/member_count/last_task_at/
    open_invites（W4 落地后取数：未决且未过期的 pending 邀请数）。
    member_count 排除非 approved 账号（【补缺 #R27】rejected/disabled 不计活跃，
    已注销用户行仍计——显示占位、非「已停用」，评审2#R20）。"""
    c = _conn()
    try:
        t = c.execute(
            "SELECT COUNT(*) AS n, MAX(created_at) AS last_at FROM project_tasks"
            " WHERE project_id=?", (pid,)).fetchone()
        m = c.execute(
            "SELECT COUNT(*) AS n FROM project_members m"
            " LEFT JOIN users u ON u.id=m.user_id"
            " WHERE m.project_id=? AND m.status='active'"
            " AND (u.id IS NULL OR u.status='approved')", (pid,)).fetchone()
        oi = c.execute(
            "SELECT COUNT(*) AS n FROM invitations"
            " WHERE project_id=? AND status='pending' AND expires_at>=?",
            (pid, _now_iso())).fetchone()
    finally:
        c.close()
    return {"task_count": int(t["n"] or 0), "member_count": int(m["n"] or 0),
            "last_task_at": t["last_at"], "open_invites": int(oi["n"] or 0)}


def project_detail(pid: Any, uid: Any) -> Dict[str, Any]:
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    return {"project": _project_row_out(row),
            "my_role": get_project_role(uid, row["id"]),
            "members": list_members(row["id"]),
            "stats": _stats(int(row["id"]))}


def list_projects(uid: Any, scope: str = "all",
                  limit: Optional[int] = None, offset: int = 0,
                  order: str = "") -> Dict[str, Any]:
    """GET /projects（方案 7.2）：我的项目（owner 或 active 成员；admin 治理列表
    是 /admin/projects 后续票）。scope=all|owner|member（【补缺 #R32】）；
    默认 last_task_at 倒序、分页 ?limit=&offset= + 出参 total。
    scope 过滤按 project_members.role（评审2#R5）：members 表是权限判定唯一源，
    projects.owner_id 双写冗余列不参与判定；出参 members_preview=前 3 位 active
    成员展示名（【补缺 #R50】项目卡头像叠取数，评审2#R17）；point_count=项目
    点位数（W1/定稿① L57-60「12个点位」卡片单次取数——与 task_count 同在
    聚合侧取，不引入每项目一次 /points 的 N+1）。"""
    if scope not in ("all", "owner", "member"):
        raise HTTPException(status_code=400, detail="scope must be all/owner/member")
    uid = int(uid)
    where = ["p.status!='deleted'", "m.user_id=?", "m.status='active'"]
    if scope == "owner":
        where.append("m.role='owner'")
    elif scope == "member":
        where.append("m.role!='owner'")
    args: List[Any] = [uid]
    cond = " AND ".join(where)
    order_sql = "(agg.last_at IS NULL), agg.last_at DESC, p.created_at DESC"
    if order == "created_at_asc":
        order_sql = "p.created_at ASC"
    elif order == "created_at_desc":
        order_sql = "p.created_at DESC"
    elif order not in ("", "created_at_desc", "created_at_asc"):
        raise HTTPException(status_code=400,
                            detail="order must be created_at_desc/created_at_asc")
    base = (" FROM projects p"
            " JOIN project_members m ON m.project_id=p.id"
            " LEFT JOIN (SELECT project_id, COUNT(*) AS n, MAX(created_at) AS last_at"
            "            FROM project_tasks GROUP BY project_id) agg ON agg.project_id=p.id"
            " LEFT JOIN (SELECT project_id, COUNT(*) AS pn FROM project_points"
            "            GROUP BY project_id) pagg ON pagg.project_id=p.id"
            f" WHERE {cond}")
    c = _conn()
    try:
        total = c.execute("SELECT COUNT(*)" + base, args).fetchone()[0]
        sql = ("SELECT p.*, COALESCE(agg.n, 0) AS task_count, agg.last_at AS last_task_at,"
               " COALESCE(pagg.pn, 0) AS point_count,"
               " (SELECT COUNT(*) FROM project_members mm LEFT JOIN users uu ON uu.id=mm.user_id"
               "  WHERE mm.project_id=p.id AND mm.status='active'"
               "  AND (uu.id IS NULL OR uu.status='approved')) AS member_count,"
               " (SELECT u.display_name FROM users u WHERE u.id=p.owner_id) AS owner_display,"
               " (SELECT u.real_name FROM users u WHERE u.id=p.owner_id) AS owner_real,"
               " (SELECT u.username FROM users u WHERE u.id=p.owner_id) AS owner_uname,"
               " m.role AS my_mrole"
               + base + " ORDER BY " + order_sql)
        args2 = list(args)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args2 += [int(limit), int(offset or 0)]
        rows = c.execute(sql, args2).fetchall()
        # members_preview（【补缺 #R50】）：每项目前 3 位 active 成员展示名
        pmap: Dict[Any, List[str]] = {}
        if rows:
            prows = c.execute(
                "SELECT m.project_id, u.display_name, u.real_name, u.username"
                " FROM project_members m LEFT JOIN users u ON u.id=m.user_id"
                " WHERE m.project_id IN (%s) AND m.status='active'"
                " ORDER BY m.project_id, m.joined_at, m.id"
                % ",".join("?" * len(rows)), [r["id"] for r in rows]).fetchall()
            for pr in prows:
                bucket = pmap.setdefault(pr["project_id"], [])
                if len(bucket) < 3:
                    pu = ({"display_name": pr["display_name"], "real_name": pr["real_name"],
                           "username": pr["username"]} if pr["username"] is not None else None)
                    bucket.append(_member_display(pu))
    finally:
        c.close()
    projects = []
    admin_view = is_admin_uid(uid)   # 全局 admin 的 my_role 一律 'admin'（决策 #50）
    for r in rows:
        u = ({"display_name": r["owner_display"], "real_name": r["owner_real"],
              "username": r["owner_uname"]} if r["owner_uname"] is not None else None)
        projects.append({
            "id": r["id"], "name": r["name"], "status": r["status"],
            "my_role": "admin" if admin_view else r["my_mrole"],
            "owner_name": _member_display(u),
            "member_count": int(r["member_count"] or 0),
            "task_count": int(r["task_count"] or 0),
            "point_count": int(r["point_count"] or 0),   # W1/定稿① L57-60「N个点位」单次取数
            # 点位编号前缀（W1 评审 #14，同 _project_row_out）：③屏编号预览取数面
            "short_name": r["short_name"] or
            _auth_module()._project_short_name(r["name"]),
            "last_task_at": r["last_task_at"],
            "members_preview": pmap.get(r["id"], []),
        })
    return {"total": int(total), "projects": projects}


_STATUS_WORDS = {
    "QUEUED", "ANALYZING", "WAITING_FOR_USER_INPUT", "GENERATING_REPORT",
    "PENDING_REVIEW", "PENDING_PROFESSIONAL_REVIEW", "RETURNED", "APPROVED",
    "COMPLETED", "FAILED", "CANCELLED",
}


def list_project_tasks(pid: Any, statuses: Optional[Sequence[str]] = None,
                       limit: Optional[int] = None, offset: int = 0,
                       order: str = "") -> Dict[str, Any]:
    """GET /projects/{pid}/tasks（方案 7.2【补缺 #R33】/决策 #12）：只读
    project_tasks 归属索引 + 结构化摘要列，**不扫 17_运行数据/tasks 盘**
    （列表查询不扫盘是决策 #12 的硬口径；owner_name 由 users 表联查）。
    ?status= 支持逗号多值（如待审两态合并筛选）；非法状态词 → 400（7.1）；
    ?order=created_at_desc|asc（默认 desc，【补缺 #R32】）；分页 limit/offset + total。
    行含 finalized=已复核定稿（最新一轮 review_records.verdict=='pass'，读侧联
    库、禁止用 status 代指，评审2#R13）；未复核 False。"""
    status_list = [s for s in (statuses or []) if s]
    for s in status_list:
        if s not in _STATUS_WORDS:
            raise HTTPException(status_code=400, detail=f"invalid status filter: {s}")
    if order not in ("", "created_at_desc", "created_at_asc"):
        raise HTTPException(status_code=400,
                            detail="order must be created_at_desc/created_at_asc")
    where = ["t.project_id=?"]
    args: List[Any] = [int(pid)]
    if status_list:
        where.append("t.status IN (%s)" % ",".join("?" * len(status_list)))
        args += list(status_list)
    cond = " AND ".join(where)
    order_sql = "t.created_at DESC" if order != "created_at_asc" else "t.created_at ASC"
    base = (" FROM project_tasks t LEFT JOIN users u ON u.id=t.owner_uid"
            f" WHERE {cond}")
    c = _conn()
    try:
        total = c.execute("SELECT COUNT(*)" + base, args).fetchone()[0]
        sql = ("SELECT t.*, u.username AS owner_uname, u.display_name AS owner_display,"
               " u.real_name AS owner_real" + base + " ORDER BY " + order_sql)
        args2 = list(args)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args2 += [int(limit), int(offset or 0)]
        rows = c.execute(sql, args2).fetchall()
        # finalized（评审2#R13）：页内任务最新一轮 review_records 批量联查（不扫盘）
        fpass: Dict[str, bool] = {}
        if rows:
            _auth_module()._ensure_review_records(c)
            frows = c.execute(
                "SELECT r.task_id, r.verdict FROM review_records r"
                " WHERE r.task_id IN (%s)"
                " AND r.round=(SELECT MAX(r2.round) FROM review_records r2"
                "              WHERE r2.task_id=r.task_id)"
                % ",".join("?" * len(rows)), [r["task_id"] for r in rows]).fetchall()
            fpass = {fr["task_id"]: (fr["verdict"] == "pass") for fr in frows}
    finally:
        c.close()
    tasks = []
    for r in rows:
        u = ({"display_name": r["owner_display"], "real_name": r["owner_real"],
              "username": r["owner_uname"]} if r["owner_uname"] is not None else None)
        tasks.append({
            "task_id": r["task_id"], "status": r["status"] or "",
            "urgency": r["urgency"] or "", "hazard": r["hazard"] or "",
            "confidence": r["confidence"] or "", "risk_level": r["risk_level"] or "",
            "summary_text": r["summary_text"] or "", "cost_tier": r["cost_tier"] or "",
            "thumb_ref": r["thumb_ref"] or "", "image_count": int(r["image_count"] or 0),
            "created_at": r["created_at"], "owner_name": _member_display(u),
            "finalized": bool(fpass.get(r["task_id"], False)),
        })
    return {"total": int(total), "tasks": tasks}


def list_my_tasks(uid: Any, statuses: Optional[Sequence[str]] = None,
                  limit: Optional[int] = None, offset: int = 0,
                  order: str = "") -> Dict[str, Any]:
    """GET /api/v2/my-tasks（方案 7.2【补缺 #R9】，评审2#R14）：个人空间记录
    列表——project_tasks where project_id IS NULL AND owner_uid=uid（项目任务
    不入个人列表）；出参同 GET /projects/{pid}/tasks（含 finalized）；同样只经
    project_tasks 索引取数、不扫 17_运行数据/tasks 盘（决策 #12）。
    ?status= 逗号多值、非法状态词 → 400；?order=created_at_desc|asc；分页+total。"""
    status_list = [s for s in (statuses or []) if s]
    for s in status_list:
        if s not in _STATUS_WORDS:
            raise HTTPException(status_code=400, detail=f"invalid status filter: {s}")
    if order not in ("", "created_at_desc", "created_at_asc"):
        raise HTTPException(status_code=400,
                            detail="order must be created_at_desc/created_at_asc")
    where = ["t.project_id IS NULL", "t.owner_uid=?"]
    args: List[Any] = [int(uid)]
    if status_list:
        where.append("t.status IN (%s)" % ",".join("?" * len(status_list)))
        args += list(status_list)
    cond = " AND ".join(where)
    order_sql = "t.created_at DESC" if order != "created_at_asc" else "t.created_at ASC"
    base = (" FROM project_tasks t LEFT JOIN users u ON u.id=t.owner_uid"
            f" WHERE {cond}")
    c = _conn()
    try:
        total = c.execute("SELECT COUNT(*)" + base, args).fetchone()[0]
        sql = ("SELECT t.*, u.username AS owner_uname, u.display_name AS owner_display,"
               " u.real_name AS owner_real" + base + " ORDER BY " + order_sql)
        args2 = list(args)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args2 += [int(limit), int(offset or 0)]
        rows = c.execute(sql, args2).fetchall()
        fpass: Dict[str, bool] = {}
        if rows:
            _auth_module()._ensure_review_records(c)
            frows = c.execute(
                "SELECT r.task_id, r.verdict FROM review_records r"
                " WHERE r.task_id IN (%s)"
                " AND r.round=(SELECT MAX(r2.round) FROM review_records r2"
                "              WHERE r2.task_id=r.task_id)"
                % ",".join("?" * len(rows)), [r["task_id"] for r in rows]).fetchall()
            fpass = {fr["task_id"]: (fr["verdict"] == "pass") for fr in frows}
    finally:
        c.close()
    tasks = []
    for r in rows:
        u = ({"display_name": r["owner_display"], "real_name": r["owner_real"],
              "username": r["owner_uname"]} if r["owner_uname"] is not None else None)
        tasks.append({
            "task_id": r["task_id"], "status": r["status"] or "",
            "urgency": r["urgency"] or "", "hazard": r["hazard"] or "",
            "confidence": r["confidence"] or "", "risk_level": r["risk_level"] or "",
            "summary_text": r["summary_text"] or "", "cost_tier": r["cost_tier"] or "",
            "thumb_ref": r["thumb_ref"] or "", "image_count": int(r["image_count"] or 0),
            "created_at": r["created_at"], "owner_name": _member_display(u),
            "finalized": bool(fpass.get(r["task_id"], False)),
        })
    return {"total": int(total), "tasks": tasks}


# ====== 任务归属索引（决策 #12：索引非事实存储，事实=task JSON） ======

def index_task(task: Dict[str, Any]) -> None:
    """create 后同步写 project_tasks 行（方案 4.2）：归属/列表索引 + 点位挂靠
    （W2① point_id）+ image_count；摘要列建行时留空（报告端点缓存回写与 PATCH
    record 时按 W2 口径回填，见 sync_task_summary/task_summary_cols，禁止猜值）。"""
    c = _conn()
    try:
        with c:
            c.execute(
                "INSERT OR IGNORE INTO project_tasks"
                " (task_id, project_id, owner_uid, status, created_at, point_id, image_count)"
                " VALUES(?,?,?,?,?,?,?)",
                (task.get("task_id"), task.get("project_id"),
                 int(task.get("owner_uid") or 0), task.get("status") or "",
                 task.get("created_at") or _now_iso(),
                 task.get("point_id"),
                 len(task.get("image_hashes") or [])))
    finally:
        c.close()


def _task_json_path(task_id: str) -> Optional[Path]:
    if not task_id or "/" in task_id or "\\" in task_id or ".." in task_id:
        return None
    return _ROOT / "17_运行数据" / "tasks" / f"{task_id}.json"


def task_identity(task_id: str) -> Optional[Dict[str, Any]]:
    """读 project_tasks 拿 project_id/owner_uid（方案 7.3 第 2 条）；task JSON 缺行
    时兜底读 JSON 并补行；两者皆无 → None（→ 404）。"""
    c = _conn()
    try:
        row = c.execute(
            "SELECT task_id, project_id, owner_uid FROM project_tasks WHERE task_id=?",
            (task_id,)).fetchone()
        if row:
            return {"task_id": row["task_id"], "project_id": row["project_id"],
                    "owner_uid": int(row["owner_uid"] or 0)}
    finally:
        c.close()
    p = _task_json_path(task_id)
    if p is None or not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ident = {"task_id": task_id, "project_id": data.get("project_id"),
             "owner_uid": int(data.get("owner_uid") or 0)}
    c = _conn()
    try:
        with c:   # 缺行补行（7.3 第 2 条；point_id 同源回填，W2①）
            c.execute(
                "INSERT OR IGNORE INTO project_tasks"
                " (task_id, project_id, owner_uid, status, created_at, point_id, image_count)"
                " VALUES(?,?,?,?,?,?,?)",
                (task_id, ident["project_id"], ident["owner_uid"],
                 data.get("status") or "", data.get("created_at") or _now_iso(),
                 data.get("point_id"),
                 len(data.get("image_hashes") or [])))
    finally:
        c.close()
    return ident


def require_task_access(task_id: str, caller: Dict[str, Any], action: str) -> Dict[str, Any]:
    """任务归属三元判定（决策 #14/#15/#16，方案 7.3 第 2 条）：

    - 个人任务（project_id IS NULL 且 owner_uid>0）：仅 owner_uid==uid 得
      read/write/manage，其余（含全局 admin）→ 404；
    - 未归属任务（owner_uid==0 且 project_id IS NULL 的存量）：仅全局 admin 得
      read（write/manage → 403，不可写）；非 admin → 404；
    - 项目任务（project_id 非 NULL）：项目 deleted → 404；非成员/被移出 → 404；
      archived 只读（write/manage → 403，admin 同）；active 成员 read/write/manage
      均放行到 handler 层（创建者/owner/admin 细分在 task_write_ok/task_manage_ok，
      保持既有端点错误序契约）。
    创建者账号被删不归入未归属分支（【补缺 #R23】：项目任务可见性只看 project_id
    与成员状态）。"""
    ident = task_identity(task_id)
    if ident is None:
        raise HTTPException(status_code=404, detail="task not found")
    uid = int(caller.get("uid") or 0)
    pid, owner = ident["project_id"], int(ident["owner_uid"] or 0)
    if pid is not None:
        row = get_project(pid)
        if row is None or row["status"] == "deleted":
            raise HTTPException(status_code=404, detail="task not found")
        if get_project_role(uid, pid) is None:
            raise HTTPException(status_code=404, detail="task not found")
        if action != "read" and row["status"] == "archived":
            raise HTTPException(status_code=403, detail="project archived; read-only")
        return ident
    if owner > 0:
        if owner != uid:
            raise HTTPException(status_code=404, detail="task not found")
        return ident
    # 未归属存量：仅全局 admin 只读（决策 #14）
    if not is_admin(caller.get("role")):
        raise HTTPException(status_code=404, detail="task not found")
    if action != "read":
        raise HTTPException(status_code=403, detail="orphan task is read-only (admin)")
    return ident


def task_write_ok(task: Dict[str, Any], caller: Dict[str, Any]) -> bool:
    """write（submit/cancel/内容写，方案 7.2/决策 #15）：创建者，或项目任务的
    项目 owner/全局 admin（owner/admin 可提交任意记录）；个人任务仅创建者。"""
    owner = int(task.get("owner_uid") or 0)
    uid = int(caller.get("uid") or 0)
    if owner > 0 and owner == uid:
        return True
    return task_manage_ok(task, caller)


def task_manage_ok(task: Dict[str, Any], caller: Dict[str, Any]) -> bool:
    """manage（review verdict / owner 级行为，决策 #26）：项目任务=项目 owner/
    全局 admin（member 含自己创建的记录 → 403）；个人任务=创建者（W2 单层口径，
    自审自批残余风险随记录编辑/删除票与项目层使用逐步收窄）；未归属恒 False
    （admin 只读）。"""
    pid = task.get("project_id")
    owner = int(task.get("owner_uid") or 0)
    uid = int(caller.get("uid") or 0)
    if pid is None:
        return owner > 0 and owner == uid
    role = get_project_role(uid, pid)
    return role in ("owner", "admin")


# ====== W4：邀请域（方案 4.4/7.2 邀请表/决策 #5/#6/#7/#8/#23） ======
# 状态机：pending → accepted | rejected | revoked | expired（expired 惰性判定）；
# 非 pending 复操作一律 409。accept/reject 强制 invitee_id==token.uid 且
# status='pending'，否则一律 404（invitations.id 自增可枚举，决策 #6 硬约束）。
# 防骚扰（工单 W4③）：拒绝/被移出后 GEA_INVITE_EXPIRE_DAYS 天冷却、目标 pending
# 上限 50、expires_at 默认 +GEA_INVITE_EXPIRE_DAYS 天；频控三档落 rate_limits
# （search 10/分钟、invite 20/天、invited 20/天，env 可配，超限 429）。

_INVITE_ROLE_DEFAULT = "member"   # role 缺省与 MVP 唯一取值（【补缺 #R18】）
_INVITE_ROLES = ("member",)       # MVP 仅 member（通用改角色后置，方案 7.2）
_INVITE_STATUSES = ("pending", "accepted", "rejected", "revoked", "expired")
_PENDING_CAP = 50                 # 未决邀请上限：被邀请人全局与本项目双维度各 50（工单 W4③ ∪ 方案 4.4「每项目 50」，评审 W4#17）
_INVITE_CODE_LEN = 8              # 随机短码长度（【补缺 #R34】）


def _iso_at(days_delta: float = 0.0) -> str:
    """与 _now_iso 同格式的偏移时间串（冷却/过期边界计算；同偏移字典序可比）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S%z",
                         time.localtime(time.time() + days_delta * 86400.0))


def _invite_expire_days() -> int:
    return int(_auth_module().INVITE_EXPIRE_DAYS)


def _user_brief(uid: Any) -> Dict[str, Any]:
    """用户最小出参 user_id/username/display_name/org（方案 4.4 四字段，不回手机号）。"""
    u = _auth_module().get_user(int(uid)) if uid is not None else None
    if not u:
        return {"user_id": int(uid or 0), "username": "", "display_name": "已注销用户",
                "org": ""}
    return {"user_id": int(u["id"]), "username": u.get("username") or "",
            "display_name": _member_display(u), "org": u.get("org") or ""}


_INVITE_SELECT = ("SELECT i.*, p.name AS pname, p.status AS pstatus"
                  " FROM invitations i LEFT JOIN projects p ON p.id=i.project_id")


def _invite_out(r: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """邀请出参（方案 7.2：id/invite_code/status/expires_at + project/inviter/
    invitee 摘要；【补缺 #R34】出参补 invite_code/status）。"""
    if not r:
        return None
    return {"id": r["id"], "project_id": r["project_id"],
            "project": {"id": r["project_id"], "name": r["pname"] or "",
                        "status": r["pstatus"] or ""},
            "inviter": _user_brief(r["inviter_id"]),
            "invitee": _user_brief(r["invitee_id"]),
            "invite_code": r["invite_code"], "status": r["status"],
            "created_at": r["created_at"], "expires_at": r["expires_at"],
            "responded_at": r["responded_at"]}


def _expire_stale(c: sqlite3.Connection, extra_sql: str = "",
                  args: Sequence[Any] = ()) -> None:
    """惰性过期（方案 4.4）：pending 且 expires_at<now → expired（responded_at=now）。"""
    now = _now_iso()
    c.execute(
        "UPDATE invitations SET status='expired', responded_at=?"
        " WHERE status='pending' AND expires_at<?" + extra_sql, (now, now, *args))


def _cooldown_blocked(c: sqlite3.Connection, pid: Any, invitee_id: int) -> bool:
    """防骚扰冷却（工单 W4③/方案 4.4）：同一 (project_id, invitee_id) 在「被拒绝」
    或「被移出项目」后 GEA_INVITE_EXPIRE_DAYS 天（默认 7，与邀请有效期同值，
    方案 9.6）内再邀 → True（调用方 409）。时间源：invitations.rejected 的
    responded_at、project_members.status='removed' 的 left_at；自己退出（left）
    不触发冷却。"""
    start = _iso_at(-_invite_expire_days())
    hit = c.execute(
        "SELECT 1 FROM invitations WHERE project_id=? AND invitee_id=?"
        " AND status='rejected' AND responded_at IS NOT NULL AND responded_at>?"
        " LIMIT 1", (pid, invitee_id, start)).fetchone()
    if hit:
        return True
    hit = c.execute(
        "SELECT 1 FROM project_members WHERE project_id=? AND user_id=?"
        " AND status='removed' AND left_at IS NOT NULL AND left_at>?"
        " LIMIT 1", (pid, invitee_id, start)).fetchone()
    return bool(hit)


def _new_invite_code(c: sqlite3.Connection) -> str:
    """随机 8 位短码（【补缺 #R34】唯一索引兜底碰撞重试）。"""
    for _ in range(8):
        code = secrets.token_hex(_INVITE_CODE_LEN // 2).upper()
        if not c.execute("SELECT 1 FROM invitations WHERE invite_code=? LIMIT 1",
                         (code,)).fetchone():
            return code
    raise HTTPException(status_code=500, detail="invite code allocation failed")


def _status_filter(status: str) -> List[str]:
    """?status= 逗号多值（【补缺 #R32】）；非白名单词 → 400。"""
    vals = [s.strip() for s in (status or "").split(",") if s.strip()]
    bad = [s for s in vals if s not in _INVITE_STATUSES]
    if bad:
        raise HTTPException(status_code=400, detail=f"invalid status: {sorted(bad)}")
    return vals


def _can_invite(row: Dict[str, Any], uid: int) -> None:
    """发起邀请权限（方案 4.4【评审修订 #12】）：非成员/软删不可见 → 404；
    member 默认不可邀请（防骚扰）→ 403（invite_policy='all_members' 为唯一展开
    开关【补缺 #R45】）；archived 项目 write/manage 拒 → 403；owner/admin 放行。"""
    role = get_project_role(uid, row["id"])
    if role is None:
        raise HTTPException(status_code=404, detail="project not found")
    if row["status"] == "archived":
        raise HTTPException(status_code=403, detail="project archived; read-only")
    if role in ("owner", "admin"):
        return
    if (row.get("invite_policy") or "owner_only") == "all_members":
        return
    raise HTTPException(status_code=403, detail="member cannot invite")


def create_invitation(pid: Any, inviter_uid: Any, invitee_id: Any,
                      role: Any = None) -> Dict[str, Any]:
    """POST /projects/{pid}/invitations（方案 7.2/4.4/决策 #5）：定向邀请绑定
    invitee_id；role 缺省 member、MVP 仅接受 member（【补缺 #R18】其余 → 400）。
    校验序（7.1 错误码）：项目不可见 404 / 无权或 archived 403 / 参数 400 /
    目标不存在 404、非 approved 400 / 已是 active 成员 409 / 重复 pending 409 /
    冷却期 409（拒绝或被移出后 7 天内再邀，工单 W4③）/ 目标 pending 总数 ≥50
    409（工单 W4③）/ 频控 429（发起 GEA_RATE_INVITE_PER_DAY=20/天/发起人、
    被邀 GEA_RATE_INVITED_PER_DAY=20/天/人，落 rate_limits）。
    落库：status='pending'、invite_code 随机 8 位、expires_at=now+GEA_INVITE_EXPIRE_
    DAYS 天（默认 7，【补缺 #R47】）。频控按成功投递计数（校验失败的请求不耗额度）。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    inviter_uid = int(inviter_uid)
    _can_invite(row, inviter_uid)
    if role is not None and role not in _INVITE_ROLES:
        raise HTTPException(status_code=400, detail="role must be member")
    if isinstance(invitee_id, bool) or not isinstance(invitee_id, int):
        # 只接受 JSON 整数（评审 W4#7）：float/bool/str 一律 400，禁 int() 静默截断
        raise HTTPException(status_code=400, detail="invalid user_id")
    invitee_id = int(invitee_id)
    am = _auth_module()
    invitee = am.get_user(invitee_id)
    if not invitee:
        raise HTTPException(status_code=404, detail="user not found")
    if invitee.get("status") != "approved":
        raise HTTPException(status_code=400, detail="user not available")
    now = _now_iso()
    c = _conn()
    try:
        m = c.execute(
            "SELECT id, status FROM project_members WHERE project_id=? AND user_id=?",
            (row["id"], invitee_id)).fetchone()
        if m and m["status"] == "active":
            raise APIError(status_code=409, detail="already a member",
                           code="already_member")
        with c:
            # 惰性过期须落库（评审 W4#1）：否则 close 即回滚，去重/上限计数读到假 pending
            _expire_stale(c, " AND project_id=? AND invitee_id=?", (row["id"], invitee_id))
        dup = c.execute(
            _INVITE_SELECT + " WHERE i.project_id=? AND i.invitee_id=?"
            " AND i.status='pending' LIMIT 1", (row["id"], invitee_id)).fetchone()
        if dup:
            # 重复 pending：409 并返回既有邀请（方案 4.4 去重行，评审 W4#6/#19）
            raise APIError(status_code=409, detail="invitation already pending",
                           code="invite_duplicate",
                           extra={"invitation": _invite_out(dict(dup))})
        if _cooldown_blocked(c, row["id"], invitee_id):
            raise APIError(
                status_code=409,
                detail="invite cooldown after reject/removal within 7 days",
                code="invite_cooldown")
        n = c.execute(
            "SELECT COUNT(*) AS n FROM invitations WHERE invitee_id=? AND status='pending'",
            (invitee_id,)).fetchone()
        n_proj = c.execute(
            "SELECT COUNT(*) AS n FROM invitations WHERE project_id=? AND status='pending'",
            (row["id"],)).fetchone()
        # 双维度 pending 上限（方案 4.4「每项目 50」∪ 工单 W4③「被邀请人全局 50」，
        # 评审 W4#17）：任一维度满即 409
        if int(n["n"] or 0) >= _PENDING_CAP or int(n_proj["n"] or 0) >= _PENDING_CAP:
            raise APIError(status_code=409, detail="too many pending invitations",
                           code="too_many_pending")
        if not am.rate_limit_peek(inviter_uid, "invite", am.RATE_INVITE_PER_DAY):
            raise APIError(status_code=429, detail="rate limit exceeded",
                           code="invite_rate_limit")
        if not am.rate_limit_peek(invitee_id, "invited", am.RATE_INVITED_PER_DAY):
            raise APIError(status_code=429, detail="rate limit exceeded",
                           code="invited_rate_limit")
        code = _new_invite_code(c)
        exp = _iso_at(_invite_expire_days())
        with c:
            # 频控占额与投递同事务（评审 W4#2）：原子占额（单语句 count<limit 门闩）
            # 且 bump 失败整体回滚——不白耗另一档计数、成功投递才计数
            if not am.rate_limit_bump_conn(c, inviter_uid, "invite",
                                           am.RATE_INVITE_PER_DAY):
                raise APIError(status_code=429, detail="rate limit exceeded",
                               code="invite_rate_limit")
            if not am.rate_limit_bump_conn(c, invitee_id, "invited",
                                           am.RATE_INVITED_PER_DAY):
                raise APIError(status_code=429, detail="rate limit exceeded",
                               code="invited_rate_limit")
            cur = c.execute(
                "INSERT INTO invitations(project_id, inviter_id, invitee_id, invite_code,"
                " status, created_at, expires_at) VALUES(?,?,?,?, 'pending', ?, ?)",
                (row["id"], inviter_uid, invitee_id, code, now, exp))
        iid = int(cur.lastrowid)
    finally:
        c.close()
    return {"invitation": _invite_out(_get_invite_row(iid))}


def _get_invite_row(iid: Any) -> Optional[Dict[str, Any]]:
    try:
        iid = int(iid)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid invitation id")
    c = _conn()
    try:
        r = c.execute(_INVITE_SELECT + " WHERE i.id=?", (iid,)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def respond_invitation(iid: Any, uid: Any, accept: bool) -> Dict[str, Any]:
    """POST /invitations/{iid}/accept|reject（方案 7.2/决策 #6）：强制
    invitee_id==token.uid 且 status='pending'，否则一律 404（id 自增可枚举，防替
    他人接受把自己写进 project_members——硬约束）；已 accepted/rejected/revoked/
    expired 的复操作 → 409（决策 #6）；过期邀请先惰性置 expired 再 409（工单
    W4③：expires_at=now+GEA_INVITE_EXPIRE_DAYS 天）。
    accept（决策 #7）：落 project_members(status='active') + 邀请置 accepted，
    无二次审批；项目非 active（归档/软删）→ 409（【补缺 #R24】）。令牌不携带
    项目上下文，权限每请求实时查 project_members（决策 #8）——移出成员后旧令牌
    下一请求即失效。reject 置 rejected（responded_at 起算冷却，工单 W4③）。"""
    uid = int(uid)
    c = _conn()
    try:
        r = c.execute("SELECT * FROM invitations WHERE id=?", (int(iid),)).fetchone()
        if not r or int(r["invitee_id"]) != uid:
            raise HTTPException(status_code=404, detail="invitation not found")
        now = _now_iso()
        with c:   # 惰性过期（pending 且已过时限 → expired）
            c.execute(
                "UPDATE invitations SET status='expired', responded_at=?"
                " WHERE id=? AND status='pending' AND expires_at<?", (now, r["id"], now))
        st = c.execute("SELECT status FROM invitations WHERE id=?",
                       (r["id"],)).fetchone()
        if not st or st["status"] != "pending":
            # 复操作（accepted/rejected/revoked/expired 再调）→ 409（决策 #6）
            raise APIError(status_code=409, detail="invitation already handled",
                           code="already_handled")
        if accept:
            prow = get_project(r["project_id"])
            if prow is None or prow["status"] != "active":
                raise APIError(status_code=409, detail="project not active",
                               code="project_not_active")
            with c:
                # 终态 CAS 先行（并发不撕裂）：同一事务内先抢占 pending→accepted，
                # rowcount!=1 说明已被并发 accept/revoke 抢先 → 整体回滚 409，再落
                # 成员行（accepted⇔active 原子一致，无「revoked 却入会」半态）
                cur = c.execute(
                    "UPDATE invitations SET status='accepted', responded_at=? WHERE id=?"
                    " AND status='pending'", (now, r["id"]))
                if cur.rowcount != 1:
                    raise APIError(status_code=409,
                                   detail="invitation already handled",
                                   code="already_handled")
                try:
                    cur = c.execute(
                        "UPDATE project_members SET status='active', role=?, joined_at=?,"
                        " left_at=NULL, invited_by=? WHERE project_id=? AND user_id=?",
                        (_INVITE_ROLE_DEFAULT, now, r["inviter_id"], r["project_id"], uid))
                    if cur.rowcount != 1:
                        c.execute(
                            "INSERT INTO project_members(project_id, user_id, role, status,"
                            " joined_at, invited_by) VALUES(?,?,?, 'active', ?, ?)",
                            (r["project_id"], uid, _INVITE_ROLE_DEFAULT, now,
                             r["inviter_id"]))
                except sqlite3.IntegrityError:
                    # 并发同人入会撞 UNIQUE(project_id,user_id)：整体回滚 409
                    raise APIError(status_code=409, detail="membership conflict",
                                   code="membership_conflict")
            return {"ok": True,
                    "project": _project_row_out(get_project(r["project_id"]))}
        with c:
            cur = c.execute(
                "UPDATE invitations SET status='rejected', responded_at=? WHERE id=?"
                " AND status='pending'", (now, r["id"]))
            if cur.rowcount != 1:
                raise APIError(status_code=409, detail="invitation already handled",
                               code="already_handled")
        return {"ok": True}
    finally:
        c.close()


def revoke_invitation(iid: Any, uid: Any) -> Dict[str, Any]:
    """DELETE /invitations/{iid}（方案 7.2【补缺 #R44】）：owner/admin 可撤销项目内
    任意 pending；inviter 可撤销自己发出的；受邀人自撤 → 403（应走 reject，
    7.1 可见但不允许）；其余 → 404（不可见）。非 pending 复操作 → 409；
    软删项目下的邀请 → 404（7.1 软删资源不可见）。"""
    uid = int(uid)
    c = _conn()
    try:
        r = c.execute("SELECT * FROM invitations WHERE id=?", (int(iid),)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="invitation not found")
        prow = get_project(r["project_id"])
        if prow is None or prow["status"] == "deleted":
            raise HTTPException(status_code=404, detail="invitation not found")
        inviter_view = int(r["inviter_id"]) == uid
        invitee_view = int(r["invitee_id"]) == uid
        admin_view = is_admin_uid(uid)
        mgr_view = get_project_role(uid, r["project_id"]) in ("owner", "admin")
        if not (inviter_view or invitee_view or admin_view or mgr_view):
            raise HTTPException(status_code=404, detail="invitation not found")
        if invitee_view and not (admin_view or mgr_view):
            raise HTTPException(status_code=403, detail="invitee cannot revoke; use reject")
        with c:
            cur = c.execute(
                "UPDATE invitations SET status='revoked', responded_at=?"
                " WHERE id=? AND status='pending'", (_now_iso(), r["id"]))
        if cur.rowcount != 1:
            raise APIError(status_code=409, detail="invitation already handled",
                           code="already_handled")
        return {"ok": True}
    finally:
        c.close()


def list_outgoing(pid: Any, uid: Any, status: str = "",
                  limit: Optional[int] = None, offset: int = 0) -> Dict[str, Any]:
    """GET /projects/{pid}/invitations（方案 7.2【补缺 #R18】）：我发出的（项目内
    仅 inviter_id==token.uid 的邀请——契约口径，评审 W4#8；owner/admin 可读；
    member → 403、非成员 → 404）。?status= 逗号多值筛选、?limit=&offset= + total
    （【补缺 #R32】）；默认 created_at 倒序；读取前惰性过期。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    require_project_admin(uid, row["id"], allow_archived=True)
    return _list_invitations(" AND i.project_id=? AND i.inviter_id=?",
                            (row["id"], int(uid)), status, limit, offset)


def list_incoming(uid: Any, status: str = "",
                  limit: Optional[int] = None, offset: int = 0) -> Dict[str, Any]:
    """GET /invitations（方案 7.2【补缺 #R34】）：我收到的（invitee_id==token.uid）。
    出参含 invite_code/status；?status= 逗号多值、分页 + total；默认 created_at
    倒序；读取前惰性过期。"""
    return _list_invitations(" AND i.invitee_id=?", (int(uid),),
                            status, limit, offset)


_PAGE_DEFAULT = 20   # 列表缺省页长（评审 W4#21：limit 缺省不再全量返回）
_PAGE_MAX = 100      # 列表页长上限（超限截到上限）


def _page_args(limit: Optional[int], offset: Any) -> tuple:
    """分页统一口径（评审 W4#5/#21）：limit 缺省 _PAGE_DEFAULT、封顶 _PAGE_MAX、
    下限 1；offset 下限 0；limit<1/offset<0/非整型 → 400（7.1 参数非法——
    LIMIT -1 全量、offset 静默忽略、search ?limit=0 取缺省一律废止）。"""
    if limit is None:
        limit = _PAGE_DEFAULT
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise HTTPException(status_code=400, detail="invalid limit")
    if offset is None:
        offset = 0
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise HTTPException(status_code=400, detail="invalid offset")
    return min(limit, _PAGE_MAX), offset


def _list_invitations(extra_where: str, extra_args: Sequence[Any], status: str,
                      limit: Optional[int], offset: int) -> Dict[str, Any]:
    vals = _status_filter(status)
    limit, offset = _page_args(limit, offset)
    c = _conn()
    try:
        with c:
            _expire_stale(c)   # 惰性过期须落库（评审 W4#1）：close 即回滚是假动作
        where = extra_where
        args: List[Any] = list(extra_args)
        if vals:
            where += " AND i.status IN (%s)" % ",".join("?" * len(vals))
            args += vals
        total = c.execute("SELECT COUNT(*) AS n FROM invitations i WHERE 1=1" + where,
                          args).fetchone()
        sql = _INVITE_SELECT + " WHERE 1=1" + where + " ORDER BY i.created_at DESC, i.id DESC"
        args2 = list(args) + [int(limit), int(offset)]
        sql += " LIMIT ? OFFSET ?"
        rows = c.execute(sql, args2).fetchall()
    finally:
        c.close()
    return {"total": int(total["n"] or 0),
            "invitations": [_invite_out(dict(r)) for r in rows]}


def invitation_by_code(code: Any, uid: Any) -> Dict[str, Any]:
    """GET /invitations/by-code?code=（方案 7.2【补缺 #R34】）：按邀请码解析，仅返回
    本人 pending 命中项 {invitation, project}；非本人/非 pending/码不存在 → 404
    （唯一索引保证单命中；过期先惰性置 expired 再 404）。"""
    code = (str(code or "")).strip()
    if not code:
        raise HTTPException(status_code=400, detail="code required")
    c = _conn()
    try:
        r = c.execute(_INVITE_SELECT + " WHERE i.invite_code=?", (code,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="invitation not found")
        row = dict(r)
        if int(row["invitee_id"]) != int(uid):
            raise HTTPException(status_code=404, detail="invitation not found")
        now = _now_iso()
        with c:
            c.execute(
                "UPDATE invitations SET status='expired', responded_at=?"
                " WHERE id=? AND status='pending' AND expires_at<?",
                (now, row["id"], now))
        st = c.execute("SELECT status FROM invitations WHERE id=?",
                       (row["id"],)).fetchone()
        if not st or st["status"] != "pending":
            raise HTTPException(status_code=404, detail="invitation not found")
        out = _invite_out(_get_invite_row(row["id"]))
        return {"invitation": out, "project": out["project"]}
    finally:
        c.close()


# ====== W1：点位域（定稿§三②③④、§四②③④、D5/D11/D15/D18） ======
# 编号：code = f'{short_name}-{seq:02d}'（seq 从 1，两位补零、≥100 自然三位），
# 取号 COALESCE(MAX(seq),0)+1 且撞 UNIQUE(project_id,seq)/(project_id,code) 即
# 重取（范式 auth_module.add_review_record:733-747）。short_name 由 create_project
# 写入、生成规则单点定义在 auth_module._project_short_name（D19：改名不同步）。
# 权限：读=项目成员（require_project read，路由层）；写=require_project write
# （非成员/软删 404、archived 403）；重命名/废弃**仅建点人本人**——他人 403、
# 全局 admin 同样 403（定稿 L27；与 W4 成员/邀请域的 admin 超集口径故意不同）。
# 读侧全部走 SQLite（project_points/project_tasks/record_tags），**不扫
# 17_运行数据/tasks 盘**（决策 #12 硬口径，同 list_project_tasks）。

_POINT_NOTE_MAX = 50                     # 备注名上限（定稿§三③ L98）
_POINT_STATUSES = ("active", "abandoned")

# 点位取数（列表与详情共用）：记录数 + 最近一次判别的紧急等级（D18 着色取数面）。
# last_urgency 口径（W1 评审 #4/#12 定死，作为 W2 端到端验收口径）：取该点
# project_tasks 中 **urgency 非空** 且 created_at 最大的那一行——「最近一次判别」
# 指最近一次**出了等级**的判别；在途/失败记录（urgency=''，建单即产生）不冲淡
# 已有的有效等级（否则任何点只要最新一单在途就变灰，与定稿 D18/L257「与该点最近
# 一次判别等级一致」冲突）。该点全部行都无等级（未判别或全在途）→ ''，前端按灰
# 处理；取不到即 ''，**禁止猜值**（不由 status/其他字段派生）。
# 两个子查询与详情记录查询都同时约束 t.project_id=p.project_id：project_tasks.
# project_id 是冗余列，归属错配（W2 写入面 bug/人工直插）时不得把别项目的记录
# 计进本项目 task_count / 记录列表（W1 评审 #5）。
# 着色优先级（W1 评审 #16，UI 契约）：status=='abandoned' → 灰优先，前端不得再用
# last_urgency 上色（定稿 L114「废弃后标记变灰」优先于 L257 的等级着色）；本接口
# 仍原样返回该点的历史最后等级（记录可查、不得因废弃丢信息）。
_POINT_SELECT = (
    "SELECT p.*, u.username AS cb_uname, u.display_name AS cb_display, u.real_name AS cb_real,"
    " (SELECT COUNT(*) FROM project_tasks t"
    "  WHERE t.point_id=p.id AND t.project_id=p.project_id) AS task_count,"
    " (SELECT t2.urgency FROM project_tasks t2"
    "  WHERE t2.point_id=p.id AND t2.project_id=p.project_id AND t2.urgency!=''"
    "  ORDER BY t2.created_at DESC, t2.task_id DESC LIMIT 1) AS last_urgency"
    " FROM project_points p LEFT JOIN users u ON u.id=p.created_by")


def _point_created_by_name(r: Dict[str, Any]) -> str:
    """建点人展示名（creator 账号被删 → 「已注销用户」占位，同 _member_display 口径）。"""
    u = ({"display_name": r.get("cb_display"), "real_name": r.get("cb_real"),
          "username": r.get("cb_uname")} if r.get("cb_uname") is not None else None)
    return _member_display(u)


def _point_out(r: Dict[str, Any], uid: Any) -> Dict[str, Any]:
    """点位出参（定稿§四②③④）：id/project_id/code/note_name/lat/lng/status/
    created_by/created_by_name/created_at/updated_at + last_urgency/task_count/
    can_manage。can_manage=**建点人本人**（全局 admin 亦 false，定稿 L27：
    点位域无 admin 旁路）。着色优先级（评审 #16）：status=='abandoned' 优先变灰
    （定稿 L114），last_urgency 仍返回历史最后等级供记录页展示，但前端不得据此
    给废弃点上色。"""
    cb = int(r["created_by"] or 0)
    return {
        "id": r["id"], "project_id": r["project_id"], "code": r["code"],
        "note_name": r.get("note_name") or "",
        "lat": r["lat"], "lng": r["lng"], "status": r["status"],
        "created_by": cb, "created_by_name": _point_created_by_name(r),
        "created_at": r["created_at"], "updated_at": r["updated_at"],
        "last_urgency": r.get("last_urgency") or "",
        "task_count": int(r.get("task_count") or 0),
        "can_manage": cb == int(uid or 0) and cb > 0,
    }


def _point_by_id(pid: Any, point_id: Any) -> Optional[Dict[str, Any]]:
    """按 (project_id, point_id) 取点（跨项目视同不存在，方案 7.1 不可见 → 404）。"""
    try:
        pid, point_id = int(pid), int(point_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid point id")
    c = _conn()
    try:
        r = c.execute(_POINT_SELECT + " WHERE p.id=? AND p.project_id=?",
                      (point_id, pid)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def _require_point(pid: Any, point_id: Any) -> Dict[str, Any]:
    r = _point_by_id(pid, point_id)
    if r is None:
        raise HTTPException(status_code=404, detail="point not found")
    return r


def _point_view(pid: Any, point_id: Any, uid: Any) -> Dict[str, Any]:
    """点位出参视图（写操作回读用：落库后按同一出参形状回读，禁漏原始列）。"""
    return _point_out(_require_point(pid, point_id), uid)


def create_point(pid: Any, uid: Any, lat: float, lng: float,
                 note_name: str = "") -> Dict[str, Any]:
    """建点（定稿§三③/D5）：{lat, lng, note_name?} → 点位出参；编号自动生成
    （项目简称-序号，如 马边-01）；坐标 gcj02 原值 6 位小数入库、不转换。

    并发取号：MAX(seq)+1 与 INSERT 唯一化（UNIQUE(project_id,seq)/
    (project_id,code)），撞约束即重取（范式 auth_module.add_review_record）
    ——并发建点恒 code/seq 不重复。项目不可见/软删 404、archived 403 由路由层
    require_project('write') 先判（身份先于值）。"""
    row = get_project(pid)
    if row is None or row["status"] == "deleted":
        raise HTTPException(status_code=404, detail="project not found")
    pid_i, uid_i = int(row["id"]), int(uid or 0)
    short = (row.get("short_name") or "").strip() or \
        _auth_module()._project_short_name(row["name"])
    now = _now_iso()
    c = _conn()
    try:
        for _ in range(8):
            seq = int(c.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM project_points WHERE project_id=?",
                (pid_i,)).fetchone()[0] or 0) + 1
            code = f"{short}-{seq:02d}"
            try:
                with c:
                    cur = c.execute(
                        "INSERT INTO project_points(project_id, seq, code, note_name,"
                        " lat, lng, status, created_by, created_at, updated_at)"
                        " VALUES(?,?,?,?,?,?, 'active', ?, ?, ?)",
                        (pid_i, seq, code, note_name or "", float(lat), float(lng),
                         uid_i, now, now))
            except sqlite3.IntegrityError:
                continue   # 号被并发占用（UNIQUE 撞约束）→ 重取
            return _point_view(pid_i, int(cur.lastrowid), uid_i)
        raise HTTPException(status_code=500, detail="point code allocation failed")
    finally:
        c.close()


def list_points(pid: Any, uid: Any, status: str = "") -> Dict[str, Any]:
    """GET /projects/{pid}/points（定稿§四② L82/D18）：{total, points}；
    ?status= 逗号多值（active/abandoned，非白名单词 → 400），缺省全量；
    编号升序（ORDER BY seq＝编号自然序：同项目同前缀 + 两位补零）；
    last_urgency=该点最近一次**出了等级**的判别（urgency 非空的最新一行；全在途/
    未判别 → ''，禁止猜值）、task_count=该点记录数、can_manage=建点人本人
    （admin 亦 false）；status=='abandoned' 的点前端按灰上色优先于 last_urgency
    （定稿 L114 优先于 L257，评审 #16）。"""
    vals = [s.strip() for s in (status or "").split(",") if s.strip()]
    bad = [s for s in vals if s not in _POINT_STATUSES]
    if bad:
        raise HTTPException(status_code=400, detail=f"invalid status: {sorted(bad)}")
    where = ["p.project_id=?"]
    args: List[Any] = [int(pid)]
    if vals:
        where.append("p.status IN (%s)" % ",".join("?" * len(vals)))
        args += vals
    c = _conn()
    try:
        rows = c.execute(
            _POINT_SELECT + " WHERE " + " AND ".join(where) + " ORDER BY p.seq, p.id",
            args).fetchall()
    finally:
        c.close()
    points = [_point_out(dict(r), uid) for r in rows]
    return {"total": len(points), "points": points}


def point_detail(pid: Any, point_id: Any, uid: Any) -> Dict[str, Any]:
    """GET /projects/{pid}/points/{point_id}（定稿§四④ L100-117）：{point, total,
    records}；记录条目字段**恰为** {task_id, created_at, owner_name, urgency,
    hazard, tags, status}（D15：无修改次数；D13：界面不显示修改痕迹 → 读侧
    不出 revision 任何字段），created_at 倒序（时间倒序，定稿 L117）；tags 读
    record_tags（W2 写入、W3 筛选）。跨项目/不存在 → 404。
    last_urgency 口径同列表（urgency 非空的最新一行；全在途/未判别 → ''）；
    point.status=='abandoned' 时前端按灰上色优先于 last_urgency（评审 #16）。"""
    row = _require_point(pid, point_id)
    c = _conn()
    try:
        rows = c.execute(
            "SELECT t.task_id, t.created_at, t.urgency, t.hazard, t.status,"
            " u.username AS owner_uname, u.display_name AS owner_display,"
            " u.real_name AS owner_real"
            " FROM project_tasks t LEFT JOIN users u ON u.id=t.owner_uid"
            " WHERE t.point_id=? AND t.project_id=?"
            " ORDER BY t.created_at DESC, t.task_id DESC",
            (int(row["id"]), int(row["project_id"]))).fetchall()
        tag_map: Dict[str, List[str]] = _tags_for_tasks(
            c, [r["task_id"] for r in rows])   # ④ 与 W3 筛选/导出同一标签取数面
    finally:
        c.close()
    records = []
    for r in rows:
        u = ({"display_name": r["owner_display"], "real_name": r["owner_real"],
              "username": r["owner_uname"]} if r["owner_uname"] is not None else None)
        records.append({
            "task_id": r["task_id"], "created_at": r["created_at"],
            "owner_name": _member_display(u),
            "urgency": r["urgency"] or "", "hazard": r["hazard"] or "",
            "tags": tag_map.get(r["task_id"], []), "status": r["status"] or "",
        })
    return {"point": _point_out(row, uid), "total": len(records), "records": records}


def rename_point(pid: Any, point_id: Any, uid: Any, note_name: str) -> Dict[str, Any]:
    """改备注名（定稿§四④ L110 ✎/§二 L27）：仅**建点人本人**——他人与全局 admin
    一律 403（点位域无 admin 旁路；与 W4 成员/邀请域 admin 超集口径故意不同）；
    跨项目/不存在 → 404。返回更新后的点位出参。"""
    r = _require_point(pid, point_id)
    if int(r["created_by"] or 0) != int(uid or 0) or int(r["created_by"] or 0) <= 0:
        raise HTTPException(status_code=403,
                            detail="only the point creator can rename the point")
    c = _conn()
    try:
        with c:
            c.execute("UPDATE project_points SET note_name=?, updated_at=? WHERE id=?",
                      (note_name or "", _now_iso(), int(r["id"])))
    finally:
        c.close()
    return _point_view(r["project_id"], r["id"], uid)


def abandon_point(pid: Any, point_id: Any, uid: Any) -> Dict[str, Any]:
    """废弃点位（定稿 D11/L114）：status→'abandoned' + abandoned_at/by，
    **不删任何判别记录行**（记录保留可查）；仅**建点人本人**（他人与全局 admin
    一律 403）；跨项目/不存在 → 404；重复废弃 → 409（状态机，CAS 落账防并发
    双废）；恢复废弃本期不做（后续票登记，定稿只定义「废弃」单向）。"""
    r = _require_point(pid, point_id)
    if int(r["created_by"] or 0) != int(uid or 0) or int(r["created_by"] or 0) <= 0:
        raise HTTPException(status_code=403,
                            detail="only the point creator can abandon the point")
    now = _now_iso()
    c = _conn()
    try:
        with c:
            cur = c.execute(
                "UPDATE project_points SET status='abandoned', abandoned_at=?,"
                " abandoned_by=?, updated_at=? WHERE id=? AND status='active'",
                (now, int(uid or 0), now, int(r["id"])))
        if cur.rowcount != 1:
            raise HTTPException(status_code=409, detail="point already abandoned")
    finally:
        c.close()
    return _point_view(r["project_id"], r["id"], uid)


def delete_point(pid: Any, point_id: Any, uid: Any) -> Dict[str, Any]:
    """删除点位（云端实测反馈②/工单 W1 删除能力）：仅**建点人本人**——他人与
    全局 admin 一律 403（同 rename/abandon 口径，定稿 L27：点位域无 admin 旁路）；
    仅当该点**无判别记录**（task_count==0）时硬删除 project_points 行（**无
    status 过滤**：无记录的废弃（abandoned）点同样可硬删——工单口径只限定
    task_count==0；硬删后废弃留痕 abandoned_at/abandoned_by 一并物理消失，
    取舍登记见模块头 W1 点位域登记区）；有记录 →
    409（detail=「该点位已有判别记录，请使用废弃功能」+ code='point_has_records'，
    前端按 detail 提示走废弃；错误序：404 → 403 → 409，身份先于状态冲突）；
    跨项目/不存在 → 404（_require_point）；软删项目 404 / archived 403 由路由层
    require_project('write') 先判（同废弃口径）。

    判删原子：DELETE 带 NOT EXISTS(project_tasks 同项目挂靠) 子查询在同事务内
    复核——校验后并发建单恰落该点时删除不生效、改判 409，不会删掉已有记录的
    点（与 abandon 的 CAS 同款思路）。硬删仅移除 project_points 行，序号/编号
    随 UNIQUE 约束释放（新点可复用该 seq，无判别记录故无审计损失）；
    project_tasks/task JSON/record_tags 不动（验收 A5：记录保留可审计）。"""
    r = _require_point(pid, point_id)
    if int(r["created_by"] or 0) != int(uid or 0) or int(r["created_by"] or 0) <= 0:
        raise HTTPException(status_code=403,
                            detail="only the point creator can delete the point")
    c = _conn()
    try:
        with c:
            cur = c.execute(
                "DELETE FROM project_points WHERE id=? AND project_id=? AND NOT EXISTS ("
                "SELECT 1 FROM project_tasks t WHERE t.point_id=project_points.id"
                " AND t.project_id=project_points.project_id)",
                (int(r["id"]), int(r["project_id"])))
        if cur.rowcount != 1:
            raise APIError(status_code=409,
                           detail="该点位已有判别记录，请使用废弃功能",
                           code="point_has_records")
    finally:
        c.close()
    return {"ok": True, "deleted": 1}


# ====== W2：记录挂点位 / 标签 / 修改留档 / 摘要列（定稿 D1/D2/D4/D13/D14/D15/D18） ======
# 事实源：task JSON（record 覆盖层）；project_tasks 是归属/摘要索引（决策 #12），
# record_tags 供 W3 筛选索引，record_revisions 为静默留档（界面不显示修改痕迹，
# D13）。写序（死口径，工单(四)）：① 校验 → ② 表先写（record_tags 差异行 +
# record_revisions + 摘要列，同一事务）→ ③ task JSON（app_v2._update_task）；
# ③ 失败由调用方调 restore_record_edit 补偿（范式 auth_module.remove_review_record
# /restore_review_record:796-826），不允许「内容已生效但无留档」。
# 摘要列口径（工单(〇)/(五)）：与迁移侧一致——旧 schema（占位骨架）一律不派生、
# 列留空，禁止拿占位 E1 当真实等级；等价性由测试对照 16_scripts/migrate_v2_tasks.py
# 的 _is_old_schema_report/_summary_cols 锁定（不做运行时 import：服务端不依赖迁移脚本）。

# 字段 → task JSON 路径 → ⑥渲染槽 映射表（**可断言常量**，实现/测试/前端票同源；
# W2 评审 #1/#18 校正：槽名必须与 ⑥ 真实键位一致）。
# ⑥ 的 vm 键位取自 minipapp/pages/result/result.js 的 _buildVm（wxml 只读 vm.*）：
# W2 收口时实测 observations / treatmentImmediate / costLow+costHigh 为**报告侧**既有键；
# **W5 起 ⑥ 页新增 record 覆盖层专用槽 vm.causeText/planText/costText**（_buildVm 给默认空串、
# _loadRecord 按「record 优先，回落报告派生」赋值）——两组键位现同时存在：
#   tags          → record.tags[]        → ④标签行（point_records.tags）；⑥底部标签行为前端票新增槽
#   urgency       → record.urgency       → vm.urgency（报告侧 risk_assessment.urgency_level）
#   hazard        → record.hazard        → vm.primary（报告侧 hazard_type.primary）
#   description   → record.description   → vm.narrative（报告侧 geological_narrative）
#   cause_summary → record.cause_summary → vm.observations（报告侧 observations_summary）
#   plan_summary  → record.plan_summary  → vm.treatmentImmediate（报告侧 treatment_options.immediate_safety）
#   cost_digest   → record.cost_digest   → vm.costLow/vm.costHigh 的**格式化来源**；本槽是
#                  字符串摘要（如 '5~8'），vm.costLow/costHigh 是数值——前端要数值须自取
#                  cost_assessment.preliminary_estimate，本表只声明「值与来源」
# 前端只赋值不做派生：GET /analysis-tasks/{id}.record 已是 effective 值（W2③）。
RECORD_EDIT_SLOTS: Dict[str, Dict[str, Any]] = {
    "tags": {"json_path": "record.tags[]",
             "ui_slots": ("point_records.tags",),
             "planned_slots": ("result 底部标签行（前端票新增槽）",),
             "report_source": ""},
    "urgency": {"json_path": "record.urgency", "ui_slots": ("vm.urgency",),
                "planned_slots": (), "report_source": "risk_assessment.urgency_level"},
    "hazard": {"json_path": "record.hazard", "ui_slots": ("vm.primary",),
               "planned_slots": (), "report_source": "hazard_type.primary"},
    "description": {"json_path": "record.description", "ui_slots": ("vm.narrative",),
                    "planned_slots": (), "report_source": "geological_narrative"},
    "cause_summary": {"json_path": "record.cause_summary",
                      "ui_slots": ("vm.causeText", "vm.observations"),
                      "planned_slots": (),
                      "report_source": "observations_summary"},
    "plan_summary": {"json_path": "record.plan_summary",
                     "ui_slots": ("vm.planText", "vm.treatmentImmediate"),
                     "planned_slots": (),
                     "report_source": "treatment_options.immediate_safety"},
    "cost_digest": {"json_path": "record.cost_digest",
                    "ui_slots": ("vm.costText", "vm.costLow", "vm.costHigh"),
                    "planned_slots": (),
                    "report_source": "cost_assessment.preliminary_estimate（区间文本化）"},
}

# 可编辑字段序 = 映射表键序（单一来源，防两处定义漂移）
_RECORD_EDIT_FIELDS = tuple(RECORD_EDIT_SLOTS)
_URGENCY_LEVELS = ("E0", "E1", "E2", "E3", "E4")
_TAG_MAX_COUNT = 10          # 标签个数上限（D4）
_TAG_MAX_LEN = 20            # 单标签字数上限（D4）
_RECORD_TEXT_MAX = 2000      # 文本槽防御上限（定稿未定义；超限 400，登记）
# 新 schema 报告关键键（迁移侧 _is_old_schema_report 同款）：三者全缺即旧 schema
_REPORT_NEW_KEYS = ("hazard_type", "risk_assessment", "cost_assessment")


# ------ 字段校验（写入口共用：建单 tags 与 PATCH record 同一套） ------

def normalize_tags(tags: Any) -> List[str]:
    """标签规范化（D4）：≤10 条（按传入条目数）、每条去空白后 1~20 字、去重保序。
    非 list / 非字符串 / 空串 / 超限 → 400；None（缺省）→ []（建单缺省兼容）。
    W2 评审 #20：带机器可读 code（tags_invalid/tags_limit/tag_invalid/tag_too_long），
    供小程序 code→中文文案映射（与 W4 邀请域 APIError 口径一致）。
    **PATCH 路径显式 null 由调用方拦成 400**（不得当清空，评审 #3）。"""
    if tags is None:
        return []
    if not isinstance(tags, list):
        raise APIError(status_code=400, detail="tags must be a list", code="tags_invalid")
    if len(tags) > _TAG_MAX_COUNT:
        raise APIError(status_code=400,
                       detail=f"tags must be <= {_TAG_MAX_COUNT} items",
                       code="tags_limit")
    out: List[str] = []
    for t in tags:
        if not isinstance(t, str):
            raise APIError(status_code=400, detail="each tag must be a string",
                           code="tag_invalid")
        s = t.strip()
        if not s:
            raise APIError(status_code=400, detail="tag must not be empty",
                           code="tag_invalid")
        if len(s) > _TAG_MAX_LEN:
            raise APIError(status_code=400,
                           detail=f"tag must be <= {_TAG_MAX_LEN} chars",
                           code="tag_too_long")
        if s not in out:   # 去重保序
            out.append(s)
    return out


def record_text(field: str, value: Any) -> str:
    """记录文本槽校验（hazard/description/cause_summary/plan_summary/cost_digest）：
    必须字符串、去空白、≤_RECORD_TEXT_MAX；'' 合法（=清空覆盖层，回落到报告派生值）。
    W2 评审 #20：带机器码 field_invalid/field_too_long。"""
    if not isinstance(value, str):
        raise APIError(status_code=400, detail=f"{field} must be a string",
                       code="field_invalid")
    s = value.strip()
    if len(s) > _RECORD_TEXT_MAX:
        raise APIError(status_code=400,
                       detail=f"{field} must be <= {_RECORD_TEXT_MAX} chars",
                       code="field_too_long")
    return s


def record_urgency(value: Any) -> str:
    """紧急等级白名单（D14）：仅 E0~E4（非字符串/其余取值 → 400；空串亦 400——
    清空覆盖本期不做，登记后续票）。W2 评审 #20：机器码 urgency_invalid。"""
    if not isinstance(value, str) or value not in _URGENCY_LEVELS:
        raise APIError(status_code=400,
                       detail="urgency must be one of E0/E1/E2/E3/E4",
                       code="urgency_invalid")
    return value


# ------ 报告派生值（与 16_scripts/migrate_v2_tasks.py 同口径） ------

def is_placeholder_report(pr: Any) -> bool:
    """旧 schema（占位骨架）判定：professional_report 为非空 dict 且不含新结构关键键
    （hazard_type/risk_assessment/cost_assessment）→ True（**逐字对齐**迁移侧
    _is_old_schema_report:91-97：非 dict 或空 dict 一律 False——那时无键可派生，
    列留空由 report_summary_cols 保证）。"""
    if not isinstance(pr, dict) or not pr:
        return False
    return not (set(_REPORT_NEW_KEYS) & set(pr))


def report_summary_cols(pr: Any) -> Dict[str, str]:
    """新 schema 报告摘要列取值（口径同迁移侧 _summary_cols:100-119，逐字对齐；
    取不到留空、禁止猜值）：urgency ← risk_assessment.urgency_level；hazard ←
    hazard_type.primary；confidence ← hazard_type.confidence；risk_level ←
    risk_assessment.overall_risk；summary_text ← summary；cost_tier ←
    cost_assessment.cost_tier/tier。旧 schema（占位骨架）→ 全空。"""
    empty = {k: "" for k in ("urgency", "hazard", "confidence", "risk_level",
                             "summary_text", "cost_tier")}
    if not isinstance(pr, dict) or is_placeholder_report(pr):
        return empty
    ra = pr.get("risk_assessment") if isinstance(pr.get("risk_assessment"), dict) else {}
    ht = pr.get("hazard_type") if isinstance(pr.get("hazard_type"), dict) else {}
    conf = ht.get("confidence")
    if conf is None:
        conf = pr.get("confidence")
    cost = pr.get("cost_assessment") if isinstance(pr.get("cost_assessment"), dict) else {}
    tier = cost.get("cost_tier") or cost.get("tier") or pr.get("cost_tier") or ""
    return {
        "urgency": str(ra.get("urgency_level") or ""),
        "hazard": str(ht.get("primary") or ""),
        "confidence": str(conf or ""),
        "risk_level": str(ra.get("overall_risk") or ""),
        "summary_text": str(pr.get("summary") or ""),
        "cost_tier": str(tier) if isinstance(tier, str) else "",
    }


def _text_from(v: Any) -> str:
    """文本化（报告派生槽兜底用）：str 原样；list 逐项文本化后「；」连接；其余空串。"""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        parts = [_text_from(x) for x in v]
        return "；".join(p for p in parts if p)
    return ""


def _report_plan_text(pr: Dict[str, Any]) -> str:
    """报告侧「治理方案要点」兜底：treatment_options.immediate_safety 文本化
    （dict 形取该键；list 形逐项取，兼容占位骨架的 list 形态）。"""
    to = pr.get("treatment_options")
    if isinstance(to, dict):
        return _text_from(to.get("immediate_safety"))
    if isinstance(to, list):
        return _text_from([it.get("immediate_safety") for it in to if isinstance(it, dict)])
    return ""


def _report_cost_text(pr: Dict[str, Any]) -> str:
    """报告侧「造价暂估」兜底：cost_assessment.preliminary_estimate 区间文本化
    （{low, high} → 'low~high'；单值取单值；字符串原样）。W2 定义口径（定稿未定义
    该槽的报告侧形态），取不到留空。"""
    ca = pr.get("cost_assessment")
    if not isinstance(ca, dict):
        return ""
    pe = ca.get("preliminary_estimate")
    if isinstance(pe, str):
        return pe.strip()
    if isinstance(pe, dict):
        low, high = pe.get("low"), pe.get("high")
        if low is not None and high is not None:
            return f"{low}~{high}"
        if low is not None:
            return str(low)
        if high is not None:
            return str(high)
    return ""


def record_overlay(task: Dict[str, Any]) -> Dict[str, Any]:
    """record 覆盖层（task JSON 的 record 子对象；非 dict 视同无覆盖）。"""
    r = task.get("record")
    return r if isinstance(r, dict) else {}


def effective_record(task: Dict[str, Any]) -> Dict[str, Any]:
    """记录有效值（**单点函数**，D1/D2/D15）：逐字段「record 覆盖层非空 → 用覆盖层；
    否则用报告派生值；两都无 → ''（展示/导出为「—」）」。全部读侧（GET 任务/点位记录、
    W3 筛选与导出）统一经本函数，禁止各处自行派生。tags 仅来自覆盖层（报告侧无标签
    来源，D4 标签由判别人输入）。"""
    rec = record_overlay(task)
    pr = task.get("professional_report")
    cols = report_summary_cols(pr)
    has_report = isinstance(pr, dict) and bool(pr) and not is_placeholder_report(pr)
    derived = {
        "tags": [],
        "urgency": cols["urgency"],
        "hazard": cols["hazard"],
        "description": _text_from(pr.get("geological_narrative")) if has_report else "",
        "cause_summary": _text_from(pr.get("observations_summary")) if has_report else "",
        "plan_summary": _report_plan_text(pr) if has_report else "",
        "cost_digest": _report_cost_text(pr) if has_report else "",
    }
    out: Dict[str, Any] = {}
    for f in _RECORD_EDIT_FIELDS:
        if f == "tags":
            tags = [t for t in (rec.get("tags") or []) if isinstance(t, str) and t.strip()]
            out["tags"] = tags or derived["tags"]
        else:
            v = rec.get(f)
            out[f] = v.strip() if isinstance(v, str) and v.strip() else derived[f]
    return out


def task_summary_cols(task: Dict[str, Any]) -> Dict[str, str]:
    """project_tasks 摘要列回填取值（W2⑤）：urgency/hazard 取 effective_record
    （覆盖层优先，D18 着色链路）；desc/cause/plan/cost 四摘要取 effective_record
    文本；confidence/risk_level/summary_text/cost_tier 仍只认报告派生（覆盖层无对应
    字段，本期无生产者 → 留空，禁止猜值）。"""
    eff = effective_record(task)
    pr_cols = report_summary_cols(task.get("professional_report"))
    return {
        "urgency": eff["urgency"], "hazard": eff["hazard"],
        "confidence": pr_cols["confidence"], "risk_level": pr_cols["risk_level"],
        "summary_text": pr_cols["summary_text"], "cost_tier": pr_cols["cost_tier"],
        "desc_digest": eff["description"], "cause_digest": eff["cause_summary"],
        "plan_digest": eff["plan_summary"], "cost_digest": eff["cost_digest"],
    }


# ------ 建记录挂点位（工单(一)：项目内必填，个人空间缺省） ------

def require_point_for_task(uid: Any, point_id: Any, project_id: Any) -> Dict[str, Any]:
    """建记录时的点位归属校验（W1 点位域唯一入口；调用方须先 require_project
    (caller, project_id, 'write')——本函数只判点位：不存在/跨项目 → 404；
    已废弃 → 409；合法返回点位行。uid 参数保留统一入口签名（当前判定不需要）。"""
    try:
        point_id = int(point_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid point_id")
    p = _point_by_id(project_id, point_id)
    if p is None:
        raise HTTPException(status_code=404, detail="point not found")
    if p.get("status") != "active":
        raise HTTPException(status_code=409, detail="point abandoned; cannot attach records")
    return p


def point_brief(project_id: Any, point_id: Any) -> Optional[Dict[str, Any]]:
    """点位精简摘要（W2 评审 #19：⑥「结果 · 马边-03」取数面，与④同源）：
    {id, code, note_name, status}；点位不存在/无点位 → None（废弃点仍返回，
    由前端标灰，记录可查不丢信息）。"""
    if point_id in (None, "") or project_id in (None, ""):
        return None
    r = _point_by_id(project_id, point_id)
    if r is None:
        return None
    return {"id": r["id"], "code": r["code"], "note_name": r.get("note_name") or "",
            "status": r["status"]}


def task_owner_name(task: Dict[str, Any]) -> str:
    """判别人显示名（W2 评审 #19：⑥「判别人：张三」取数面，口径同④ _member_display；
    创建者账号被删 → 「已注销用户」占位）。"""
    return _member_display(_auth_module().get_user(int(task.get("owner_uid") or 0)))


# ------ 表侧落账（写序 ②）与补偿 ------

_SUMMARY_COLS_SQL = ("urgency", "hazard", "confidence", "risk_level", "summary_text",
                     "cost_tier", "desc_digest", "cause_digest", "plan_digest", "cost_digest")


def _summary_row(c: sqlite3.Connection, task_id: str) -> Optional[Dict[str, Any]]:
    row = c.execute(
        "SELECT " + ", ".join(_SUMMARY_COLS_SQL) + " FROM project_tasks WHERE task_id=?",
        (task_id,)).fetchone()
    return dict(row) if row else None


def _write_summary_cols(c: sqlite3.Connection, task_id: str, cols: Dict[str, str]) -> None:
    c.execute(
        "UPDATE project_tasks SET " + ", ".join(f"{k}=?" for k in _SUMMARY_COLS_SQL)
        + " WHERE task_id=?",
        tuple(cols[k] for k in _SUMMARY_COLS_SQL) + (task_id,))


def sync_task_summary(task: Dict[str, Any]) -> Dict[str, Any]:
    """摘要列回填（单事务；W2⑤ 报告端点缓存回写/**回读**路径）：按 task_summary_cols
    写 project_tasks 摘要列，返回回执（含旧值）供补偿；值未变化时不写库
    （回执 prev_cols=None → 补偿为无操作）；无索引行时不动（task_identity 懒补行
    口径不变）。"""
    tid = str(task.get("task_id") or "")
    cols = task_summary_cols(task)
    c = _conn()
    try:
        prev = _summary_row(c, tid)
        if prev is None:
            return {"task_id": tid, "prev_cols": None}
        if prev == cols:
            return {"task_id": tid, "prev_cols": None, "unchanged": True}
        with c:
            _write_summary_cols(c, tid, cols)
        return {"task_id": tid, "prev_cols": prev}
    finally:
        c.close()


def restore_task_summary(receipt: Optional[Dict[str, Any]]) -> None:
    """补偿：摘要列恢复回执中的旧值（无旧行/无回执 → 空操作）。"""
    if not receipt or receipt.get("prev_cols") is None:
        return
    c = _conn()
    try:
        with c:
            _write_summary_cols(c, str(receipt["task_id"]), receipt["prev_cols"])
    finally:
        c.close()


def add_task_tags(task: Dict[str, Any], tags: Sequence[str]) -> List[str]:
    """建单路径的标签落表（新建无差异、不落 revision）：逐条 INSERT OR IGNORE
    （UNIQUE(task_id,tag) 幂等）。返回本次标签列表，供失败补偿删除。"""
    tid = str(task.get("task_id") or "")
    pid = task.get("project_id")
    now = task.get("created_at") or _now_iso()
    c = _conn()
    try:
        with c:
            for tag in tags:
                c.execute(
                    "INSERT OR IGNORE INTO record_tags(task_id, project_id, tag, created_at)"
                    " VALUES(?,?,?,?)", (tid, pid, tag, now))
        return list(tags)
    finally:
        c.close()


def drop_task_tags(task_id: str, tags: Sequence[str]) -> None:
    """补偿：删除建单路径已落的标签行（按 (task_id, tag) 精确删）。"""
    if not tags:
        return
    c = _conn()
    try:
        with c:
            for tag in tags:
                c.execute("DELETE FROM record_tags WHERE task_id=? AND tag=?", (task_id, tag))
    finally:
        c.close()


def record_changes(task: Dict[str, Any], patch: Dict[str, Any]) -> tuple:
    """算 record 覆盖层新值与差异（幂等判据）：返回 (new_record, changes)。
    changes = {"fields": {f: {before, after}}, "tags_added": [...], "tags_removed": [...]}；
    diff 空 = 与当前覆盖层一致（含集合等价的重排）→ 返回 (new, {})，调用方 200 不落库。
    文本槽「''」= 清空该覆盖层字段（回落到报告派生值）；tags 按集合比较。"""
    rec = record_overlay(task)
    changes: Dict[str, Any] = {"fields": {}, "tags_added": [], "tags_removed": []}
    new: Dict[str, Any] = dict(rec)
    for f in _RECORD_EDIT_FIELDS:
        if f not in patch:
            continue
        if f == "tags":
            old_tags = [t for t in (rec.get("tags") or []) if isinstance(t, str) and t.strip()]
            new_tags = list(patch["tags"])
            if set(old_tags) != set(new_tags):
                # 顺序归一（W2 评审 #5/#22）：保留标签按表内既有 id 序在前，新增标签按
                # payload 顺序追加——与 record_tags 的 id 序**逐字同序**，④（ORDER BY id）
                # 与 ⑥/⑦（JSON 序）不再分叉（W3 导出同源）
                new_tags = ([t for t in old_tags if t in set(new_tags)]
                            + [t for t in new_tags if t not in set(old_tags)])
                changes["fields"]["tags"] = {"before": old_tags, "after": new_tags}
                changes["tags_added"] = [t for t in new_tags if t not in old_tags]
                changes["tags_removed"] = [t for t in old_tags if t not in new_tags]
                new["tags"] = new_tags
            else:
                # 集合等价（含仅重排）：不改写 JSON 顺序（表行序=旧序，保持两处一致）
                new["tags"] = old_tags or new_tags
        else:
            old_v = rec.get(f)
            old_v = old_v.strip() if isinstance(old_v, str) else ""
            new_v = patch[f]
            if old_v != new_v:
                changes["fields"][f] = {"before": old_v, "after": new_v}
            if new_v:
                new[f] = new_v
            else:
                new.pop(f, None)
    if isinstance(new.get("tags"), list) and not new["tags"]:
        new.pop("tags", None)
    return new, (changes if changes["fields"] else {})


def apply_record_edit(task: Dict[str, Any], new_record: Dict[str, Any],
                      changes: Dict[str, Any], editor_uid: Any) -> Dict[str, Any]:
    """PATCH record 的表侧落账（写序 ②，单事务）：① record_tags 差异行（增/删）
    ② record_revisions 留痕行（谁/何时/字段前后值；D13 界面不显示、后台留档）
    ③ project_tasks 摘要列按新覆盖层同步（D18/④/⑧ 取数面）。
    返回回执（revision_id / 本次增删标签 / 摘要列旧值 / project_id / edited_at）
    供 restore_record_edit 补偿。须在 app_v2 任务锁内、JSON 写入之前调用。"""
    tid = str(task.get("task_id") or "")
    pid = task.get("project_id")
    now = _now_iso()
    patched = dict(task)
    patched["record"] = new_record
    cols = task_summary_cols(patched)
    c = _conn()
    try:
        prev = _summary_row(c, tid)
        with c:
            for tag in changes.get("tags_added") or []:
                c.execute(
                    "INSERT OR IGNORE INTO record_tags(task_id, project_id, tag, created_at)"
                    " VALUES(?,?,?,?)", (tid, pid, tag, now))
            for tag in changes.get("tags_removed") or []:
                c.execute("DELETE FROM record_tags WHERE task_id=? AND tag=?", (tid, tag))
            cur = c.execute(
                "INSERT INTO record_revisions(task_id, editor_uid, edited_at, changes_json)"
                " VALUES(?,?,?,?)",
                (tid, int(editor_uid or 0), now,
                 json.dumps(changes, ensure_ascii=False, sort_keys=True)))
            rev_id = int(cur.lastrowid or 0)
            if prev is not None:
                _write_summary_cols(c, tid, cols)
        return {"task_id": tid, "project_id": pid, "editor_uid": int(editor_uid or 0),
                "edited_at": now, "revision_id": rev_id,
                "tags_added": list(changes.get("tags_added") or []),
                "tags_removed": list(changes.get("tags_removed") or []),
                "prev_cols": prev}
    finally:
        c.close()


def restore_record_edit(receipt: Optional[Dict[str, Any]]) -> None:
    """补偿（写序 ③ 的逆向，范式 auth_module.remove_review_record/
    restore_review_record:796-826）：同一事务内删除本次新增的 record_tags 与
    record_revisions 行、恢复本次删除的标签行、摘要列回滚到旧值——JSON 写失败时
    表侧回到修改前，杜绝「留档有而内容未改」的半态。"""
    if not receipt:
        return
    tid = str(receipt.get("task_id") or "")
    c = _conn()
    try:
        with c:
            for tag in receipt.get("tags_added") or []:
                c.execute("DELETE FROM record_tags WHERE task_id=? AND tag=?", (tid, tag))
            for tag in receipt.get("tags_removed") or []:
                c.execute(
                    "INSERT OR IGNORE INTO record_tags(task_id, project_id, tag, created_at)"
                    " VALUES(?,?,?,?)",
                    (tid, receipt.get("project_id"), tag,
                     receipt.get("edited_at") or _now_iso()))
            if receipt.get("revision_id"):
                c.execute("DELETE FROM record_revisions WHERE id=?",
                          (int(receipt["revision_id"]),))
            if receipt.get("prev_cols") is not None:
                _write_summary_cols(c, tid, receipt["prev_cols"])
    finally:
        c.close()


# ====== W3：记录筛选与导出（定稿 D16、§四⑧ L168-181；目标澄清§三.7、§六.3、§七.6） ======
# 取数范围写死（目标澄清 L22「判别记录必须挂点位」）：仅 point_id 非空的记录进
# 列表/导出；无点位存量与个人空间记录另出 excluded_no_point 计数供前端提示。
# 读侧全部走 SQLite（project_tasks + project_points + record_tags + users 联查），
# **不扫 17_运行数据/tasks 盘**（决策 #12 硬口径，同 list_project_tasks）。
# /records 与导出**共用同一 WHERE 构造与同一 SELECT**（_records_filters，
# 目标澄清§七.6「导出与当前筛选一致」；禁止两处各写一套 SQL）。
# 摘要列取值口径同 W2（task_summary_cols 已把 effective_record 的 urgency/hazard/
# 四摘要写入 project_tasks）：未填且无真实报告 → 列空 → 导出「—」（禁止猜值）。

_RECORDS_PAGE_DEFAULT = 20
_RECORDS_PAGE_MAX = 200
EXPORT_ROW_LIMIT = 5000     # 单次导出行上限（定稿未定义，工程防护；超限 400，登记）

# 列表/导出共用的取数 SELECT（跨表联查，含四摘要与点位展示字段）
_RECORDS_SELECT = (
    "SELECT t.task_id, t.point_id, t.owner_uid, t.created_at, t.urgency, t.hazard,"
    " t.summary_text, t.desc_digest, t.cause_digest, t.plan_digest, t.cost_digest,"
    " p.code AS point_code, p.note_name AS point_name, p.lat AS lat, p.lng AS lng,"
    " p.status AS point_status,"
    " u.username AS owner_uname, u.display_name AS owner_display, u.real_name AS owner_real"
    " FROM project_tasks t"
    " LEFT JOIN project_points p ON p.id=t.point_id AND p.project_id=t.project_id"
    " LEFT JOIN users u ON u.id=t.owner_uid")


def _parse_date_arg(value: Any, field: str) -> str:
    """日期筛选参数校验（YYYY-MM-DD；空串=不筛）：非法格式 → 400。"""
    s = str(value or "").strip()
    if not s:
        return ""
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{field} must be YYYY-MM-DD")


def _uid_in_project(pid: Any, uid: int) -> bool:
    """uid 是否参与过本项目（任一 project_members 行，含 left/removed；或为
    projects.owner_id 冗余列所指）：供 owner_uid 筛选的 404 判定（防跨项目探测；
    已退出成员的既有记录仍可按其筛选，记录可查不丢信息）。"""
    c = _conn()
    try:
        if c.execute("SELECT 1 FROM project_members WHERE project_id=? AND user_id=?"
                     " LIMIT 1", (int(pid), int(uid))).fetchone():
            return True
        prow = c.execute("SELECT owner_id FROM projects WHERE id=?", (int(pid),)).fetchone()
        return bool(prow) and int(prow[0] or 0) == int(uid)
    finally:
        c.close()


def records_filters(pid: Any, point_id: Any = None, owner_uid: Any = None, tag: Any = None,
                    date_from: Any = "", date_to: Any = "") -> tuple:
    """筛选条件**单一来源**（/records 与导出一致性）：返回 (cond_sql, args)。
    cond_sql 不含取数范围与 project_id 约束（由调用方拼装，点位附件口径见调用处）。
    错误码：point_id/owner_uid 形态非法 → 400；不属于本项目 → 404（防探测）；
    日期非法或 date_from>date_to → 400。
    **tag 语义（W3 评审 #6）**：值列表（重复参数 `?tag=a&tag=b`），每个值按**完整标签
    精确匹配**、命中任一即算（OR）；**不做逗号拆分**——含逗号的标签（如 '危岩,坡脚'）
    因此可被精确筛出；空串/纯空白值忽略（=不筛）。"""
    cond: List[str] = []
    args: List[Any] = []
    if point_id not in (None, ""):
        try:
            pid_point = int(point_id)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid point_id")
        if _point_by_id(pid, pid_point) is None:
            raise HTTPException(status_code=404, detail="point not found")
        cond.append("t.point_id=?")
        args.append(pid_point)
    if owner_uid not in (None, ""):
        try:
            uid = int(owner_uid)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid owner_uid")
        if not _uid_in_project(pid, uid):
            raise HTTPException(status_code=404, detail="user not in project")
        cond.append("t.owner_uid=?")
        args.append(uid)
    if isinstance(tag, (list, tuple)):
        tags = [str(t).strip() for t in tag]
    else:
        tags = [str(tag).strip()] if tag not in (None, "") else []
    tags = [t for t in tags if t]
    if tags:
        cond.append("EXISTS (SELECT 1 FROM record_tags rt WHERE rt.task_id=t.task_id"
                    " AND rt.tag IN (%s))" % ",".join("?" * len(tags)))
        args += tags
    df = _parse_date_arg(date_from, "date_from")
    dt = _parse_date_arg(date_to, "date_to")
    if df and dt and df > dt:
        raise HTTPException(status_code=400, detail="date_from is after date_to")
    if df:
        cond.append("t.created_at>=?")
        args.append(df + "T00:00:00")
    if dt:
        # 当日边界：date_to 含当天整天（< 次日 00:00:00），与 created_at 同格式字典序可比
        nxt = (datetime.strptime(dt, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        cond.append("t.created_at<?")
        args.append(nxt + "T00:00:00")
    return (" AND ".join(cond) if cond else "1=1"), args


def _tags_for_tasks(c: sqlite3.Connection, task_ids: Sequence[str]) -> Dict[str, List[str]]:
    """批量取 record_tags（④/筛选/导出同一标签取数面；按 id 序=表内追加序）。"""
    out: Dict[str, List[str]] = {}
    ids = [t for t in task_ids if t]
    if not ids:
        return out
    rows = c.execute(
        "SELECT task_id, tag FROM record_tags WHERE task_id IN (%s) ORDER BY id"
        % ",".join("?" * len(ids)), ids).fetchall()
    for r in rows:
        out.setdefault(r["task_id"], []).append(r["tag"])
    return out


def _record_out(r: Dict[str, Any], tag_map: Dict[str, List[str]]) -> Dict[str, Any]:
    """记录行出参（定稿 D15/§四⑧）：时间/判别人/等级/灾种/标签 + 点位与摘要字段。
    缺值一律空串（前端/导出显示「—」，禁止猜值）。"""
    u = ({"display_name": r.get("owner_display"), "real_name": r.get("owner_real"),
          "username": r.get("owner_uname")} if r.get("owner_uname") is not None else None)
    return {
        "task_id": r["task_id"], "point_id": r["point_id"],
        "point_code": r.get("point_code") or "", "point_name": r.get("point_name") or "",
        "lat": r.get("lat"), "lng": r.get("lng"),
        "point_status": r.get("point_status") or "",
        "owner_uid": int(r.get("owner_uid") or 0), "owner_name": _member_display(u),
        "created_at": r.get("created_at") or "",
        "tags": tag_map.get(r["task_id"], []),
        "urgency": r.get("urgency") or "", "hazard": r.get("hazard") or "",
        "summary_text": r.get("summary_text") or "",
    }


def _records_page_args(limit: Optional[int], offset: Any) -> tuple:
    """筛选列表分页口径：limit 缺省 _RECORDS_PAGE_DEFAULT、封顶 _RECORDS_PAGE_MAX、
    下限 1；offset 下限 0；**数值越界/非法类型（bool、非正）→ 400**（7.1 参数非法）。
    非整数文本（`?limit=abc`）由 FastAPI query 解析层拦成 **422**，不落本函数
    （与既有 project_routes.list_projects / invite_routes 分页同款口径，W3 评审 #3/#16
    已收口进 docstring 与路由文档，不再两套说法）。"""
    if limit is None:
        limit = _RECORDS_PAGE_DEFAULT
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise HTTPException(status_code=400, detail="invalid limit")
    if offset is None:
        offset = 0
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise HTTPException(status_code=400, detail="invalid offset")
    return min(limit, _RECORDS_PAGE_MAX), offset


def list_records(pid: Any, point_id: Any = None, owner_uid: Any = None, tag: Any = None,
                 date_from: Any = "", date_to: Any = "", limit: Optional[int] = None,
                 offset: Any = 0) -> Dict[str, Any]:
    """GET /projects/{pid}/records（定稿§四⑧ L179 / 目标澄清§七.6）：{total,
    excluded_no_point, server_today, records}；筛选可组合（点位/判别人/标签/时间）；
    **仅列 point_id 非空的记录**（目标澄清 L22）；created_at 倒序；
    分页 limit/offset + total；excluded_no_point=同筛选下被隐藏的无点位记录数。
    server_today=服务端本地日历日：日期筛选语义为「服务端本地日历日」，⑧ 屏
    「今日/本月」预设应以此为准（W3 评审 #23：避免设备端各算一套；部署时区即业务时区）。
    非成员/软删 → 404（路由层 require_project read，权限矩阵 L28）。"""
    limit, offset = _records_page_args(limit, offset)
    cond, args = records_filters(pid, point_id, owner_uid, tag, date_from, date_to)
    c = _conn()
    try:
        total = int(c.execute(
            "SELECT COUNT(*) FROM project_tasks t"
            f" WHERE t.project_id=? AND t.point_id IS NOT NULL AND {cond}",
            [int(pid)] + args).fetchone()[0] or 0)
        excluded = int(c.execute(
            "SELECT COUNT(*) FROM project_tasks t"
            f" WHERE t.project_id=? AND t.point_id IS NULL AND {cond}",
            [int(pid)] + args).fetchone()[0] or 0)
        rows = c.execute(
            _RECORDS_SELECT + f" WHERE t.project_id=? AND t.point_id IS NOT NULL AND {cond}"
            " ORDER BY t.created_at DESC, t.task_id DESC LIMIT ? OFFSET ?",
            [int(pid)] + args + [limit, offset]).fetchall()
        tag_map = _tags_for_tasks(c, [r["task_id"] for r in rows])
    finally:
        c.close()
    return {"total": total, "excluded_no_point": excluded,
            "server_today": time.strftime("%Y-%m-%d"),
            "records": [_record_out(dict(r), tag_map) for r in rows]}


def record_filter_options(pid: Any) -> Dict[str, Any]:
    """⑧ 屏筛选器候选集（W3 评审 #17/#18）：{tags:[...], owners:[{user_id, owner_name}]}。
    **与 /records 同一取数面**（仅项目内 point_id 非空的记录）：
    - tags = 这些记录用过的去重标签（record_tags，按首次出现序）；
    - owners = 这些记录里出现过的判别人（含已退出/被移除成员——列表能显示的人就能筛，
      与 _uid_in_project 的「曾参与本项目」口径一致），带展示名。
    无记录 → 两个空数组；不猜值、不补全成员表（未产出记录的人不进下拉）。"""
    c = _conn()
    try:
        trows = c.execute(
            "SELECT DISTINCT rt.tag FROM record_tags rt"
            " JOIN project_tasks t ON t.task_id=rt.task_id"
            " WHERE t.project_id=? AND t.point_id IS NOT NULL ORDER BY rt.tag",
            (int(pid),)).fetchall()
        orows = c.execute(
            "SELECT t.owner_uid, u.username AS uname, u.display_name AS display,"
            " u.real_name AS real FROM project_tasks t LEFT JOIN users u ON u.id=t.owner_uid"
            " WHERE t.project_id=? AND t.point_id IS NOT NULL GROUP BY t.owner_uid"
            " ORDER BY t.owner_uid", (int(pid),)).fetchall()
    finally:
        c.close()
    owners = []
    for r in orows:
        u = ({"display_name": r["display"], "real_name": r["real"],
              "username": r["uname"]} if r["uname"] is not None else None)
        owners.append({"user_id": int(r["owner_uid"] or 0), "owner_name": _member_display(u)})
    return {"tags": [r["tag"] for r in trows], "owners": owners}


def export_record_rows(pid: Any, point_id: Any = None, owner_uid: Any = None, tag: Any = None,
                       date_from: Any = "", date_to: Any = "") -> List[Dict[str, Any]]:
    """导出取数（与 /records **同一 WHERE、同一 SELECT**，仅不分页/不截页长）：
    返回联查原始行（含四摘要与点位编号/备注名/坐标/状态）供 record_routes 按 13 列
    常量成表；排序同列表（created_at 倒序）。行数上限 EXPORT_ROW_LIMIT → 超限 400
    （工程防护，登记：定稿未定，收窄筛选即可）；**SELECT 侧带 LIMIT 上限+1 硬保护**
    （W3 评审 #7：原「先 COUNT 再无条件 SELECT」存在并发插入窗口，可越过上限吃内存）。"""
    cond, args = records_filters(pid, point_id, owner_uid, tag, date_from, date_to)
    c = _conn()
    try:
        total = int(c.execute(
            "SELECT COUNT(*) FROM project_tasks t"
            f" WHERE t.project_id=? AND t.point_id IS NOT NULL AND {cond}",
            [int(pid)] + args).fetchone()[0] or 0)
        rows = c.execute(
            _RECORDS_SELECT + f" WHERE t.project_id=? AND t.point_id IS NOT NULL AND {cond}"
            " ORDER BY t.created_at DESC, t.task_id DESC LIMIT ?",
            [int(pid)] + args + [EXPORT_ROW_LIMIT + 1]).fetchall()
        if len(rows) > EXPORT_ROW_LIMIT:
            raise HTTPException(
                status_code=400,
                detail=f"too many rows (>{EXPORT_ROW_LIMIT}, counted {total});"
                       f" narrow the filters")
        tag_map = _tags_for_tasks(c, [r["task_id"] for r in rows])
    finally:
        c.close()
    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["tags"] = tag_map.get(d["task_id"], [])
        d["owner_name"] = _member_display(
            ({"display_name": d.get("owner_display"), "real_name": d.get("owner_real"),
              "username": d.get("owner_uname")} if d.get("owner_uname") is not None else None))
        out.append(d)
    return out


# ====== G2：记录批量删除（硬删）的取数与事务删除 ======
# 语义（20_docs/小程序项目协作优化方案.md:510/:979/:1264/:1343）：记录删除=**硬删**
# （task JSON + project_tasks 行 + record_tags/record_revisions 同步清 + image_refs
# 引用释放）。本段只做 **users.db 侧** 的取数、权限判据与单事务删除；任务 JSON 的
# 物理删除与图片引用/物理文件释放一律委托 app_v2（决策 #12：project_auth 不扫任务盘，
# record_routes 亦被静态门禁禁止触碰任务盘——12_tests/e2e/test_records_filter_export.py:509-521）。
#
# 权限口径（20_docs/…:409-412，与 remove_member/delete_point 的「他人 403、非成员/
# 跨项目 404」一致）：
#   - 未定稿记录：创建者本人（owner_uid==uid）可删；项目 owner/全局 admin 亦可删他人
#     （= task_write_ok 的语义，project_auth.py:1172-1179）；项目 member 删他人 → 403。
#   - 已复核定稿（review_records 存在 verdict='pass' 轮）：**任何角色都不可删**（409）——
#     本票业务红线「定稿记录禁止删除」，比方案 4.3/7.2 的「定稿仅 manage 可删」更严；
#     判据见 finalized_task_ids（任一轮 pass 即命中），**不得**用 status='COMPLETED'
#     或「verdict 非空」代指（20_docs/…:425）。
#   - 非成员/跨项目/已软删/记录不存在 → 404（不可见即不存在，决策 #16）。

# 定稿记录不可删的中文原因（契约②：409 且 detail 列出不可删的 task_id）
_FINALIZED_DETAIL = "记录已复核定稿，不可删除"

def finalized_task_ids(task_ids: Sequence[str]) -> List[str]:
    """批量「已复核定稿」判定：**任一轮 review_records.verdict='pass'** 即命中。

    判据沿用 `auth_module.has_pass_review` 的语义来源（review_records.verdict），
    但删除闸门取**更严**的一侧：只要历史上有过 pass 轮即视为定稿，绝不销毁定稿
    记录的复核留痕。取严的依据与边界（盘点 gap #2）：正常 API 链路下 pass 后不可能
    再产生新一轮未决（submit 在 app_v2.py:1149-1150 以 409 拦截），故「最新一轮
    pass」与「任一轮 pass」在本系统可产生的数据上等价；但直插库/未来解冻重提会让
    「最新一轮」变回 NULL 而 `has_pass_review` 返回 False（auth_module.py:867-874），
    删除闸门若照抄该函数就会把已定稿记录放行——这里显式堵住该边界。
    **禁止**用 status='COMPLETED' 或「verdict 非空」代指（20_docs/…:425）。

    返回保序的「不可删」task_id 列表（顺序同传入，便于 409 detail 可读）。"""
    ids = [t for t in task_ids if t]
    if not ids:
        return []
    c = _conn()
    try:
        _auth_module()._ensure_review_records(c)
        rows = c.execute(
            "SELECT task_id, verdict FROM review_records"
            " WHERE task_id IN (%s) AND verdict='pass'" % ",".join("?" * len(ids)),
            list(ids)).fetchall()
    finally:
        c.close()
    hit = {r["task_id"] for r in rows}
    return [t for t in ids if t in hit]


def delete_records_snapshot(pid: Any, task_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """删除前快照（审计 payload 用；**不做任何写操作**）：按 task_id 返回
    {task_id: {row, tags, revisions}}。

    - row：project_tasks 行（含 13 列导出所需的摘要列），供硬删后仍可复原「删了什么」；
    - tags：record_tags 行（record_tags 无外键、无级联；三处读面全以 task_id 回联，
      见 project_auth.py:2463-2471 / 2487-2498 / 2579-2583——不删会留永久孤儿行）；
    - revisions：record_revisions 行（**全仓无任何 SELECT 的只写表**，唯一非 INSERT
      语句是 project_auth.py:2374 的补偿 DELETE；删除即彻底失去 D2/D13 唯一留档，
      故必须先把 changes_json 快照进审计）。
    project_id 约束在 SQL 内做（跨项目 id 不会被取到，与 404 语义一致）。"""
    ids = [t for t in task_ids if t]
    out: Dict[str, Dict[str, Any]] = {t: {"row": None, "tags": [], "revisions": []} for t in ids}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    c = _conn()
    try:
        for r in c.execute(
                "SELECT * FROM project_tasks WHERE project_id=? AND task_id IN (%s)" % marks,
                [int(pid)] + ids).fetchall():
            out[r["task_id"]]["row"] = dict(r)
        for r in c.execute(
                "SELECT task_id, tag, created_at FROM record_tags"
                " WHERE task_id IN (%s) ORDER BY id" % marks, ids).fetchall():
            out[r["task_id"]]["tags"].append({"tag": r["tag"], "created_at": r["created_at"]})
        for r in c.execute(
                "SELECT id, task_id, editor_uid, edited_at, changes_json FROM record_revisions"
                " WHERE task_id IN (%s) ORDER BY id" % marks, ids).fetchall():
            out[r["task_id"]]["revisions"].append({
                "id": r["id"], "editor_uid": r["editor_uid"],
                "edited_at": r["edited_at"], "changes_json": r["changes_json"]})
    finally:
        c.close()
    return out


def delete_record_rows(c: sqlite3.Connection, task_id: str) -> int:
    """在**调用方事务内**删除该任务的全部关联行并返回 project_tasks 命中行数
    （0 = 该行已被并发删除）。

    顺序与范围（**不按 project_id 删**——它只是冗余列）：record_tags →
    record_revisions → review_records → project_tasks。三张关联表均无外键/级联
    （全仓 grep `foreign_keys`/`TRIGGER`/`CASCADE` 为空），必须手动清：
    - record_tags：W3 筛选取数面（project_auth.py:2469-2471 / 2487-2498 / 2579-2583），
      孤儿行虽不可见但会让 idx_record_tags_project 语义失真；
    - record_revisions：D2/D13 唯一留档，删除前必须已由 delete_records_snapshot
      快照进审计；
    - review_records：方案的「删除前把复核结论快照进审计 payload，随后行随删——
      留痕不随任务销毁」（20_docs/…:510/4.6），同样先由端点快照（见
      record_routes._record_delete_audit_payload 的 review_records 字段）。
    调用方负责在同一 `with c:` 事务里提交；此函数不自开连接，亦不触碰 task JSON /
    image_refs（`_unlink_task_json` 在事务前、app_v2.release_task_image_refs 在
    事务提交后由上层执行）。
    **红线**：必须先删 task JSON 再删本表行——`task_identity` 在 project_tasks
    无行时会回读 JSON 并 INSERT OR IGNORE 补行（project_auth.py:1108-1129），
    反过来会「删了又复活」；顺序由 record_routes 的端点保证并在其 docstring 登记。"""
    c.execute("DELETE FROM record_tags WHERE task_id=?", (task_id,))
    c.execute("DELETE FROM record_revisions WHERE task_id=?", (task_id,))
    c.execute("DELETE FROM review_records WHERE task_id=?", (task_id,))
    cur = c.execute("DELETE FROM project_tasks WHERE task_id=?", (task_id,))
    return int(cur.rowcount or 0)
