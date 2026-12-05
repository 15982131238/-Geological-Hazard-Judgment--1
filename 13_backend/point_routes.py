"""
13_backend/point_routes.py - 点位接口（W1/定稿§三②③④、§四②③④、§二权限矩阵）

路由（全部前缀 /api/v2，经 _auth_v2+_require_task_access 两条契约 guard）：
- POST   /projects/{pid}/points                     选点建点（自动编号，D5）
- GET    /projects/{pid}/points                     点位列表（含最近等级/记录数）
- GET    /projects/{pid}/points/{point_id}          点位详情 + 该点位记录（倒序）
- PATCH  /projects/{pid}/points/{point_id}          改备注名（仅建点人）
- DELETE /projects/{pid}/points/{point_id}          删除点位（仅建点人，无记录可硬删）
- POST   /projects/{pid}/points/{point_id}/abandon  废弃（仅建点人，不删记录）

业务与权限判定全部经 project_auth（唯一入口：require_project 定 read/write）；
错误码按方案 7.1【评审修订 #5】：不可见 → 404、可见不允许 → 403、
状态冲突 → 409、参数非法 → 400。**错误序（W1 评审 #3/#11）**：身份判定一律
先于 payload 形状（未知字段）与值（坐标/备注名）校验——非成员/软删项目恒 404、
archived 恒 403，400 只在身份已放行后出现（不泄漏项目存在性，也不暴露 payload
校验行为）。

权限口径（定稿§二 L27 + §四④ L110）：建点 = 项目成员（各建自己的点）；
重命名/废弃 = **仅建点人本人**——他人 403，全局 admin **同样 403**。此口径与
W4 成员/邀请域（决策 #50 admin 超集）**故意不同**：成员/邀请域 admin 可代管，
点位域不可，两域口径在各自模块头与测试注释写明。

坐标口径（定稿未定义，本工单取舍登记）：小程序 wx.getLocation({type:'gcj02'})
原值入库、保留 6 位小数，不做坐标系转换；日后若需 WGS84 转换另立后续票。
废弃恢复（定稿 D11 只定义「废弃」）本期不做，同样登记后续票。

所有 /api/v2 请求携带 Authorization: Bearer 头。
"""
from __future__ import annotations

import sys as _sys
from importlib import util as _u
from pathlib import Path
from typing import Any, Dict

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
    prefix="/api/v2", tags=["v2-points"],
    dependencies=[Depends(_pa._auth_v2), Depends(_pa._require_task_access)])

_LAT_MIN, _LAT_MAX = -90.0, 90.0
_LNG_MIN, _LNG_MAX = -180.0, 180.0
_COORD_DECIMALS = 6   # 坐标入库小数位（gcj02 原值，不做坐标系转换）


def _payload_obj(payload: Any, allowed: set) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown fields: {sorted(unknown)}")
    return payload


def _coord(payload: Dict[str, Any], key: str, lo: float, hi: float) -> float:
    """坐标字段校验（定稿§三③ L98「坐标缺失不可确认」）：缺失/非数值（字符串、
    bool、null）→ 400；越界（含 NaN/±Inf）→ 400；合法值 round 6 位入库。"""
    v = payload.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise HTTPException(status_code=400, detail=f"{key} must be a number")
    v = float(v)
    if not (lo <= v <= hi):
        raise HTTPException(status_code=400,
                            detail=f"{key} out of range [{lo:g}, {hi:g}]")
    return round(v, _COORD_DECIMALS)


def _note_name(value: Any) -> str:
    """备注名（定稿§三③ L98）：选填、≤50 字；非字符串或超长 → 400。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail="note_name must be a string")
    v = value.strip()
    if len(v) > _pa._POINT_NOTE_MAX:
        raise HTTPException(status_code=400,
                            detail=f"note_name must be <= {_pa._POINT_NOTE_MAX} chars")
    return v


# ====== 点位 ======

@router.post("/projects/{pid}/points")
async def create_point(request: Request, pid: int,
                       payload: Dict[str, Any]) -> Dict[str, Any]:
    """选点建点（定稿§三③/D5）：{lat, lng, note_name?} → {point}；
    编号自动生成（项目简称-序号，如 马边-01），备注名选填 ≤50 字。
    错误序：身份 404/403 → 未知字段 400 → 坐标/备注名 400。
    出参含 last_urgency:''/task_count:0/can_manage:true（新点建点人恒为自己，
    定稿§四② 着色取数面）；③屏编号预览可读 GET /projects/{pid} 的 project.
    short_name（同一处规则，前端不得自行推导简称）。"""
    caller = _pa.current_user(request)
    # 身份先于一切值/形状校验（错误序契约，W1 评审 #3/#11）：不可见 404 / archived
    # 403 先判，未知字段与坐标/备注名的 400 都排在其后（非成员恒 404，不泄漏项目
    # 存在性，也不暴露 payload 校验行为）
    _pa.require_project(caller["uid"], pid, "write")
    _payload_obj(payload, {"lat", "lng", "note_name"})
    lat = _coord(payload, "lat", _LAT_MIN, _LAT_MAX)
    lng = _coord(payload, "lng", _LNG_MIN, _LNG_MAX)
    note = _note_name(payload.get("note_name"))   # 缺省 ''（建点备注名选填，定稿 L98）
    return {"point": _pa.create_point(pid, caller["uid"], lat, lng, note)}


@router.get("/projects/{pid}/points")
async def list_points(request: Request, pid: int, status: str = "") -> Dict[str, Any]:
    """点位列表（定稿§四② L82/D18）：{total, points}；?status= 逗号多值
    （active/abandoned），缺省全量；编号升序；每点 last_urgency=该点最近一次
    **出了等级**的判别（urgency 非空的最新一行；全在途/未判别为 ''，读
    project_tasks 索引，禁止猜值）、task_count=记录数、can_manage=建点人本人
    （admin 亦 false）；status=='abandoned' 的点前端按灰上色优先于 last_urgency
    （定稿 L114 优于 L257）。非成员/软删 → 404。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    return _pa.list_points(pid, caller["uid"], status)


@router.get("/projects/{pid}/points/{point_id}")
async def get_point(request: Request, pid: int, point_id: int) -> Dict[str, Any]:
    """点位详情（定稿§四④ L100-117）：{point, total, records}；记录条目字段恰为
    {task_id, created_at, owner_name, urgency, hazard, tags, status}（D15，无修改
    次数/修改历史），created_at 倒序；跨项目/不存在 → 404。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "read")
    return _pa.point_detail(pid, point_id, caller["uid"])


@router.patch("/projects/{pid}/points/{point_id}")
async def patch_point(request: Request, pid: int, point_id: int,
                      payload: Dict[str, Any]) -> Dict[str, Any]:
    """改备注名（定稿§四④ L110 ✎/§二 L27）：{note_name} → {point}；未知字段 400；
    仅**建点人本人**（他人 403，全局 admin 亦 403）；跨项目/不存在 → 404；
    archived → 403（require_project('write')）。payload **必须含 note_name**：
    缺失/空体 {} → 400（W1 评审 #2：PATCH 缺字段不得被当 None 静默清空备注名；
    显式传 note_name='' 才是清空，建点路径缺省仍为 ''）。错误序：身份 404/403 先于
    未知字段与备注名校验的 400（评审 #3/#11）。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "write")
    _payload_obj(payload, {"note_name"})
    if "note_name" not in payload:
        raise HTTPException(status_code=400, detail="note_name required")
    note = _note_name(payload.get("note_name"))
    return {"point": _pa.rename_point(pid, point_id, caller["uid"], note)}


@router.delete("/projects/{pid}/points/{point_id}")
async def delete_point(request: Request, pid: int, point_id: int) -> Dict[str, Any]:
    """删除点位（云端实测反馈②）：{ok:true, deleted:1}；仅**建点人本人**（他人
    403，全局 admin 亦 403，同 rename/abandon 口径）；仅当该点位**无判别记录**
    （task_count==0）时可硬删除；有记录 → 409（detail=『该点位已有判别记录，
    请使用废弃功能』+ code='point_has_records'，前端提示走废弃）；跨项目/
    不存在 → 404；软删项目 404 / archived 403（require_project('write') 口径，
    同废弃）。删除仅移除 project_points 行，判别记录不动（审计保留）。
    前端文案契约（交前端票）：仅 409（code='point_has_records'）透传 detail
    中文文案直达用户；403/404 按 status 映射中文提示（如「仅点位创建者可删除」
    「项目不存在或已删除」）——后端既有英文 detail 口径不变（app.js:70 约定
    按 err.status 分支、勿解析错误文案）。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "write")
    return _pa.delete_point(pid, point_id, caller["uid"])


@router.post("/projects/{pid}/points/{point_id}/abandon")
async def abandon_point(request: Request, pid: int, point_id: int) -> Dict[str, Any]:
    """废弃点位（定稿 D11/L114）：status→'abandoned' 并落 abandoned_at/by，
    **不删任何判别记录**（记录保留可查，②中标记变灰、不可再判别）；
    仅**建点人本人**（他人 403，全局 admin 亦 403）；重复废弃 → 409；
    跨项目/不存在 → 404；archived → 403。恢复废弃本期不做（后续票）。"""
    caller = _pa.current_user(request)
    _pa.require_project(caller["uid"], pid, "write")
    return {"point": _pa.abandon_point(pid, point_id, caller["uid"])}


def mount_point_routes(app) -> None:
    app.include_router(router)
