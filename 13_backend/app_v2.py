"""
13_backend/app_v2.py - V2 API 路由（任务书第十节）

路由（全部前缀 /api/v2）：
- POST /uploads                          多图 multipart 上传，落地到 17_运行数据/uploads/
- POST /analysis-tasks                   创建任务（含图片引用与元数据；W2①：项目内必挂点位）
- GET  /analysis-tasks/{task_id}         任务状态
- PATCH /analysis-tasks/{task_id}/record 记录内容修改（W2③：仅判别人本人，静默留档）
- GET  /analysis-tasks/{task_id}/summary         小程序摘要
- GET  /analysis-tasks/{task_id}/professional-report  专业报告
- GET  /analysis-tasks/{task_id}/annotations       图上标注
- POST /analysis-tasks/{task_id}/additional-data   补资料
- POST /analysis-tasks/{task_id}/submit            提交复核（write）
- POST /analysis-tasks/{task_id}/review            出具 verdict（manage）
- POST /analysis-tasks/{task_id}/feedback         反馈

W2 记录层口径（定稿 D1/D2/D4/D12/D13/D14/D15/D18、§一.5/§一.6、§四⑤⑥⑦；
目标澄清§三.5/8、L22、§七.3/4）：
- 建单（project_id 非空）必须挂点位 point_id（目标澄清 L22「判别记录必须挂点位」；
  缺 → 400、不存在/跨项目 → 404、已废弃 → 409）；个人空间（project_id IS NULL）
  允许缺省（兼容口径，登记）；标签走 record.tags（事实）+ record_tags（筛选索引）。
- 记录内容修改仅**判别人本人**（owner_uid == caller.uid）：其他成员、项目 owner、
  全局 admin 一律 403（不复用 task_write_ok——它对 owner/admin 放行）；表先写
  （record_tags/record_revisions/摘要列，单事务）→ task JSON 后写，JSON 失败补偿
  回滚并 5xx。界面上不显示任何修改痕迹（D13），留档只进 record_revisions。
- 展示/导出统一经 project_auth.effective_record（record 覆盖层优先、否则报告派生、
  两都无 → ''）：⑥/④/⑧ 三个取数面同源；报告侧派生值沿用迁移口径，旧 schema
  （占位骨架）一律不派生（禁止拿占位 E1 当真实等级）。

要求：
- 所有存储路径相对项目根
- 上传校验：扩展名 (.jpg/.jpeg/.png) + 大小（默认 ≤ 20 MB/张）
- 哈希去重
- 任何写文件操作均做路径安全检查
"""

from __future__ import annotations
import os
import io
import json
import re
import time
import uuid
import shutil
import hashlib
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Path as PathParam, Query, Request, UploadFile
from fastapi.responses import FileResponse

# 简化本地路径导入（独立模块可被加入 sys.path）
import sys as _sys
_ROOT = Path(__file__).resolve().parent.parent
_sys.path.insert(0, str(_ROOT))
from importlib import util as _u
_pm = _u.spec_from_file_location("project_root", str(_ROOT / "03_core" / "path_safety.py"))
_ps = _u.module_from_spec(_pm); _sys.modules["project_root"] = _ps; _pm.loader.exec_module(_ps)

_intake_spec = _u.spec_from_file_location(
    "intake_split_inline", str(_ROOT / "03_core" / "intake_split.py")
)
_intake_mod = _u.module_from_spec(_intake_spec); sys_modules_add = _intake_spec.loader.exec_module(_intake_mod)
_sys.modules["intake_split_inline"] = _intake_mod

_ce_spec = _u.spec_from_file_location(
    "ce_v21", str(_ROOT / "03_core" / "cost_engine.py")
)
_ce = _u.module_from_spec(_ce_spec); _sys.modules["ce_v21"] = _ce; _ce_spec.loader.exec_module(_ce)

# G1 数据层加固：审计库连接初始化统一走 03_core/audit.connect_wal
# （timeout=30.0 + busy_timeout=30000 + journal_mode=WAL + synchronous=NORMAL，
# 失败 stderr 告警不静默），与 auth_module._conn / app._open_db 同口径。
_audit_core_spec = _u.spec_from_file_location(
    "audit_core", str(_ROOT / "03_core" / "audit.py")
)
_audit_core = _u.module_from_spec(_audit_core_spec); _sys.modules["audit_core"] = _audit_core; _audit_core_spec.loader.exec_module(_audit_core)


def _project_auth():
    """取 project_auth 实例（W3①：sys.modules 共用单例优先，否则独立装载）——
    项目权限唯一判定入口与两条契约 guard 均出自该模块。"""
    mod = _sys.modules.get("project_auth")
    if mod is not None:
        return mod
    spec = _u.spec_from_file_location("project_auth", str(_ROOT / "13_backend" / "project_auth.py"))
    mod = _u.module_from_spec(spec)
    _sys.modules["project_auth"] = mod
    spec.loader.exec_module(mod)
    return mod


_pa = _project_auth()

# W3②：全部 /api/v2 路由挂 _auth_v2 + _require_task_access（方案 7.3 契约 guard 对，
# test_auth_coverage.py 按这两个名字识别装配点级挂载）
router = APIRouter(prefix="/api/v2", tags=["v2"],
                   dependencies=[Depends(_pa._auth_v2), Depends(_pa._require_task_access)])


@router.get("/config/map")
async def get_map_config() -> Dict[str, Any]:
    """地图增强定位配置下发（定位修复走查 2026-10：高德网络定位接入）。

    高德 Web 端 Key 属前端公开凭据（安全靠域名白名单），但读取仍要求登录
    （挂 router 级鉴权），避免匿名探测配置面。来源：环境变量
    AMAP_JS_KEY / AMAP_SECURITY_CODE（加载链同 .env：env > ~/.geohazard_env >
    17_config/.env），未配置时 enabled=false——前端据此隐藏高德回退，行为与
    旧版完全一致（零回归面）。
    """
    key = (os.environ.get("AMAP_JS_KEY") or "").strip()
    code = (os.environ.get("AMAP_SECURITY_CODE") or "").strip()
    return {"ok": True, "provider": "amap", "enabled": bool(key),
            "key": key, "security_code": code}

# ====== 路径与配置 ======

UPLOAD_DIR_REL = Path("17_运行数据") / "uploads"  # 见 V2 项目结构约定
TASK_DIR_REL = Path("17_运行数据") / "tasks"
REVIEW_DIR_REL = Path("17_运行数据") / "review"
AUDIT_DB_REL = Path("10_audit") / "audit.sqlite"

ALLOWED_EXTS = {".jpg", ".jpeg", ".png"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024  # 20 MB

# 图片引用参数形态（方案 5.1【补缺 #R6】：upload_id=up_+uuid5 目录名、
# stored_as={hash16}{ext}；严格白名单同时封死路径穿越，工单 W5①）
_UPLOAD_ID_RE = re.compile(r"^up_[0-9a-f]{12}$")
_STORED_AS_RE = re.compile(r"^[0-9a-f]{16}\.(jpg|jpeg|png)$")


def _abs(rel: str) -> Path:
    return _ps.resolve_relative(rel)


def _ensure_dirs() -> None:
    for d in (UPLOAD_DIR_REL, TASK_DIR_REL, REVIEW_DIR_REL):
        _ps.ensure_dir(str(d))


def _audit_db() -> Path:
    """审计库落点：GEA_AUDIT_DB 可覆盖（评审 #9——测试经 conftest 指向隔离库，
    零写现网 10_audit/audit.sqlite；未设置时落现网库）。"""
    env = (os.environ.get("GEA_AUDIT_DB") or "").strip()
    return Path(env) if env else _abs(str(AUDIT_DB_REL))


def _audit(action: str, target: str, payload: Optional[Dict[str, Any]] = None,
          actor: Optional[str] = None) -> None:
    """审计（评审 #15：actor 默认保留旧 "v2_api" 向后兼容；可显式传 actor=
    "uid:{uid}" 与方案 7.3 第 5 条口径对齐）。

    G1 数据层加固：连接初始化统一经 03_core/audit.connect_wal（timeout=30.0 +
    busy_timeout=30000 + journal_mode=WAL + synchronous=NORMAL，失败 stderr 告警
    不静默）；连接 finally 显式关闭（sqlite3 的 with 只提交事务不关连接）。
    建表语句 / INSERT / 时间戳与 actor 口径不变。"""
    db = _audit_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = _audit_core.connect_wal(db)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS audit_event(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT, action TEXT NOT NULL, target TEXT, payload TEXT, trace_file TEXT)"
        )
        actor_val = actor or "v2_api"
        conn.execute(
            "INSERT INTO audit_event(ts, actor, action, target, payload) VALUES(?,?,?,?,?)",
            (time.strftime("%Y-%m-%dT%H:%M:%S%z"), actor_val, action, target,
             json.dumps(payload or {}, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()


def _hash_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ====== 上传派生规则（方案 5.1【补缺 #R6】：upload_dir/stored_as 唯一派生口径） ======

def _upload_dir_name(image_hash: str) -> str:
    """共享目录名 = 'up_' + uuid5(内容哈希)[:12]（与 POST /uploads 落盘同源）。"""
    return "up_" + uuid.uuid5(uuid.NAMESPACE_DNS, image_hash).hex[:12]


def _stored_as_for(image_hash: str, ext: str) -> str:
    return f"{image_hash[:16]}{ext}"


def _find_stored_as(upload_dir: str, image_hash: str) -> Optional[str]:
    """按 {hash16}.* 反查已落盘文件名——ext 无法从哈希推得（「从 hash 直接拼
    文件名不可行」），唯一命中才返回；缺失/多命中 → None（不猜文件名）。"""
    d = _abs(str(UPLOAD_DIR_REL / upload_dir))
    if not d.is_dir():
        return None
    hits = sorted(p.name for p in d.glob(f"{image_hash[:16]}.*")
                  if p.suffix.lower() in ALLOWED_EXTS and p.is_file())
    return hits[0] if len(hits) == 1 else None


# ====== 身份与权限（W2④，方案 7.2/矩阵 4.3） ======

def _auth_module():
    """取 auth_module 实例：app.py 已装载（sys.modules 注册）则共用同一实例，
    否则独立装载。users 库落点由 auth_module.USERS_DB（GEA_USERS_DB）决定。"""
    mod = _sys.modules.get("auth_module")
    if mod is not None:
        return mod
    spec = _u.spec_from_file_location("auth_module", str(_ROOT / "13_backend" / "auth_module.py"))
    mod = _u.module_from_spec(spec)
    _sys.modules["auth_module"] = mod
    spec.loader.exec_module(mod)
    return mod


def _requester(request: Request) -> Dict[str, Any]:
    """Bearer 身份解析（W3②：委托 project_auth.current_user 唯一入口，方案 7.3）。

    缺失/无效令牌、用户不存在或未审批 → 401；全局角色取 get_user 回库实时值。
    """
    return _pa.current_user(request)


def _write_ok(task: Dict[str, Any], caller: Dict[str, Any]) -> bool:
    """submit=write/内容写/cancel（矩阵 4.3，W3② 三元判定）：委托
    project_auth.task_write_ok——创建者可写自己创建的记录，项目任务的项目
    owner/全局 admin 可写任意记录；个人任务仅创建者。"""
    return _pa.task_write_ok(task, caller)


def _manage_ok(task: Dict[str, Any], caller: Dict[str, Any]) -> bool:
    """review=manage（矩阵 4.3/决策 #26，W3② 三元判定）：委托
    project_auth.task_manage_ok——项目任务仅项目 owner/全局 admin（member 含
    自己创建的记录 → 403）；个人任务=创建者（保留 W2 自审自批口径，五步单账号
    可复现）；未归属恒 False（admin 只读）。个人任务自审自批残余风险登记见
    project_auth.task_manage_ok 文档。
    """
    return _pa.task_manage_ok(task, caller)


# ====== 上传 ======

@router.post("/uploads")
async def uploads(request: Request,
                  files: List[UploadFile] = File(...),
                  submitter_id: str = Form("anonymous")) -> Dict[str, Any]:
    """多图上传。W3③/决策 #13：审计 actor 一律取令牌派生的用户名；客户端
    submitter_id 参数保留兼容旧调用方但不再采信。"""
    caller = _requester(request)
    _ensure_dirs()
    out: Dict[str, Any] = {"saved": [], "rejected": [], "deduped": []}
    seen_hashes: Dict[str, str] = {}
    for f in files:
        name = f.filename or "image"
        ext = Path(name).suffix.lower()
        if ext not in ALLOWED_EXTS:
            out["rejected"].append({"name": name, "reason": f"unsupported extension {ext!r}"})
            continue
        data = f.file.read()
        if len(data) > MAX_IMAGE_BYTES:
            out["rejected"].append({"name": name, "reason": f"too large {len(data)} > {MAX_IMAGE_BYTES}"})
            continue
        if not data:
            out["rejected"].append({"name": name, "reason": "empty file"})
            continue
        h = _hash_bytes(data)
        if h in seen_hashes:
            out["deduped"].append({"name": name, "image_hash": h[:16], "duplicate_of": seen_hashes[h]})
            continue
        seen_hashes[h] = name
        task_id = _upload_dir_name(h)   # 派生规则收口（方案 5.1【补缺 #R6】）
        sub = _abs(str(UPLOAD_DIR_REL / task_id))
        sub.mkdir(parents=True, exist_ok=True)
        target = sub / _stored_as_for(h, ext)
        target.write_bytes(data)
        out["saved"].append({
            "task_id": task_id,
            "name": name,
            "stored_as": target.name,
            "image_hash": h,
            "bytes": len(data),
        })
    _audit("uploads", caller["name"], out, actor=f"uid:{caller['uid']}")
    return out


def _register_task_image_refs(task: Dict[str, Any]) -> int:
    """上传即登记引用（工单 W5①/方案 4.2【补缺 #R6】）：创建/补图任务时逐图
    INSERT image_refs。POST /uploads 时无 task_id（image_refs.task_id NOT NULL，
    方案 4.2 同文「创建/补图任务时逐图 INSERT 一行」），故登记点=任务创建——
    上传与建任务同链路、登记即时发生，不做懒登记。upload_dir/stored_as 与
    POST /uploads 同一派生规则；物理文件缺失的哈希不登记（ext 不可从哈希推得，
    禁止猜文件名）。返回登记行数。"""
    am = _auth_module()
    n = 0
    seen = set()
    for h in task.get("image_hashes") or []:
        if not isinstance(h, str) or not h or h in seen:
            continue
        seen.add(h)
        up = _upload_dir_name(h)
        stored = _find_stored_as(up, h)
        if not stored:
            continue
        am.add_image_ref(image_hash=h, upload_dir=up, stored_as=stored,
                         task_id=task.get("task_id"),
                         project_id=task.get("project_id"),
                         owner_uid=int(task.get("owner_uid") or 0))
        n += 1
    return n


def _image_readable(upload_dir: str, stored_as: str, caller: Dict[str, Any]) -> bool:
    """取数归属校验（工单 W5①，决策 #19/#55 + 评审 #7）：调用者可 read **任一引用
    该图的任务**即放行；无引用文件仅全局 admin 可读。

    评审 #7：同一文件被 N 任务共享时，改为**批量**一次 SELECT project_id/owner_uid/
    status FROM project_tasks WHERE task_id IN (...) + 本地三元判定，避免 N+1 次
    task_identity 单点往返；project_auth 的 JSON 兜底分支（project_tasks 无行时回
    读 JSON 并补行）走单点懒语义，不在本批量路径内出现。"""
    rows = _auth_module().image_refs_for_file(upload_dir, stored_as)
    if not rows:
        return _pa.is_admin(caller.get("role"))
    pa = _pa
    is_admin = pa.is_admin(caller.get("role"))
    task_ids = sorted({r["task_id"] for r in rows})
    placeholders = ",".join("?" for _ in task_ids)
    # 直连 _auth_module 的库（与运行期同一连接口径，避免跨实例不一致）
    am = _auth_module()
    c = am._conn()
    try:
        c.row_factory = sqlite3.Row
        proj_rows = c.execute(
            f"SELECT task_id, project_id, owner_uid FROM project_tasks"
            f" WHERE task_id IN ({placeholders})", task_ids).fetchall()
    finally:
        c.close()
    idents = {r["task_id"]: dict(r) for r in proj_rows}
    for tid in task_ids:
        ident = idents.get(tid)
        # project_tasks 无行 → 走 project_auth 兜底（task_identity 内部回读 JSON）
        if ident is None:
            try:
                pa.require_task_access(tid, caller, "read")
                return True
            except HTTPException:
                continue
        # 本地三元判定（与 require_task_access 一致语义）
        pid, owner = ident["project_id"], int(ident["owner_uid"] or 0)
        if pid is not None:
            row = pa.get_project(pid)
            if row is None or row["status"] == "deleted":
                continue
            if pa.get_project_role(caller["uid"], pid) is None:
                continue
            return True
        if owner > 0:
            if owner != int(caller.get("uid") or 0):
                continue
            return True
        # 未归属（owner_uid==0）：仅 admin 可读
        if is_admin:
            return True
    return False


@router.get("/uploads/{upload_id}/{file}")
async def get_upload_file(upload_id: str, file: str, request: Request) -> FileResponse:
    """图片读取（方案 7.2【评审修订 #8】，工单 W5① + 评审 #8）：按 project_tasks
    归属校验后放行（_image_readable）；不可见一律 404（防拿 hash 跨项目看图，
    决策 #16「不可见→404」）。upload_id/stored_as 形态白名单（非法 → 400）。
    评审 #8：resolve_relative 后须在 PROJECT_ROOT 内，防 up_<valid>/<valid>.jpg
    被替换为指向外部的符号链接（.resolve 跟随 symlink）。"""
    if not _UPLOAD_ID_RE.match(upload_id) or not _STORED_AS_RE.match(file):
        raise HTTPException(status_code=400, detail="invalid upload reference")
    caller = _requester(request)
    if not _image_readable(upload_id, file, caller):
        raise HTTPException(status_code=404, detail="upload not found")
    p = _abs(str(UPLOAD_DIR_REL / upload_id / file))
    if not _ps.within_root(p):    # 评审 #8：symlink 指向 ROOT 外 → 404
        raise HTTPException(status_code=404, detail="upload not found")
    if not p.is_file():
        raise HTTPException(status_code=404, detail="upload not found")
    media = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(str(p), media_type=media)


@router.get("/analysis-tasks/{task_id}/image-refs")
async def list_task_image_refs(task_id: str, request: Request) -> Dict[str, Any]:
    """工单 W6④ 图号引用：返回该任务的 image_refs 列表供前端渲染缩略图；
    复用 require_task_access read 可见性规则。"""
    caller = _requester(request)
    _pa.require_task_access(task_id, caller, "read")
    rows = _auth_module().image_refs_for_task(task_id)
    return {"task_id": task_id, "refs": [
        {"upload_dir": r["upload_dir"], "stored_as": r["stored_as"],
         "image_hash": r["image_hash"]}
        for r in rows
    ]}


def release_task_image_refs(task_id: str) -> Dict[str, Any]:
    """引用计数清理（工单 W5① + 评审 #1/#11/#18）：
    1) 抓取本任务引用行 → 去重后按 (upload_dir, stored_as) 统计 own_count（本任务
       持有的引用行数）。own_count≥1 的键进入决策；其余视为零行不做 unlink。
    2) 删引用行（单 conn 事务）。
    3) 对每个受影响键按 (upload_dir, stored_as) 持 per-key 进程内 RLock：
       - 在锁内 recheck image_ref_count（TOTAL）== 0（评审 #11：跨任务竞态防
         双删 + 仍被其他任务引用时不能 unlink；锁内 recheck 收口决定-执行窗口）；
       - 仍被引用（count > 0）→ kept_files；
       - count == 0 且 p.is_file()（评审 #18：仅 unlink 真实发生才入 deleted_files）
         → unlink + 回收空目录 + 入 deleted_files。
    4) 跨进程终极一致需迁移到硬删事务级锁（W5 范围外的任务硬删接口落地时联动）。

    接入点登记（工单 W5①）：任务硬删接口（「记录删除」票，决策 #18 本期无载体）
    落地时于硬删事务后调用本函数做引用/物理文件收尾；项目软删保留文件（9.7），
    用户删除→个人任务硬删时同走本函数。"""
    am = _auth_module()
    # 1) 本任务引用行 + 按键聚合 own_count
    rows = am.image_refs_for_task(task_id)
    own_count: Dict[Tuple[str, str], int] = {}
    seen: set = set()
    for r in rows:
        key = (r["upload_dir"], r["stored_as"])
        if key in seen:
            continue
        seen.add(key)
        own_count[key] = own_count.get(key, 0) + 1
    # 2) 删引用行（单 conn 事务）
    am.delete_image_refs_for_task(task_id)
    # 3) per-key 锁内决策 + unlink
    deleted: List[str] = []
    kept: List[str] = []
    for (up, fn) in own_count.keys():
        with _upload_key_lock(up, fn):
            if am.image_ref_count(up, fn) > 0:   # 锁内 recheck TOTAL（评审 #11）
                kept.append(f"{up}/{fn}")
                continue
            p = _abs(str(UPLOAD_DIR_REL / up / fn))
            if not p.is_file():   # 评审 #18：仅 unlink 真实发生才入 deleted_files
                continue
            p.unlink()
            d = p.parent
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
            deleted.append(f"{up}/{fn}")
    return {"task_id": task_id, "removed_refs": len(rows),
            "deleted_files": deleted, "kept_files": kept}


# ====== 任务 ======

def _task_path(task_id: str) -> Path:
    if not task_id or "/" in task_id or "\\" in task_id or ".." in task_id:
        raise HTTPException(status_code=400, detail="invalid task_id")
    return _abs(str(TASK_DIR_REL / f"{task_id}.json"))


@router.post("/analysis-tasks")
async def create_analysis_task(request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """创建任务：payload 必须含 image_hashes[] 与 metadata。

    W2①/决策 #43【补缺 #R1/#R8】：status 由服务端强制写 QUEUED——客户端传
    status（≠QUEUED）一律 400，不传或显式传 QUEUED 恒 QUEUED；状态推进只经
    submit/review/PATCH status(仅 CANCELLED) 三个动作，封死创建即伪造状态的口子。
    W3③/决策 #13：submitter_id 客户端传参废弃（传了也忽略），owner_uid 与
    submitter_id 一律从 Bearer 令牌派生。project_id 非空时 require_project(write)
    校验成员资格（非成员/不可见 → 404，决策 #17）；建成后同步写 project_tasks
    归属索引（决策 #12）。

    W2①/目标澄清 L22（判别记录必须挂点位）：project_id 非空时 point_id **必填**
    （缺 → 400），须存在且属同一项目且 status=='active'（不存在/跨项目 → 404、
    已废弃 → 409）；个人空间（project_id 缺省）不允许传 point_id（→ 400），
    point_id 亦允许缺省（兼容口径登记：既有个人空间 API/用例不红）。
    W2②/D4：tags 选填（≤10 条、每条 1~20 字、去空白去重），落 task JSON
    record.tags 与 record_tags 表（W3 筛选索引）。
    错误序：project_id 形状 → require_project(404/403) → point_id 形状/必填
    (400) → 点位归属(404/409) → tags(400)，与 test_w2_boundaries 既有「身份先于
    值」口径一致。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    caller = _requester(request)   # 401 前置（strict 下 _auth_v2 已拦无头请求）
    if "status" in payload and payload.get("status") != "QUEUED":
        raise HTTPException(status_code=400, detail="status is server-controlled; only QUEUED accepted")
    img_hashes = payload.get("image_hashes") or []
    if not isinstance(img_hashes, list) or not img_hashes:
        raise HTTPException(status_code=400, detail="image_hashes required")
    # 评审 #6：每个 hash 须为非空字符串（拒空串/非字符串/None）——只把「格式不合法」
    # 这一档非空串静默 skip 的洞堵上；不强制 hex 形态，避免与既有 e2e 契约
    # （合成字符串字面量作伪 hash 建任务）失配。文件不存在由 _register_task_image_refs
    # 内部 _find_stored_as 静默跳过（评审 #2）。
    for h in img_hashes:
        if not isinstance(h, str) or not h:
            raise HTTPException(status_code=400,
                                detail="each image_hash must be a non-empty string")
    pid_raw = payload.get("project_id")
    project_id: Optional[int] = None
    if pid_raw not in (None, ""):
        try:
            project_id = int(pid_raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="project_id must be a positive integer")
        if project_id <= 0:
            raise HTTPException(status_code=400, detail="project_id must be a positive integer")
        _pa.require_project(caller["uid"], project_id, "write")   # 非成员 → 404（决策 #17）
    # W2①：点位挂靠（项目内必填；个人空间不得挂点位）
    pnt_raw = payload.get("point_id")
    point_id: Optional[int] = None
    if pnt_raw not in (None, ""):
        # 形态收严（W2 评审 #6，口径同 point_routes._coord 的 bool 拒绝）：
        # 拒 bool 与非整数数值——int(True)==1 / int(1.9)==1 的静默截断会把记录
        # 挂到错误点位上。整数与整数值浮点/数字串（前端序列化兼容）放行。
        if isinstance(pnt_raw, bool):
            raise HTTPException(status_code=400, detail="point_id must be a positive integer")
        if isinstance(pnt_raw, float):
            if not pnt_raw.is_integer():
                raise HTTPException(status_code=400,
                                    detail="point_id must be a positive integer")
            pnt_raw = int(pnt_raw)
        elif isinstance(pnt_raw, str):
            if not pnt_raw.strip().isdigit():
                raise HTTPException(status_code=400,
                                    detail="point_id must be a positive integer")
            pnt_raw = int(pnt_raw.strip())
        elif not isinstance(pnt_raw, int):
            raise HTTPException(status_code=400, detail="point_id must be a positive integer")
        point_id = int(pnt_raw)
        if point_id <= 0:
            raise HTTPException(status_code=400, detail="point_id must be a positive integer")
        if project_id is None:
            raise HTTPException(status_code=400, detail="point_id requires project_id")
    elif project_id is not None:
        raise HTTPException(status_code=400,
                            detail="point_id required: records must be attached to a point")
    if point_id is not None:
        # 点位唯一入口：不存在/跨项目 → 404、已废弃 → 409
        _pa.require_point_for_task(caller["uid"], point_id, project_id)
    tags = _pa.normalize_tags(payload.get("tags"))   # W2②：≤10 条、1~20 字、去重
    task_id = "ts_" + uuid.uuid4().hex[:12]
    meta = payload.get("metadata") or {}
    task = {
        "schema_version": "2.1.0",
        "task_id": task_id,
        "status": "QUEUED",
        "stage": "uploading",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "submitter_id": caller["name"],   # 决策 #13：令牌派生，客户端传参忽略
        "owner_uid": caller["uid"],
        "project_id": project_id,
        "point_id": point_id,             # W2①：挂靠点位（个人空间为 None）
        "image_hashes": img_hashes,
        "metadata": meta,
        "needs_professional_review": bool(
            payload.get("needs_professional_review")
            or (isinstance(meta, dict) and meta.get("needs_professional_review"))),
        "intake_split": payload.get("intake_split") or None,
        "failure": None,
        "professional_report_id": None,
        "miniapp_summary_id": None,
    }
    if tags:
        task["record"] = {"tags": tags}   # W2②：标签事实入 task JSON（D4）
    # 评审 #2：image_refs 写入失败时补偿回滚（删 task JSON + project_tasks 行 +
    # W2 标签行），保证 task JSON 与表侧一致性
    _write_task(task)
    _pa.index_task(task)   # 决策 #12：project_tasks 归属/列表索引（非事实存储）
    try:
        if tags:
            _pa.add_task_tags(task, tags)   # W2②：标签落 record_tags（筛选索引）
        _register_task_image_refs(task)   # 工单 W5①：上传即登记引用（方案 4.2【补缺 #R6】）
    except Exception:
        try:
            _pa.drop_task_tags(task_id, tags)
        except Exception:   # noqa: BLE001 - 补偿尽力而为，原始异常优先
            pass
        try:
            tp = _task_path(task_id)
            if tp.exists():
                tp.unlink()
        except OSError:
            pass
        try:
            c = _auth_module()._conn()
            c.execute("DELETE FROM project_tasks WHERE task_id=?", (task_id,))
            c.commit(); c.close()
        except Exception:   # noqa: BLE001
            pass
        raise
    _audit("create_analysis_task", task_id, {"image_count": len(img_hashes), "project_id": project_id},
           actor=f"uid:{caller['uid']}")
    # 出参恒附 record（effective 7 字段，与 GET /analysis-tasks/{id} 同形状；
    # W2 评审 #21：无标签时也带 record，避免同一资源两个出参形状）
    return {**task, "record": _pa.effective_record(task)}


@router.get("/analysis-tasks/{task_id}")
async def get_analysis_task(task_id: str) -> Dict[str, Any]:
    """任务详情（方案 5.2 轮询契约主端点）：经 _read_task 持任务锁读（评审 #6/#22）。

    出参附加 review 摘要（最新一轮，方案 7.2 review 摘要口径）与 finalized
    （=has_pass_review，方案 5.4「已复核」绿标判据——禁止用 status='COMPLETED'
    代指，评审 #20；多轮历史见 GET …/review-history）。

    W2③/§四⑥⑦：出参 record = effective_record(task)（7 字段：tags/urgency/
    hazard/description/cause_summary/plan_summary/cost_digest）——record 覆盖层
    优先、否则报告派生、两都无 ''（前端只赋值不做派生，D15/D13 界面不显示修改
    痕迹）。
    W2 评审 #19：出参补 owner_name（判别人显示名，口径同④ _member_display）与
    point（点位精简摘要 {id, code, note_name, status}，无点位为 None），使⑥
    「结果 · 马边-03」「判别人：张三」与④同一取数口径，前端无需另查成员/点位表。
    """
    task = _read_task(task_id)
    am = _auth_module()
    rec = am.latest_review_record(task_id)
    data = dict(task)
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    data["finalized"] = am.has_pass_review(task_id)
    data["record"] = _pa.effective_record(task)   # W2③：有效记录值（单点函数）
    data["owner_name"] = _pa.task_owner_name(task)   # W2 评审 #19（⑥ 判别人）
    data["point"] = _pa.point_brief(task.get("project_id"), task.get("point_id"))
    # 报告造价实际采用的坡长/坡高/灾种类别（只读派生，不落盘）：结果页「按实测
    # 坡长、坡高重算造价」面板用它带出预设值，避免写死的 12m/30m 与报告不一致
    try:
        data["rpt_geometry"] = _cost_engine_module().report_geometry(task.get("professional_report") or {})
    except Exception:
        data["rpt_geometry"] = None
    data["review"] = (
        {"round": rec.get("round"), "verdict": rec.get("verdict"),
         "reason": rec.get("reason") or "", "comment": rec.get("comment") or "",
         "submitted_at": rec.get("submitted_at"), "reviewed_at": rec.get("reviewed_at")}
        if rec else None)
    return data


@router.patch("/analysis-tasks/{task_id}/record")
async def patch_task_record(task_id: str, request: Request,
                            payload: Dict[str, Any]) -> Dict[str, Any]:
    """记录内容修改（W2③/定稿 D1/D2/D13/D14/D15/§一.6、§四⑦：⑦修改页唯一后端入口）。

    payload 白名单 {tags?, urgency?, hazard?, description?, cause_summary?,
    plan_summary?, cost_digest?}：未知字段 → 400；owner_uid/created_at → 400
    （时间与判别人是记录固有属性，任何人不可修改，§一.6）；urgency 白名单
    E0~E4（D14）；tags ≤10 条、每条 1~20 字、去重（D4）；文本槽字符串、≤2000 字。
    **权限：仅判别人本人**（owner_uid == caller.uid）——其他成员、项目 owner、
    全局 admin 一律 403（不复用 task_write_ok/_manage_ok：二者对 owner/admin 放行；
    与 W1 点位域口径一致，§七.1 前后端双保险）；archived 项目 403（guard 既有
    口径）；已复核定稿 → 403（_ensure_not_frozen）。
    写序（工单(四) 死口径）：① 校验 → ② 表先写（record_tags 差异行 +
    record_revisions 留痕 + project_tasks 摘要列，单事务）→ ③ task JSON
    （_update_task 锁内读-改-写）；③ 失败补偿回滚表侧（restore_record_edit）并
    返回 5xx——不允许「内容已生效但无留档」。
    幂等：diff 空（含标签集合等价）→ 200、不落 revision、不重复写表。
    返回 {task_id, record（修改后有效值，7 字段）, changed}——**不回显任何修改
    痕迹字段**（留档只进 record_revisions 表；D13/§一.5「界面不显示修改痕迹」
    的接口侧保证，响应全文无 revision 字样）。
    失败机器码（W2 评审 #20，供⑦ code→中文文案）：not_author / frozen /
    locked_field / unknown_fields / tags_invalid / tags_limit / tag_invalid /
    tag_too_long / urgency_invalid / field_invalid / field_too_long；
    **三种空的语义**（评审 #3，前端票同文）：tags:[] 清空标签、文本 '' 清空覆盖层
    （回落报告派生值）、不提交 urgency 键=不改等级（空 urgency 一律 400）。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    caller = _requester(request)
    for locked in ("owner_uid", "created_at"):
        if locked in payload:
            raise _pa.APIError(status_code=400, detail=f"{locked} is not editable",
                               code="locked_field")
    unknown = set(payload) - set(_pa._RECORD_EDIT_FIELDS)
    if unknown:
        raise _pa.APIError(status_code=400, detail=f"unknown fields: {sorted(unknown)}",
                           code="unknown_fields")
    patch: Dict[str, Any] = {}
    if "tags" in payload:
        # W2 评审 #3：显式 null 与「键缺省」语义不同——null 属「非 list」→ 400，
        # 不得当清空静默丢标签（清空走 tags:[]；建单缺省 None→[] 兼容不变）
        if payload.get("tags") is None:
            raise _pa.APIError(status_code=400,
                               detail="tags must be a list (use [] to clear)",
                               code="tags_invalid")
        patch["tags"] = _pa.normalize_tags(payload.get("tags"))
    if "urgency" in payload:
        patch["urgency"] = _pa.record_urgency(payload.get("urgency"))
    for text_field in ("hazard", "description", "cause_summary", "plan_summary",
                       "cost_digest"):
        if text_field in payload:
            patch[text_field] = _pa.record_text(text_field, payload.get(text_field))
    state: Dict[str, Any] = {}

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        # 仅判别人本人（D1）：owner/admin/其他成员 403；定稿后冻结 403
        if int(task.get("owner_uid") or 0) != int(caller["uid"]):
            raise _pa.APIError(status_code=403,
                               detail="only the record author can edit the record",
                               code="not_author")
        if _auth_module().has_pass_review(task_id):   # ⑦ 前端 code→文案（评审 #20）
            raise _pa.APIError(status_code=403, detail=_FROZEN_DETAIL, code="frozen")
        _ensure_not_frozen(task_id)   # 双保险（其它写入口统一 403 文案不变）
        new_record, changes = _pa.record_changes(task, patch)
        out: Dict[str, Any] = {
            "task_id": task_id,
            "record": _pa.effective_record({**task, "record": new_record}),
            "changed": bool(changes),
        }
        if not changes:   # 幂等：不写表、不落 revision、不改 JSON
            return out
        receipt = _pa.apply_record_edit(task, new_record, changes, caller["uid"])
        state["receipt"] = receipt          # 供 JSON 写失败时补偿
        task["record"] = new_record
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return out                          # 不回显 revision_id（D13 界面无痕）

    try:
        out = _update_task(task_id, _mut)
    except HTTPException:
        # W2 评审 #16：表已写后若再抛 HTTPException（后续加校验的防御面），同样
        # 按回执回滚表侧——有 receipt 才动，无则纯抛出
        if state.get("receipt"):
            try:
                _pa.restore_record_edit(state["receipt"])
            except Exception:   # noqa: BLE001 - 补偿尽力而为，原始异常优先
                pass
        raise
    except Exception:
        if state.get("receipt"):
            try:
                _pa.restore_record_edit(state["receipt"])
            except Exception:   # noqa: BLE001 - 补偿尽力而为，原始异常优先
                pass
        raise HTTPException(status_code=500,
                            detail="record write failed; table changes rolled back")
    _audit("record_patch", task_id,
           {"changed": out.get("changed"), "fields": sorted(patch)})
    return out


# ====== W3 产出链桥：显式触发识别（POST /analysis-tasks/{task_id}/run） ======
# 现状：v2 任务无真实识别生产者（professional_report 唯一写入点是占位骨架缓存，
# project_auth.py:79-88 登记「产出链本期不做」）——网页版⑤判别必需，故补显式 run：
# 请求持任务锁做权限/状态判定后置 ANALYZING 立即返回，模型调用在工作线程进行，
# 逐态落盘 ANALYZING→GENERATING_REPORT→COMPLETED/FAILED（failure 落因）。
# 不降级不伪造（与 /analyze 严格模式同源：analyze_pipeline.run_image_analysis）。
# 取舍（登记）：不做 create 即自动跑——既有 e2e 以伪 hash 建单走 intake-split 链，
# 自动跑会打破；显式 run 对失败重试友好。
PIPELINE_DEPS_FACTORY = None   # app.py mount 时注入（register_pipeline_deps）
_RUN_HANG_SEC = 600            # 悬挂阈：ANALYZING/GENERATING_REPORT 超过视为死任务（进程重启遗留）


def register_pipeline_deps(factory) -> None:
    """app.py mount 时注册 deps 工厂（返回 analyze_pipeline 的依赖包，含 run 函数）。
    工厂在 worker 线程内调用期执行——professional 测试对 app 模块属性的 monkeypatch
    照常生效。未注册（独立挂载/测试）时 run → 503。"""
    global PIPELINE_DEPS_FACTORY
    PIPELINE_DEPS_FACTORY = factory


def _ts_epoch(ts: Any) -> float:
    """task updated_at（%Y-%m-%dT%H:%M:%S%z）→ epoch；解析失败按 0（视为陈旧）。"""
    try:
        return time.mktime(time.strptime(str(ts), "%Y-%m-%dT%H:%M:%S%z"))
    except Exception:
        return 0.0


def _load_upload_b64(image_hash: str) -> str:
    """按 image hash 读回上传文件为 base64（W3 run 桥）：目录/文件名派生规则与
    POST /uploads 写入侧同源（_upload_dir_name/_find_stored_as）；缺失/多命中 →
    ''——由 worker 侧统一判缺失落 FAILED（不进模型调用），本函数不猜文件名。"""
    import base64 as _b64
    dir_name = _upload_dir_name(image_hash)
    name = _find_stored_as(dir_name, image_hash)   # 内部自拼 UPLOAD_DIR_REL，传目录名而非全路径
    if not name:
        return ""
    d = _abs(str(UPLOAD_DIR_REL / dir_name))
    return _b64.b64encode((d / name).read_bytes()).decode("ascii")


def _run_pipeline_worker(task_id: str) -> None:
    """后台识别线程（run 端点启动）：GENERATING_REPORT→COMPLETED/FAILED 逐态落盘；
    成功收尾在同一任务锁内写 professional_report（analyze 原生 output，新 schema
    键 hazard_type/risk_assessment/cost_assessment）+ 紧急等级桥接
    （emergency_screening.level → risk_assessment.urgency_level，供
    report_summary_cols 派生 record.urgency/摘要列，D18 端到端）+ sync_task_summary
    （project_auth 写序约束：摘要列与 JSON 一致，否则②仍灰⑧仍'—'）。"""
    deps: Dict[str, Any] = {}
    try:
        factory = PIPELINE_DEPS_FACTORY
        if factory is None:
            raise RuntimeError("pipeline deps not registered")
        deps = factory()

        def _set(status: str, stage: str, failure: Any = None) -> None:
            try:
                _update_task(task_id, lambda t: (
                    t.update({"status": status, "stage": stage, "updated_at":
                              time.strftime("%Y-%m-%dT%H:%M:%S%z")}),
                    t.update({"failure": failure} if failure is not None else {}),
                    t)[2])
            except Exception:
                pass

        _set("GENERATING_REPORT", "generating_report")
        task = _read_task(task_id)
        hashes = task.get("image_hashes") or []
        b64s = [_load_upload_b64(h) for h in hashes]
        # 上传文件缺失（被清理/丢盘）不进模型调用（W3 评审：无图依据的分析不可控、
        # 部分缺失静默少图无提示）——任一缺失即 FAILED，重传后可重跑
        missing = [h[:16] for h, b in zip(hashes, b64s) if not b]
        if missing:
            raise HTTPException(status_code=400,
                                detail="上传文件已缺失（" + str(len(missing)) + "/"
                                + str(len(hashes)) + " 张读不回），请重新上传后重试")
        if not b64s:
            raise HTTPException(status_code=400, detail="任务无有效图片，请重新上传后重试")
        out = deps["run"](b64s, task.get("metadata") or {}, deps, task_id)
        output = out["output"]
        # 紧急等级桥接：analyze output 的 E 等级在 emergency_screening.level，而
        # report_summary_cols.urgency 读 risk_assessment.urgency_level——补键映射，
        # 不创造数据（等级同一来源换位置）
        try:
            es = output.get("emergency_screening") or {}
            ra = output.get("risk_assessment")
            if isinstance(es, dict) and es.get("level"):
                if not isinstance(ra, dict):
                    ra = {}
                    output["risk_assessment"] = ra
                ra.setdefault("urgency_level", es["level"])
        except Exception:
            pass

        receipt: Any = None
        with _task_lock(task_id):
            t = _read_task(task_id)
            t["professional_report"] = output
            t["status"] = "COMPLETED"
            t["stage"] = "done"
            t["failure"] = None
            t["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            _write_task(t)
            receipt = _pa.sync_task_summary(t)
        _audit("task_run", task_id,
               {"status": "COMPLETED", "model": out.get("model"),
                "images": out.get("images_analyzed"), "batches": out.get("batches")})
    except HTTPException as e:
        try:
            _update_task(task_id, lambda t: (
                t.update({"status": "FAILED", "stage": "failed",
                          "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                          "failure": {"code": e.status_code, "detail": str(e.detail)[:300]}}),
                t)[1])
        except Exception:
            pass
        try:
            _audit("task_run", task_id, {"status": "FAILED", "code": e.status_code})
        except Exception:
            pass
    except Exception as e:   # 线程内兜底：任何未预期异常落 FAILED，不得悬挂
        try:
            _update_task(task_id, lambda t: (
                t.update({"status": "FAILED", "stage": "failed",
                          "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                          "failure": {"code": 500, "detail": str(e)[:300]}}),
                t)[1])
        except Exception:
            pass
        try:
            _audit("task_run", task_id, {"status": "FAILED", "code": 500})
        except Exception:
            pass


@router.post("/analysis-tasks/{task_id}/run")
def run_analysis_task(task_id: str, request: Request) -> Dict[str, Any]:
    """显式触发识别（W3 产出链桥）：持任务锁完成权限/状态判定并置 ANALYZING 后
    立即返回 {task_id, status}，模型调用在后台线程进行——⑤轮询经 GET
    /analysis-tasks/{id} 观测 QUEUED→ANALYZING→GENERATING_REPORT→COMPLETED/FAILED。

    权限：项目任务须 require_project(write)（非成员/软删 → 404，不泄漏存在性）且
    _write_ok（创建者/项目 owner/admin）；个人任务仅创建者 → 否则 403。
    状态机：仅 QUEUED/FAILED 可 run（其余 → 409 task_not_rerunnable）；FAILED 重试
    重置 failure；ANALYZING/GENERATING_REPORT 超过 _RUN_HANG_SEC（10 分钟，进程重启
    遗留的死任务）视为可重新 run——否则⑤轮询超时后永不可重试。
    图片：image_hashes 为空 → 400（无图不可识别）；上传文件缺失在 worker 侧按
    pipeline 语义失败落 FAILED（不降级不伪造）。"""
    caller = _requester(request)
    with _task_lock(task_id):
        task = _read_task(task_id)   # 404 短路
        if task.get("project_id"):
            _pa.require_project(caller["uid"], int(task["project_id"]), "write")
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="not allowed to run this task")
        status = str(task.get("status") or "")
        stale = (time.time() - _ts_epoch(task.get("updated_at"))) > _RUN_HANG_SEC
        if status in ("ANALYZING", "GENERATING_REPORT") and not stale:
            raise _pa.APIError(status_code=409, detail="task is already running",
                               code="task_not_rerunnable")
        if status not in ("QUEUED", "FAILED") and not (status in ("ANALYZING", "GENERATING_REPORT") and stale):
            raise _pa.APIError(status_code=409, detail=f"task {status} is not rerunnable",
                               code="task_not_rerunnable")
        if not (task.get("image_hashes") or []):
            raise HTTPException(status_code=400, detail="no images attached to this task")
        if PIPELINE_DEPS_FACTORY is None:
            raise HTTPException(status_code=503,
                                detail="识别管线未配置（run 依赖未注册），请联系管理员。")
        t2 = dict(task)
        t2["status"] = "ANALYZING"
        t2["stage"] = "analyzing"
        t2["failure"] = None
        t2["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        _write_task(t2)
    threading.Thread(target=_run_pipeline_worker, args=(task_id,), daemon=True).start()
    _audit("task_run", task_id, {"status": "ANALYZING", "actor": f"uid:{caller['uid']}"})
    return {"task_id": task_id, "status": "ANALYZING"}


@router.get("/analysis-tasks/{task_id}/summary")
async def task_miniapp_summary(task_id: str) -> Dict[str, Any]:
    """返回给小程序客户端的安全摘要。基于任务的 latest_professional_report 简化而来。"""
    task = _read_task(task_id)

    # 简化：从 metadata → 占位摘要；真实数据应来自 professional_report 字段
    summary = {
        "task_id": task_id,
        "status": task.get("status", "AI_DRAFT"),
        "emergency_level": task.get("last_emergency_level", "E1"),
        "headline": task.get("headline") or "暂未生成详细分析；建议补充更清晰的全景/坡脚/裂缝图片。",
        "preliminary_hazard": task.get("preliminary_hazard", []),
        "what_to_do_now": task.get("what_to_do_now", ["避免非必要人员靠近", "提交更清晰图片", "联系属地专业单位"]),
        "do_not_do": task.get("do_not_do", ["攀爬/敲击松动块体", "自行清危", "跨越警戒线"]),
        "why": task.get("why", ["图片信息不充分，待补拍与人工复核"]),
        "information_missing": task.get("information_missing", [
            "比例尺 / 已知尺寸物体",
            "降雨与历史变化",
            "坡脚受威胁对象详情",
        ]),
        "photos_to_add": task.get("photos_to_add", ["全景", "坡脚", "裂缝", "已有防护设施"]),
        "requires_professional_review": True,
        "disclaimer": "本摘要仅供辅助决策；不构成法定灾害等级认定或施工依据。需属地专业单位出具正式意见。",
    }
    _audit("summary", task_id, {"status": task.get("status")})
    return summary


@router.get("/analysis-tasks/{task_id}/professional-report")
async def task_professional_report(task_id: str) -> Dict[str, Any]:
    """返回专业报告；当前默认 fallback 为占位。"""
    task = _read_task(task_id)   # 持任务锁读（评审 #6/#22）
    report = task.get("professional_report")
    if report is None:
        report = {
            "schema_version": "2.0.0",
            "task_id": task_id,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "language": "zh-CN",
            "image_quality": {"overall": "partially_usable", "images": []},
            "observations": [],
            "annotations": {"version": "2.0.0", "items": []},
            "hazard_candidates": [{
                "candidate_id": "HC-1",
                "name": "evidence_insufficient",
                "rank": 1,
                "confidence_score": 0.0,
                "supporting_evidence": [],
                "contradictory_evidence": [],
                "alternative_explanations": [],
                "missing_key_evidence": ["比例尺", "地质剖面", "近期降雨"],
                "needs_field_verification": True,
                "needs_monitoring": False,
                "needs_investigation": True,
                "emergency_implication": "watch",
            }],
            "alternative_explanations": ["稳定普通岩壁"],
            "emergency_screening": {
                "level": "E1",
                "is_statutory_grade": False,
                "entry_conditions": [],
                "exclusion_conditions": [],
                "escalation_conditions": ["新增异常事实"],
                "user_text": "信息不足",
                "professional_text": "等待 VLM 与人工",
                "mandatory_review": False,
            },
            "hazard": {"score": "low", "rationale": "evidence_insufficient", "evidence_ids": [], "is_statutory_conclusion": False},
            "exposure": {"score": "low", "rationale": "evidence_insufficient", "evidence_ids": [], "is_statutory_conclusion": False},
            "vulnerability": {"score": "low", "rationale": "evidence_insufficient", "evidence_ids": [], "is_statutory_conclusion": False},
            "consequences": {"score": "low", "rationale": "evidence_insufficient", "evidence_ids": [], "is_statutory_conclusion": False},
            "overall_risk": {"score": "low", "rationale": "evidence_insufficient", "evidence_ids": [], "is_statutory_conclusion": False},
            "action_plan": {"immediate": [], "within_24h": [], "within_7d": [], "long_term": []},
            "monitoring_plan": [],
            "investigation_plan": [],
            "treatment_options": [],
            "cost_estimate": {
                "mode": "no_price",
                "can_numeric_total": False,
                "data_completeness_score": 0.0,
                "currency": None, "price_base_date": None, "region": None,
                "quota_source": None, "price_source": None,
                "quantity_basis": None, "cost_items": [], "cost_summary": {},
                "exclusions": [], "key_cost_drivers": [], "value_engineering": [],
                "accuracy_note": "evidence_insufficient",
                "human_review_status": "pending",
            },
            "normative_references": [],
            "uncertainties": ["图不充分；等待补充更高质量图片与人工核验"],
            "data_requests": ["比例尺/卷尺", "现场降雨记录", "坡脚受威胁对象清单"],
            "compliance_statement": {
                "statutory_grade": "not_determinable_from_image",
                "design_status": "concept_only_not_for_construction",
                "human_review_required": True,
                "standard_basis": [],
            },
        }
        # 写回缓存：锁内读-改-写（评审 #6——原锁外裸回写与丢写同源）；
        # 派生缓存回写非内容写入，pass 定稿后显式放行（评审 #12 口径注明）
        # W2⑤：同事务按迁移侧口径回填摘要列（旧 schema 占位骨架 → 一律留空，
        # 禁止拿占位 E1 当真实等级）；JSON 写失败则摘要列回滚（补偿回执）
        state: Dict[str, Any] = {}

        def _fill(t: Dict[str, Any]) -> Dict[str, Any]:
            if t.get("professional_report") is not None:
                return t["professional_report"]
            t["professional_report"] = report
            state["receipt"] = _pa.sync_task_summary(t)
            return report

        try:
            report = _update_task(task_id, _fill)
        except HTTPException:
            raise
        except Exception:
            if state.get("receipt"):
                try:
                    _pa.restore_task_summary(state["receipt"])
                except Exception:   # noqa: BLE001 - 补偿尽力而为，原始异常优先
                    pass
            raise
    else:
        # 报告已存在（真实识别报告生产者落盘 / W5 迁移产物）：回读时同步摘要列
        # （W2⑤「有报告即有列」收口；新 schema 派生、旧 schema 留空、值未变不写库；
        # 不改 JSON → 无需 _update_task 与补偿）
        _pa.sync_task_summary(task)
    _audit("professional_report", task_id, {"cached": True})
    return report


@router.get("/analysis-tasks/{task_id}/annotations")
async def task_annotations(task_id: str) -> Dict[str, Any]:
    task = _read_task(task_id)   # 持任务锁读（评审 #6/#22）
    report = task.get("professional_report") or {}
    ann = report.get("annotations") or {"version": "2.0.0", "items": []}
    _audit("annotations", task_id)
    return {"task_id": task_id, **ann}


_FROZEN_DETAIL = "task finalized by review pass; content frozen"


def _ensure_not_frozen(task_id: str) -> None:
    """W2⑦ pass 锁（方案 4.2【补缺 #R22】，评审 #3/#12/#19）：已复核定稿
    （最新一轮 review_records.verdict='pass'，禁用 status='COMPLETED' 代指）后
    内容冻结，全部 task JSON 内容写入口统一 403（同一文案）——additional-data、
    intake-split、questions/answer、parameter-review PATCH、cost-readiness、
    cost-estimate、feedback 七处；submit 另按 409（不可再发起，A7 口径）。
    RETURNED 不入锁（return 后可改/再 submit）。

    显式放行面（评审 #12「显式允许并注明」）：view/parameter-review/
    treatment-options/professional-report 四个 GET 侧派生缓存/骨架回写非内容
    写入（由已冻结内容确定性派生），不入锁；「内容删除/编辑锁」的 DELETE/PATCH
    /analysis-tasks/{id}（决策 #18）本期无实现载体，登记至后续「记录删除」票。
    须在锁内调用（_update_task 的 mutator 首行）以与写入原子化。
    """
    if _auth_module().has_pass_review(task_id):
        raise HTTPException(status_code=403, detail=_FROZEN_DETAIL)


@router.post("/analysis-tasks/{task_id}/additional-data")
async def task_additional_data(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """事后补录通道（方案 5.2【补缺 #R35】）：只写业务数据、不再改 status——
    W2① 废止原 :325 的 PENDING_REVIEW 写入（避免「刚建的任务被打到待审态」与
    产出链推进冲突）；提交复核一律走 POST …/submit。
    W3② write 细分：仅创建者/项目 owner/admin 可写（task_write_ok）→ 否则 403。
    W2⑦ pass 锁：定稿后内容冻结 → 403（_ensure_not_frozen，覆盖面口径见其文档）。
    """
    caller = _requester(request)

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="write requires creator/owner/admin")
        _ensure_not_frozen(task_id)
        additional = task.setdefault("additional_data", [])
        additional.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "data": payload})
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return {"task_id": task_id, "status": task["status"], "additional_count": len(additional)}

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）
    _audit("additional_data", task_id, {"len": out["additional_count"]})
    return out


# 可发起 submit 的源态（W2⑤/决策 #26）
#
# 【偏离方案 4.7，产出链票落地后收窄】方案 4.7 口径可发起 =
# {GENERATING_REPORT, COMPLETED, RETURNED, FAILED}；W2 废止
# intake-split/questions/answer/cost-readiness 的状态写入后、产出链
# （决策 #41，本期不做）落地前无人能产生 GENERATING_REPORT，按方案口径
# submit 将不可达——故本期放宽 QUEUED/ANALYZING/WAITING_FOR_USER_INPUT
# 三态（共 7 态可发起），待审两态与 CANCELLED 上发起一律 409；产出链票
# 落地后收窄回方案口径（test_status_lock.py A5 用例注释同文）。
_SUBMITTABLE = {
    "QUEUED", "ANALYZING", "WAITING_FOR_USER_INPUT", "GENERATING_REPORT",
    "COMPLETED", "RETURNED", "FAILED",
}
# 待审两态（决策 #44）：verdict 覆盖两态，无两级串联
_PENDING_REVIEW_STATES = {"PENDING_REVIEW", "PENDING_PROFESSIONAL_REVIEW"}


@router.post("/analysis-tasks/{task_id}/submit")
async def submit_for_review(task_id: str, request: Request,
                            payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """提交复核（W2④/方案 7.2【补缺 #R1】）：write 权限——创建者可提交自己创建的
    记录，owner/admin 可提交任意记录。目标态（决策 #44 两条件）：默认
    PENDING_REVIEW，命中专业项规则置 PENDING_PROFESSIONAL_REVIEW——造价
    cost_readiness.level==L2 **或** 创建者标记「需专业核查」（create 的
    needs_professional_review/metadata 承载，或本端点入参
    {needs_professional_review: true}，评审 #24）。
    出参 {status, review:{round, submitted_at}}（7.2 唯一准绳）。
    源态口径见 _SUBMITTABLE 定义处注释（含【偏离方案 4.7，产出链票落地后收窄】）。

    W2⑦ pass 锁：已复核定稿（最新一轮 review_records.verdict='pass'）不可再
    submit → 409；判据是留痕最新一轮 verdict，禁止用 status='COMPLETED' 代指；
    RETURNED 不入锁（return 后可再 submit）。

    并发与原子性（评审 #1/#2/#10）：检查-留痕-写盘全程持任务级锁（防双击双发
    与状态检查-写入竞态）；留痕落库后 task JSON 写失败时补偿删除该未决行
    （remove_review_record），杜绝「有留痕行但状态未推进」的孤儿轮次。
    残余窗口：进程在留痕 commit 与 JSON 写之间崩溃仍可能不一致（补偿只覆盖
    可捕获异常），已知窗口登记于此（评审 #10）。
    """
    caller = _requester(request)
    if payload is not None and not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    payload = payload or {}
    with _task_lock(task_id):
        task = _read_task(task_id)
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="submit requires write permission (creator/owner/admin)")
        unknown = set(payload) - {"needs_professional_review"}
        if unknown:
            raise HTTPException(status_code=400, detail=f"unknown fields: {sorted(unknown)}")
        am = _auth_module()
        if am.has_pass_review(task_id):
            raise HTTPException(status_code=409, detail="task finalized by review pass; not submittable")
        if task.get("status") not in _SUBMITTABLE:
            raise HTTPException(status_code=409, detail="task status not submittable")
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        rec = am.add_review_record(task_id, submitted_by=caller["uid"], submitted_at=now)
        professional = (
            (task.get("cost_readiness") or {}).get("level") == "L2"
            or bool(payload.get("needs_professional_review"))
            or bool(task.get("needs_professional_review"))
            or bool((task.get("metadata") or {}).get("needs_professional_review")))
        target = "PENDING_PROFESSIONAL_REVIEW" if professional else "PENDING_REVIEW"
        task["status"] = target
        task["updated_at"] = now
        try:
            _write_task(task)
        except Exception:
            am.remove_review_record(task_id, rec["round"])   # 评审 #10 补偿回滚
            raise
    _audit("submit_review", task_id, {"round": rec["round"], "status": target})
    return {"status": target, "review": {"round": rec["round"], "submitted_at": rec["submitted_at"]}}


@router.post("/analysis-tasks/{task_id}/review")
async def task_review(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """出具 verdict（W2④/方案 7.2【补缺 #R1】）：manage 权限——仅 owner/全局 admin，
    member 写 verdict → 403。入参严格校验 {verdict: pass|return, reason?, comment?}
    （现状「任意 payload 原样落盘」的行为废止，方案 7.3 第 6 条）；verdict='return'
    时 reason 必填（缺→400，决策 #45）。verdict 映射唯一（决策 #42）：pass→COMPLETED、
    return→RETURNED；APPROVED 保留枚举位不写入。结论唯一落 review_records
    （决策 #46，取代旧 review JSON 落盘），经 _write_task 联动 project_tasks.status。
    出参 {status, reviewed_at, review:{round, verdict, reason, comment}}（7.2 唯一准绳）。

    【口径说明】W2 无项目层：「owner」以记录 owner_uid（create 服务端派生的创建者）
    承载，非 owner member（含对他人记录）一律 403；方案 4.3「member 含自己创建的
    记录写 verdict→403」的项目语境（项目 owner≠创建者）随 W3 项目层落地收严。
    自审自批残余风险登记见 _manage_ok 文档（评审 #4/#25）。

    并发与原子性（评审 #1/#10/#21）：检查-decide-写盘全程持任务级锁；已决轮
    拒绝覆盖（decide_review_record 抛 ValueError → 409，防陈旧二次 decide 毁掉
    决策 #46 证据链）；留痕回填后 task JSON 写失败时补偿恢复该轮原状
    （restore_review_record）。残余窗口同 submit（崩溃于两步之间，登记于此）。
    """
    caller = _requester(request)
    with _task_lock(task_id):
        task = _read_task(task_id)
        if not _manage_ok(task, caller):
            raise HTTPException(status_code=403, detail="review requires manage permission (owner/admin)")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="payload must be object")
        unknown = set(payload) - {"verdict", "reason", "comment"}
        if unknown:
            raise HTTPException(status_code=400, detail=f"unknown fields: {sorted(unknown)}")
        verdict = payload.get("verdict")
        if verdict not in ("pass", "return"):
            raise HTTPException(status_code=400, detail="verdict must be 'pass' or 'return'")
        reason = str(payload.get("reason") or "").strip()
        comment = str(payload.get("comment") or "").strip()
        if verdict == "return" and not reason:
            raise HTTPException(status_code=400, detail="reason required when verdict='return'")
        if task.get("status") not in _PENDING_REVIEW_STATES:
            raise HTTPException(status_code=409, detail="task not in pending-review state")
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        new_status = "COMPLETED" if verdict == "pass" else "RETURNED"
        am = _auth_module()
        prev = am.latest_review_record(task_id)   # 补偿恢复用（评审 #10）
        try:
            rec = am.decide_review_record(task_id, verdict=verdict, reason=reason, comment=comment,
                                          reviewer_uid=caller["uid"], reviewed_at=now)
        except ValueError:   # 已决轮拒绝覆盖（评审 #21）
            raise HTTPException(status_code=409, detail="review round already decided")
        task["status"] = new_status
        task["updated_at"] = now
        try:
            _write_task(task)
        except Exception:
            am.restore_review_record(task_id, rec["round"], prev)   # 评审 #10 补偿回滚
            raise
    _audit("review_verdict", task_id, {"round": rec["round"], "verdict": verdict, "status": new_status})
    return {"status": new_status, "reviewed_at": now,
            "review": {"round": rec["round"], "verdict": verdict, "reason": reason, "comment": comment}}


@router.get("/analysis-tasks/{task_id}/review-history")
async def task_review_history(task_id: str) -> Dict[str, Any]:
    """复核历史（方案 5.5「复核历史」区取数，评审 #20）：round 倒序返回各轮
    提交人/时间/结论/理由/意见（review_records 全列口径：round/submitted_by/
    submitted_at/verdict/reason/comment/reviewer_uid/reviewed_at），并带 finalized
    （=has_pass_review，方案 5.4「已复核」绿标判据——禁止用 status='COMPLETED'
    代指）。任务不存在 → 404（与其余任务端点同口径）。
    """
    _read_task(task_id)   # 存在性校验（持锁读，评审 #6/#22）
    am = _auth_module()
    recs = list(reversed(am.list_review_records(task_id)))   # round 倒序（方案 5.5）
    return {
        "task_id": task_id,
        "finalized": am.has_pass_review(task_id),
        "reviews": [{
            "round": r.get("round"),
            "submitted_by": r.get("submitted_by"),
            "submitted_at": r.get("submitted_at"),
            "verdict": r.get("verdict"),
            "reason": r.get("reason") or "",
            "comment": r.get("comment") or "",
            "reviewer_uid": r.get("reviewer_uid"),
            "reviewed_at": r.get("reviewed_at"),
        } for r in recs],
    }


@router.post("/analysis-tasks/{task_id}/feedback")
async def task_feedback(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """反馈追加（内容写入口）：W3② write 细分——仅创建者/项目 owner/admin 可写
    （task_write_ok）→ 否则 403；W2⑦ pass 锁——定稿后内容冻结 → 403
    （_ensure_not_frozen；评审 #19：不得把 pass 后可写固化为契约）。"""
    caller = _requester(request)

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="write requires creator/owner/admin")
        _ensure_not_frozen(task_id)
        feedback = task.setdefault("feedback", [])
        feedback.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "data": payload})
        return {"task_id": task_id, "feedback_count": len(feedback)}

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）
    _audit("feedback", task_id, {"len": out["feedback_count"]})
    return out


# ====== mount helper ======
# ====== W5：描述润色 V2 面（小程序 [✨润色描述] 唯一调用面） ======

def _model_pkg():
    """取 09_model 包（app.py 已按 'ninemodel' 装载则共用，否则按同款 importlib 方式
    自装载，见 app.py:45-60）：返回模块或 None（None → 路由降级原样返回，不 500）。"""
    mod = _sys.modules.get("ninemodel")
    if mod is not None and hasattr(mod, "get_default_provider"):
        return mod
    # 复用 app.py 已装载的**同一实例**（其模块名可能是 '09_model' 或 'ninemodel'，
    # 取决于 app.py:45-60 的分支）；二次装载会产生两份 model_config 状态。
    for cand in list(_sys.modules.values()):
        d = getattr(cand, "__dict__", None)
        if not isinstance(d, dict):
            continue
        pkg = d.get("model_pkg")
        if pkg is not None and hasattr(pkg, "get_default_provider"):
            return pkg
        if (getattr(cand, "__name__", "").endswith("09_model")
                and hasattr(cand, "get_default_provider")):
            return cand
    try:
        pkg_init = _ROOT / "09_model" / "__init__.py"
        if not pkg_init.exists():
            return None
        spec = _u.spec_from_file_location("ninemodel", str(pkg_init),
                                         submodule_search_locations=[str(pkg_init.parent)])
        mod = _u.module_from_spec(spec)
        _sys.modules["ninemodel"] = mod
        for sub in ("base_provider", "mock_provider", "MiniMax_provider",
                    "provider_router", "model_config"):
            sub_path = pkg_init.parent / f"{sub}.py"
            if sub_path.exists():
                sspec = _u.spec_from_file_location(f"ninemodel.{sub}", str(sub_path))
                smod = _u.module_from_spec(sspec)
                _sys.modules[f"ninemodel.{sub}"] = smod
                sspec.loader.exec_module(smod)
                setattr(mod, sub, smod)
        spec.loader.exec_module(mod)
        return mod
    except Exception:   # noqa: BLE001 - 依赖缺失时降级（路由不 500）
        return None


def _polish_helpers():
    """复用 app.py 的润色三件套（_build_polish_prompt / _filter_polish_options /
    _parse_polish_versions；与 /analyze 同源的防幻觉守卫）。app.py 由 run_server 与
    各测试以不同模块名装载，故按函数名在 sys.modules 内探测（与 conftest.
    _iter_auth_modules 同款做法）；未找到 → None（降级原样返回）。"""
    for mod in list(_sys.modules.values()):
        d = getattr(mod, "__dict__", None)
        if not isinstance(d, dict):
            continue
        if all(callable(d.get(k)) for k in ("_build_polish_prompt",
                                            "_filter_polish_options",
                                            "_parse_polish_versions")):
            return d
    return None


@router.post("/polish")
def polish_text(request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """描述润色（W5/[✨润色描述] 唯一调用面；V2 面带鉴权）：
    payload {description, image_context?} → {options:[≤3 版本], original, note?}。
    - **鉴权**：挂本 router 的 _auth_v2 + _require_task_access（401 兜底）；
      登记：V1 POST /polish（app.py:2153）无鉴权依赖、既有用例经 app.polish 直调
      （test_polish_no_fabrication.py:89），本期**不改 V1**（会牵动 14_miniapp/static
      与既有用例），只新增本带鉴权面。
    - **复用**：app.py 的 _build_polish_prompt/_filter_polish_options/
      _parse_polish_versions（只改文字不加事实的守卫，与 /analyze 同源）。
    - **降级**（与 V1 同口径，不报错）：未配置真实模型 / mock / 三件套缺失 /
      模型异常 → 原样返回 {options:[text], original:text, note}。
    - 空描述 → {options: [], original: ''}（与 V1 一致）。
    """
    caller = _requester(request)   # 401 前置（strict 下 guard 已拦无头请求）
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    text = str(payload.get("description") or "").strip()
    if not text:
        return {"options": [], "original": ""}
    helpers = _polish_helpers()
    pkg = _model_pkg()
    provider = None
    try:
        provider = pkg.get_default_provider() if pkg else None
    except Exception:   # noqa: BLE001
        provider = None
    if (helpers is None or provider is None or not provider.is_configured()
            or provider.name == "mock"):
        return {"options": [text], "original": text,
                "note": "未配置真实模型，原样返回。"}
    image_context = payload.get("image_context")
    prompt = helpers["_build_polish_prompt"](text, image_context)
    try:
        base = helpers["_serialize_image_context"](image_context) \
            if callable(helpers.get("_serialize_image_context")) else ""
    except Exception:   # noqa: BLE001
        base = ""

    def _call_model(p: str) -> str:
        """模型调用（偶发限流/网络抖动自动重试一次，与 /analyze 同行为）。"""
        last_err = None
        for _attempt in range(2):
            try:
                resp = provider.chat(pkg.ModelCallRequest(model_role="text", prompt=p,
                                                          max_retries=1))
                return (resp.text or "").strip()
            except pkg.ModelError as e:   # noqa: PERF203
                last_err = e
        raise pkg.ModelError(getattr(last_err, "code", "model_call_failed"),
                             "润色失败（已自动重试）")

    note_parts: List[str] = []
    try:
        uniq = helpers["_parse_polish_versions"](_call_model(prompt))
        if not uniq:
            uniq = helpers["_parse_polish_versions"](_call_model(
                prompt + "\n\n【输出修正】上一次输出被截断或格式错误。请压缩篇幅："
                         "每个版本不超过 150 字，仍输出 3 个字符串的 JSON 数组，完整闭合。"))
    except Exception as e:   # noqa: BLE001 - 模型失败 → 原样返回（不降级报错）
        return {"options": [text], "original": text,
                "note": f"润色失败（已自动重试）: {getattr(e, 'code', 'error')}"}
    if not uniq:
        return {"options": [text], "original": text, "note": "模型未返回有效结果"}
    try:
        filtered = helpers["_filter_polish_options"](text, uniq, base)
    except Exception:   # noqa: BLE001 - 守卫异常 → 原样返回
        return {"options": [text], "original": text, "note": "润色守卫异常，原样返回。"}
    options = list(filtered.get("options") or [])
    if filtered.get("dropped"):
        note_parts.append("已自动剔除 " + str(len(filtered["dropped"]))
                          + " 个偏离原文的版本")
    if 0 < len(options) < 3:
        try:
            avoid = list(options) + [d["text"] for d in filtered.get("dropped") or []]
            uniq2 = helpers["_parse_polish_versions"](_call_model(
                helpers["_build_polish_prompt"](text, image_context, avoid=avoid,
                                                need=3 - len(options))))
            if uniq2:
                filtered2 = helpers["_filter_polish_options"](text, uniq2, base)
                added = 0
                for v in filtered2.get("options") or []:
                    if v not in options and v != text and len(options) < 3:
                        options.append(v)
                        added += 1
                if added:
                    note_parts.append("已自动补足 " + str(added) + " 个版本")
        except Exception:   # noqa: BLE001 - 补足轮失败不影响主结果
            pass
    if len(options) < 3:
        note_parts.append("可确认版本不足3个：为避免编造已从严保留")
    result: Dict[str, Any] = {"options": options[:3], "original": text}
    if note_parts:
        result["note"] = "；".join(note_parts)
    _audit("polish", "v2", {"options": len(result["options"])},
           actor=f"uid:{caller['uid']}")
    return result


def mount_v2(app: FastAPI) -> None:
    app.include_router(router)


# ====== V2.1 新增（任务书第十八节） ======

def _read_task(task_id: str) -> Dict[str, Any]:
    p = _task_path(task_id)
    if not p.exists():
        raise HTTPException(status_code=404, detail="task not found")
    # 与 _write_task 共用任务级锁：Windows 下 os.replace 会拒绝替换仍被读句柄
    # 占用的目标文件（读句柄未开 FILE_SHARE_DELETE），读侧持锁即杜绝本进程内
    # 「读窗口撞替换」的 PermissionError（W2⑥）。
    with _task_lock(task_id):
        return json.loads(p.read_text(encoding="utf-8"))


_TASK_LOCKS: Dict[str, threading.RLock] = {}
_TASK_LOCKS_GUARD = threading.Lock()


def _task_lock(task_id: str) -> threading.RLock:
    """任务级锁（W2⑥/决策 #41：每 task 一把，可重入），进程内互斥同一 task
    JSON 的读与写。"""
    with _TASK_LOCKS_GUARD:
        lk = _TASK_LOCKS.get(task_id)
        if lk is None:
            lk = threading.RLock()
            _TASK_LOCKS[task_id] = lk
        return lk


_UPLOAD_KEY_LOCKS: Dict[Tuple[str, str], threading.RLock] = {}
_UPLOAD_KEY_LOCKS_GUARD = threading.Lock()


def _upload_key_lock(upload_dir: str, stored_as: str) -> threading.RLock:
    """按 (upload_dir, stored_as) 分键的进程内互斥（评审 #11 修正）：
    把「删 image_refs 行 → recheck 计数 → unlink 物理文件」三步收口到同一锁内，
    防多线程并发 release 各自任务却仍共享同一文件的竞态（双方各自看到 pre=1、
    各自 unlink 同一文件的双删窗口）。跨进程终极一致需迁移到硬删事务级锁
    （任务硬删接口落地时联动）；本期进程内界内防双删。"""
    key = (upload_dir, stored_as)
    with _UPLOAD_KEY_LOCKS_GUARD:
        lk = _UPLOAD_KEY_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _UPLOAD_KEY_LOCKS[key] = lk
        return lk


def _write_task(task: Dict[str, Any]) -> None:
    """统一落盘（W2⑥/方案 4.2 收口）：临时文件 + os.replace 原子写 + 任务级锁，
    并在 project_tasks 表存在时同步 UPDATE status 冗余列（表不存在跳过，
    W3 建表后自动生效）。凡改 task JSON 的写入点一律经本函数（禁止
    p.write_text 直写）。

    防护边界（评审 #1 修正原表述）：本函数只防「撕裂」（绝不半写：目标文件
    仅在 replace 成功后更新）；「丢写」（并发读-改-写互相覆盖）不归本函数——
    由 _update_task 把整个读-改-写周期罩进任务级锁收口（决策 #41 两问分开）。

    os.replace 带短退避重试：Windows 下目标文件被并发读者短暂占用时抛
    PermissionError（读句柄未开 FILE_SHARE_DELETE），重试可穿过；任何异常
    路径都清理临时文件（评审 #7——非 PermissionError 的 OSError 不残留 .tmp-*）。
    """
    task_id = task["task_id"]
    p = _task_path(task_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(task, ensure_ascii=False, indent=2)
    with _task_lock(task_id):
        tmp = p.with_name(p.name + ".tmp-" + uuid.uuid4().hex[:8])
        tmp.write_text(data, encoding="utf-8")
        try:
            last_err: Optional[OSError] = None
            for _ in range(50):
                try:
                    os.replace(str(tmp), str(p))
                    last_err = None
                    break
                except PermissionError as e:  # Windows 共享冲突，短退避重试
                    last_err = e
                    time.sleep(0.02)
            if last_err is not None:
                raise last_err
        finally:
            if tmp.exists():   # replace 成功后 tmp 已不存在；失败路径一律清残留
                try:
                    tmp.unlink()
                except OSError:
                    pass
        # **提交点 = JSON 已 replace**（W2 评审 #2）：状态冗余列同步失败不得冒泡——
        # 否则调用方（PATCH record）会把「内容已生效」误判为写失败并回滚表侧留档，
        # 正好制造验收#8 明令禁止的「内容已生效但无留档」。同步失败仅记 stderr，
        # 下次该任务写盘自愈（status 冗余列非事实源，事实=task JSON）。
        try:
            _auth_module().sync_task_status(task_id, task.get("status") or "")
        except Exception as e:   # noqa: BLE001
            _sys.stderr.write(f"[warn] sync_task_status failed: {task_id}: {e}\n")


def _update_task(task_id: str, mutate):
    """锁内读-改-写（评审 #1/#11）：mutator(task) 就地改写任务 dict 并返回响应体，
    整个 RMW 周期罩在同一把任务级锁内——防并发交叉写互相覆盖（丢写）；
    mutator 抛 HTTPException 即不写盘。写入口（intake-split/questions/answer/
    additional-data/parameter-review PATCH/cost-readiness/cost-estimate/feedback）
    一律经本函数，禁止「_read_task→锁外改→_write_task」的跨锁窗口。
    """
    with _task_lock(task_id):
        task = _read_task(task_id)      # 404 在此短路；RLock 可重入
        out = mutate(task)              # 就地改写；可抛 HTTPException（不写盘）
        _write_task(task)
        return out


def _validate_status(s: str) -> bool:
    """W2②/决策 #43：白名单收敛 11 词（PENDING_REVIEW/RETURNED 补入，
    DRAFT/UPLOADING/IMAGE_CHECKING/SAFETY_SCREENING 4 个无生产者词裁剪）。
    APPROVED 与 WAITING_FOR_USER_INPUT 为「预留不写入」词（决策 #42/方案 4.2）：
    保留枚举位，产出链与复核不写入，?status= 过滤对其恒空集。
    """
    return s in {
        "QUEUED", "ANALYZING", "WAITING_FOR_USER_INPUT", "GENERATING_REPORT",
        "PENDING_REVIEW", "PENDING_PROFESSIONAL_REVIEW", "RETURNED", "APPROVED",
        "COMPLETED", "FAILED", "CANCELLED",
    }


@router.post("/analysis-tasks/{task_id}/intake-split")
async def analyze_intake_split(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """V2.1：接收 description/location/capture_time，返回 5 类拆分容器。
    W2①：只写业务数据，不再写 status（状态仅由 submit/review/PATCH(仅 CANCELLED)
    改变）。W3② write 细分：仅创建者/项目 owner/admin → 否则 403。
    W2⑦ pass 锁：定稿后内容冻结 → 403（_ensure_not_frozen）。"""
    caller = _requester(request)

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="write requires creator/owner/admin")
        _ensure_not_frozen(task_id)
        desc = payload.get("description", "") or ""
        loc = payload.get("location", "") or ""
        when = payload.get("capture_time", "") or ""
        out = _intake_mod.build_intake_payload(desc, loc, when)
        task.setdefault("intake_history", []).append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "out": out})
        task["intake_split"] = out
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return out

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）
    _audit("intake_split", task_id, {"char_count": out.get("char_count", 0)})
    return out


@router.get("/analysis-tasks/{task_id}/view")
async def get_view(task_id: str) -> Dict[str, Any]:
    """V2.1：返回 miniapp_view（5 类卡片）。"""
    task = _read_task(task_id)   # 持任务锁读（评审 #6/#22）
    cached = task.get("view_cache")
    if cached is not None:
        return cached
    intake = task.get("intake_split") or {}
    raw_desc = intake.get("raw_description") or ""
    image_count = len(task.get("image_hashes") or [])
    view = _build_miniapp_view(task, intake, image_count, raw_desc)

    def _fill(t: Dict[str, Any]) -> Dict[str, Any]:
        if t.get("view_cache") is not None:
            return t["view_cache"]
        t["view_cache"] = view
        return view

    # 写回缓存：锁内读-改-写（评审 #1/#6）；派生缓存回写非内容写入，pass 定稿后
    # 显式放行（评审 #12 口径注明，_ensure_not_frozen 文档同文）
    return _update_task(task_id, _fill)


def _build_miniapp_view(task: Dict[str, Any], intake: Dict[str, Any],
                         image_count: int, raw_desc: str) -> Dict[str, Any]:
    """组装 5 类卡片的 miniapp_view。"""
    level = "E1"
    ui_flags = {
        "show_professional_report_button": True,
        "show_parameter_review_button": True,
        "show_treatment_review_button": False,
        "show_cost_input_button": True,
        "allow_numeric_cost_now": False,
        "show_expert_review_button": True,
    }
    return {
        "version": "2.1.0",
        "task_id": task["task_id"],
        "screen_state": task.get("status", "ANALYZING"),
        "risk_card": {
            "emergency_level": level,
            "is_statutory_grade": False,
            "headline": "现场信息需进一步确认",
            "plain_text": f"已收到 {image_count} 张图片与 {len(raw_desc)} 字描述，请补充几个关键问题。",
            "risk_token": "E1",
        },
        "primary_findings": ["证据不足，等待更多线索。"],
        "immediate_actions": ["请勿靠近裂缝/危岩/陡坡。", "在安全位置补拍全景与坡脚。"],
        "prohibited_actions": ["攀爬、敲击、自行清危。"],
        "next_questions": _default_questions(),
        "missing_information": ["比例尺", "降雨与历史变化", "坡脚受威胁对象详情"],
        "next_actions": [
            {"action_id": "ans_questions", "label": "回答几道关键问题", "kind": "submit_questions", "primary": True},
            {"action_id": "more_photos", "label": "补拍关键照片", "kind": "request_more_photos"},
            {"action_id": "open_professional", "label": "查看专业报告", "kind": "open_professional_report"},
        ],
        "ui_flags": ui_flags,
    }


def _default_questions() -> List[Dict[str, Any]]:
    return [
        {
            "question_id": "is_occurring",
            "question": "是否正在掉石头、流水、滑动？",
            "reason": "用于紧急等级判定。",
            "type": "single_choice",
            "options": [
                {"value": "no", "label": "没有"},
                {"value": "yes_slow", "label": "正在但很慢"},
                {"value": "yes_fast", "label": "快速/大量"},
            ],
            "required": True,
            "affects_modules": ["emergency_screening", "action_plan"],
            "safety_note": "如加速或大量发生，请立即撤离并报警。",
        },
        {
            "question_id": "threaten_people",
            "question": "是否直接威胁人员/通行？",
            "reason": "用于暴露度判定。",
            "type": "yes_no",
            "options": [
                {"value": "yes", "label": "是"},
                {"value": "no", "label": "否"},
            ],
            "required": True,
            "affects_modules": ["exposure", "urgency"],
        },
        {
            "question_id": "recent_change",
            "question": "近期是否有明显变化？",
            "reason": "用于升级条件判定。",
            "type": "single_choice",
            "options": [
                {"value": "none", "label": "没有变化"},
                {"value": "slow", "label": "缓慢变化"},
                {"value": "fast", "label": "近 24h 明显变化"},
            ],
            "required": True,
            "affects_modules": ["emergency_screening"],
        },
        {
            "question_id": "scale_or_people",
            "question": "图中是否有可作为比例尺的物品？",
            "reason": "决定是否能给出尺寸相关结论。",
            "type": "yes_no",
            "options": [{"value": "yes", "label": "是"}, {"value": "no", "label": "否"}],
            "required": False,
            "affects_modules": ["measurement", "cost_mode"],
        },
    ]


@router.post("/analysis-tasks/{task_id}/questions/answer")
async def answer_questions(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """V2.1：用户回答动态追问；保存回答并推断紧急等级（W2① 起不写 status——
    状态仅由 submit/review/PATCH status(仅 CANCELLED) 三个动作改变）。
    W3② write 细分：仅创建者/项目 owner/admin → 否则 403。
    W2⑦ pass 锁：定稿后内容冻结 → 403（_ensure_not_frozen）。"""
    caller = _requester(request)

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="write requires creator/owner/admin")
        _ensure_not_frozen(task_id)
        answers = payload.get("answers") or {}
        if not isinstance(answers, dict) or not answers:
            raise HTTPException(status_code=400, detail="answers must be a non-empty object")
        if len(answers) > 5:
            raise HTTPException(status_code=400, detail="too many answers; max 5")
        task.setdefault("answered_questions", {})[payload.get("round", "r1")] = answers
        # 推断升级
        level = "E1"
        if answers.get("is_occurring") == "yes_fast":
            level = "E3"
        elif answers.get("is_occurring") == "yes_slow":
            level = "E2"
        if answers.get("threaten_people") == "yes" and level == "E1":
            level = "E2"
        if answers.get("recent_change") == "fast" and level in ("E1", "E2"):
            level = "E3"
        task["emergency_level_after_questions"] = level
        # W2①：只写业务数据，不再写 status
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return {
            "task_id": task_id,
            "level_after": level,
            "view": _build_miniapp_view_after_qa(task, level),
        }

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）
    _audit("questions_answer", task_id,
           {"level_after": out["level_after"],
            "answer_keys": list((payload.get("answers") or {}).keys())})
    return out


def _build_miniapp_view_after_qa(task: Dict[str, Any], level: str) -> Dict[str, Any]:
    intake = task.get("intake_split") or {}
    view = _build_miniapp_view(task, intake, len(task.get("image_hashes") or []),
                               intake.get("raw_description") or "")
    view["risk_card"]["emergency_level"] = level
    view["risk_card"]["headline"] = _LEVEL_HEADLINES.get(level, "请进一步确认")
    view["risk_card"]["plain_text"] = _LEVEL_PLAIN.get(level, "")
    return view


_LEVEL_HEADLINES = {
    "E0": "未见明确地灾迹象",
    "E1": "建议常规巡查",
    "E2": "疑似隐患，尽快核查",
    "E3": "明显危险，立即警戒并报告",
    "E4": "即时威胁，立即撤离并封控",
}
_LEVEL_PLAIN = {
    "E0": "继续关注；高风险时升级排查。",
    "E1": "加强巡查，记录现象变化。",
    "E2": "设置警戒，限制车辆人员，组织专业核查。",
    "E3": "限制无关人员进入，立即报告属地，启动专业应急。",
    "E4": "立即撤离受威胁人员，封闭影响区域，按属地预案报告。",
}


@router.get("/analysis-tasks/{task_id}/parameter-review")
async def get_parameter_review(task_id: str) -> Dict[str, Any]:
    task = _read_task(task_id)   # 持任务锁读（评审 #6/#22）
    pr = task.get("parameter_review")
    if pr is not None:
        return pr
    pr = _default_parameter_review(task_id)

    def _fill(t: Dict[str, Any]) -> Dict[str, Any]:
        if t.get("parameter_review") is not None:
            return t["parameter_review"]
        t["parameter_review"] = pr
        return pr

    # 骨架回写：锁内读-改-写（评审 #1/#6）；派生骨架非内容写入，pass 定稿后
    # 显式放行（评审 #12 口径注明，_ensure_not_frozen 文档同文）
    return _update_task(task_id, _fill)


def _default_parameter_review(task_id: str) -> Dict[str, Any]:
    return {
        "version": "2.1.0",
        "task_id": task_id,
        "scale_reference_present": False,
        "modules": [
            {"module_id": "slope_env",       "label": "坡体与环境", "items": [
                {"param_id": "slope_height_m", "label": "坡高 m", "ai_value": None, "confidence": "very_low", "scale_missing": True, "human_status": "needs_field_verification"},
                {"param_id": "slope_angle_deg","label": "坡度°", "ai_value": None, "confidence": "very_low", "scale_missing": True, "human_status": "needs_field_verification"},
            ]},
            {"module_id": "rock_soil",       "label": "岩土体", "items": [
                {"param_id": "rock_mass", "label": "岩组/风化", "ai_value": None, "confidence": "low", "human_status": "unreviewed"},
            ]},
            {"module_id": "structure_joint", "label": "裂隙与结构面", "items": [
                {"param_id": "joint_set", "label": "节理分组", "ai_value": None, "confidence": "low", "human_status": "unreviewed"},
            ]},
            {"module_id": "deformation_falling", "label": "变形与掉块", "items": [
                {"param_id": "fall_history", "label": "落石/崩塌历史", "ai_value": None, "confidence": "low", "human_status": "unreviewed"},
            ]},
            {"module_id": "water_drainage",  "label": "水与排水", "items": [
                {"param_id": "rainfall", "label": "近期降雨", "ai_value": None, "confidence": "low", "human_status": "unreviewed"},
            ]},
            {"module_id": "exposure",        "label": "承灾体", "items": [
                {"param_id": "people_at_risk", "label": "受威胁人员/设施", "ai_value": None, "confidence": "low", "human_status": "unreviewed"},
            ]},
            {"module_id": "protection",      "label": "防护设施", "items": [
                {"param_id": "existing", "label": "已有防护", "ai_value": None, "confidence": "low", "human_status": "unreviewed"},
            ]},
        ],
    }


@router.patch("/analysis-tasks/{task_id}/parameter-review")
async def patch_parameter_review(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """V2.1：人工核对参数逐项回填（内容写入口）。
    W3② write 细分：仅创建者/项目 owner/admin → 否则 403。
    W2⑦ pass 锁：定稿后内容冻结 → 403（_ensure_not_frozen）。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="payload must be object")
    caller = _requester(request)

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="write requires creator/owner/admin")
        _ensure_not_frozen(task_id)
        current = task.get("parameter_review") or _default_parameter_review(task_id)
        updates = payload.get("updates") or []
        if not isinstance(updates, list):
            raise HTTPException(status_code=400, detail="updates must be list")
        if len(updates) > 200:
            raise HTTPException(status_code=400, detail="updates too many; max 200")
        by_id = {(u.get("module_id"), u.get("param_id")): u for u in updates if isinstance(u, dict)}
        for m in current.get("modules", []):
            for it in m.get("items", []):
                key = (m.get("module_id"), it.get("param_id"))
                if key in by_id:
                    u = by_id[key]
                    if "human_value" in u:
                        it["human_value"] = u["human_value"]
                    if u.get("human_status") in ("confirmed", "modified", "unable_to_assess",
                                                "needs_field_verification", "unreviewed"):
                        it["human_status"] = u["human_status"]
                    if "human_note" in u:
                        it["human_note"] = u["human_note"]
        current["scale_reference_present"] = bool(payload.get("scale_reference_present", current.get("scale_reference_present")))
        if "scale_reference_image_id" in payload:
            current["scale_reference_image_id"] = payload["scale_reference_image_id"]
        task["parameter_review"] = current
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return current

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）
    _audit("parameter_review_patch", task_id,
           {"update_count": len(payload.get("updates") or [])})
    return out


@router.get("/analysis-tasks/{task_id}/treatment-options")
async def get_treatment_options(task_id: str) -> Dict[str, Any]:
    task = _read_task(task_id)
    cached = task.get("treatment_options_cache")
    if cached is not None:
        return cached
    opts = [
        {
            "option_id": "TO-AVOID",
            "name": "避让/搬迁",
            "applies_when": ["E3或E4持续未能控制", "承灾体敏感"],
            "excludes_when": ["受威胁对象少或易管控"],
            "main_components": ["人员/设备撤离", "警戒围栏", "搬迁评估"],
            "cost_level": "L4", "recommendation_level": "consider",
            "human_review_status": "pending",
        },
        {
            "option_id": "TO-MITIGATE",
            "name": "应急缓解（清危+被动防护）",
            "applies_when": ["落石频次上升", "承灾体需要短期保护"],
            "excludes_when": ["无比例尺/无现场勘查"],
            "main_components": ["专业清危", "被动防护网", "落石槽"],
            "cost_level": "L3", "recommendation_level": "consider",
            "human_review_status": "pending",
        },
        {
            "option_id": "TO-STRUCTURE",
            "name": "工程治理（待勘查后）",
            "applies_when": ["E2及以上", "原因与发展趋势已初步判断"],
            "excludes_when": ["未经勘查", "缺乏稳定系数与材料参数"],
            "main_components": ["抗滑桩/锚固（依勘查）", "截排水", "监测"],
            "cost_level": "L5", "recommendation_level": "info",
            "human_review_status": "pending",
        },
    ]
    out = {"task_id": task_id, "options": opts, "max_primary": 3}

    def _fill(t: Dict[str, Any]) -> Dict[str, Any]:
        if t.get("treatment_options_cache") is not None:
            return t["treatment_options_cache"]
        t["treatment_options_cache"] = out
        return out

    # 写回缓存：锁内读-改-写（评审 #1/#6）；派生缓存回写非内容写入，pass 定稿后
    # 显式放行（评审 #12 口径注明，_ensure_not_frozen 文档同文）
    return _update_task(task_id, _fill)


@router.post("/analysis-tasks/{task_id}/cost-readiness")
async def post_cost_readiness(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """V2.1：渐进式造价就绪度评估。
    W2①：只写业务数据，不再写 status；L2 仅作 submit 目标态判定输入（决策 #44）。
    W3② write 细分：仅创建者/项目 owner/admin → 否则 403。
    W2⑦ pass 锁：定稿后内容冻结 → 403（_ensure_not_frozen）。"""
    caller = _requester(request)

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="write requires creator/owner/admin")
        _ensure_not_frozen(task_id)
        required = ["region", "price_base_date", "quantity_basis", "treatment_options", "scale_reference", "parameters_confirmed"]
        satisfied = payload.get("satisfied_fields") or []
        missing = [f for f in required if f not in satisfied]
        score = len(satisfied) / len(required)
        if score < 1 / 3:
            level = "L0"
        elif score < 2 / 3:
            level = "L1"
        else:
            level = "L2"
        next_steps = [f for f in required if f not in satisfied]
        out = {
            "version": "2.1.0",
            "task_id": task_id,
            "ready": level == "L2",
            "level": level,
            "required_fields": required,
            "satisfied_fields": satisfied,
            "missing_fields": missing,
            "data_completeness_score": round(score, 3),
            "next_required_to_level_up": next_steps,
            "estimated_added_cost_to_level_up": None,
        }
        task["cost_readiness"] = out
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return out

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）
    _audit("cost_readiness", task_id, {"level": out["level"], "score": out["data_completeness_score"]})
    return out


@router.post("/analysis-tasks/{task_id}/cost-estimate")
async def post_cost_estimate(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """V2.1：调用 cost_engine 完成三模式计算。
    W3② write 细分：仅创建者/项目 owner/admin → 否则 403。
    W2⑦ pass 锁：定稿后内容冻结 → 403（_ensure_not_frozen）。"""
    caller = _requester(request)
    mode = payload.get("mode") or "no_price"

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="write requires creator/owner/admin")
        _ensure_not_frozen(task_id)
        if mode not in ("no_price", "parametric", "quota_based"):
            raise HTTPException(status_code=400, detail="invalid mode")
        items = payload.get("items") or []
        out = _ce.build_cost_estimate(
            mode=mode,
            items=items,
            can_numeric_total=bool(payload.get("can_numeric_total", False)),
            currency=payload.get("currency"),
            price_base_date=payload.get("price_base_date"),
            region=payload.get("region"),
            quota_source=payload.get("quota_source"),
            price_source=payload.get("price_source"),
            quantity_basis=payload.get("quantity_basis"),
            accuracy_note=payload.get("accuracy_note"),
        )
        task["cost_estimate"] = out
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return out

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）
    _audit("cost_estimate", task_id, {"mode": mode, "can_numeric_total": out["can_numeric_total"]})
    return out


@router.patch("/analysis-tasks/{task_id}/status")
async def update_task_status(task_id: str, request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """W2③/决策 #43【补缺 #R1/#R8】：状态推进端点收窄为仅接受 {status:'CANCELLED'}
    （等价 cancel，兼容旧调用方）。取值分流（方案 7.2）：非白名单词 → 400（参数非法）；
    白名单内非 CANCELLED 的合法值 → 403（封死客户端伪造 COMPLETED 绕过产出链与
    复核闸门）。服务端状态推进一律不走本端点，经 submit/review 写入（_write_task 钩子）。
    CANCELLED 触发者=创建者（write）或 owner/admin（manage），仅非终态可取消
    （方案 4.2/7.2）。

    错误序（评审 #5/#23 鉴权前置修正）：401→404→400（非法值）→403（仅 CANCELLED
    闸门）→403（权限）→409（终态）。认证前置——原「取值先于身份」会让无令牌调用方
    凭返回码分辨「值非法/非 CANCELLED」，信息面越出 401；取值校验仍先于授权
    （已认证非 owner 发非法值报 400 而非 403，参数错误与身份错误不混报，
    test_w2_boundaries PATCH 错误序用例同口径）。
    """
    caller = _requester(request)   # 401 前置（评审 #5/#23）

    def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
        new_status = (payload or {}).get("status") if isinstance(payload, dict) else None
        if not _validate_status(new_status):
            raise HTTPException(status_code=400, detail="invalid status")
        if new_status != "CANCELLED":
            raise HTTPException(status_code=403, detail="only CANCELLED is writable via PATCH status")
        # 创建者（write）/owner/admin（manage）可取消；W2 两者判定同源（记录 owner_uid）
        if not _write_ok(task, caller):
            raise HTTPException(status_code=403, detail="cancel requires creator/owner/admin")
        if task.get("status") in ("COMPLETED", "CANCELLED"):
            raise HTTPException(status_code=409, detail="task already in terminal state")
        task["status"] = "CANCELLED"
        task["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        return {"task_id": task_id, "status": "CANCELLED"}

    out = _update_task(task_id, _mut)   # 锁内读-改-写（评审 #1）；404 在 _read_task 短路
    _audit("status_update", task_id, {"status": "CANCELLED"})
    return out


# =====================================================================
# Stage 6 双入口装配：/api/v3 交互式输出与人机协同路由
# app.py（生产入口）动态加载本模块后调用 mount_stage6(app)；
# 测试入口可直接 app.include_router 或复用本装配。
# =====================================================================
def mount_stage6(app: FastAPI) -> None:
    """装配 /api/v3 路由：鉴权/任务/记录/重算回调全部桥接真实实现。"""
    import importlib.util as _iu
    import sys as _sys

    _s6_path = str(_ROOT / "13_backend" / "v3_stage6_routes.py")
    _s6_spec = _iu.spec_from_file_location("v3_stage6_routes", _s6_path)
    s6 = _iu.module_from_spec(_s6_spec)
    _sys.modules["v3_stage6_routes"] = s6
    _s6_spec.loader.exec_module(s6)

    def _v3_auth(request: Request) -> Dict[str, Any]:
        return _requester(request)   # 复用 Bearer 身份解析唯一入口（401 前置）

    def _v3_get_task(task_id: str, user: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            _pa.require_task_access(task_id, user, "read")
            task = _read_task(task_id)
        except HTTPException:
            return None
        except Exception:
            return None
        if not task:
            return None
        data = dict(task)
        data["status"] = task.get("status") or ""
        try:
            am = _auth_module()
            has_pass = bool(am.has_pass_review(task_id))
        except Exception:
            has_pass = False
        data["is_locked"] = bool(
            has_pass
            or task.get("finalized")
            or str(task.get("status") or "").lower() == "locked"
        )
        ext = task.get("stage_extensions")
        data["ai_initial_snapshot"] = ext.get("ai_initial_snapshot") if isinstance(ext, dict) else None
        data["stage_extensions"] = ext if isinstance(ext, dict) else {}
        return data

    def _v3_get_record(record_id: str, user: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        # 记录挂载于任务（record 即 task.record 覆盖层），record_id == task_id
        return _v3_get_task(record_id, user)

    def _v3_update_record(record_id: str, patch: Dict[str, Any], user: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        # 安全落盘到任务扩展 JSON 字段 stage_extensions（不破坏既有表结构/字段契约）
        state: Dict[str, Any] = {"ok": False}

        def _mut(task: Dict[str, Any]) -> Dict[str, Any]:
            if not _write_ok(task, user):
                raise HTTPException(status_code=403, detail="无权修改该任务的复核数据")
            ext = task.get("stage_extensions")
            if not isinstance(ext, dict):
                ext = {}
                task["stage_extensions"] = ext
            ext.update(patch)
            state["ok"] = True
            return {"task_id": record_id}

        try:
            _update_task(record_id, _mut)
        except HTTPException:
            raise
        except Exception:
            return None
        return patch if state.get("ok") else None

    def _v3_cost_recalc(hazard_type: str, urgency: str,
                        field_params: Dict[str, Any],
                        base_cost: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        # 优先桥接 cost_engine.parametric_estimate（现场 items 明细时零幻觉确定性估算）；
        # items 缺失/异常时返回 None → 路由层回退内置确定性区间估算器（三档纪律不破）。
        try:
            ce = _cost_engine_module()
            items = field_params.get("items")
            if not items or not isinstance(items, list):
                return None
            totals = ce.parametric_estimate(items)
            low = round(float(totals.get("low_total") or 0), 1)
            base = round(float(totals.get("base_total") or 0), 1)
            high = round(float(totals.get("high_total") or 0), 1)
            return {
                "mode": "parametric",
                "cost_readiness_level": "parametric_items",
                "plans": {
                    "A": {"label": "A档 · 应急排险与临时防护", "min_wan": max(1.0, low), "max_wan": max(2.0, base)},
                    "B": {"label": "B档 · 常规推荐工程治理", "min_wan": max(3.0, base), "max_wan": max(6.0, high)},
                    "C": {"label": "C档 · 永久高标综合根治", "min_wan": max(8.0, high * 1.5), "max_wan": max(15.0, high * 2.5)},
                },
                "recommended_range_text": f"{base}~{high} 万元",
            }
        except Exception:
            return None

    app.include_router(s6.create_stage6_router(
        auth_dep=_v3_auth,
        get_task_fn=_v3_get_task,
        get_record_fn=_v3_get_record,
        update_record_fn=_v3_update_record,
        cost_recalc_fn=_v3_cost_recalc,
    ))


def _cost_engine_module():
    """延迟加载 cost_engine（与 analyze_pipeline 同一加载来源）。"""
    import importlib.util as _iu
    spec = _iu.spec_from_file_location("core_cost_engine", str(_ROOT / "03_core" / "cost_engine.py"))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
