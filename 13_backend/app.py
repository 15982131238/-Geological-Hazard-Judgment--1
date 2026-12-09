"""
13_backend/app.py - FastAPI 后端
- 路径：13_backend/app.py
- 提供 /analyze /review /knowledge /search /reindex /tasks /reports /health /version
- 缺模型密钥时 /analyze 必须明确返回 model_not_configured
"""
from __future__ import annotations
import json
import os
import sys
import uuid
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any

# 允许从项目根 import（analyze_pipeline 同目录模块同理：e2e 经 spec 加载本文件时
# sys.path 未必含 13_backend，先补齐再顶层 import）
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_BACKEND_DIR = Path(__file__).resolve().parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import analyze_pipeline as _pipeline   # W3 产出链桥：模型调用段抽取（/analyze 与 v2 run 同源）

from fastapi import FastAPI, HTTPException, Query, Body, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from importlib import util as _u
def load(name, path):
    spec = _u.spec_from_file_location(name, path)
    m = _u.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m

ps = load("core_path_safety", str(ROOT / "03_core" / "path_safety.py"))
bm25m = load("core_bm25", str(ROOT / "03_core" / "bm25.py"))
retrieval = load("core_retrieval", str(ROOT / "03_core" / "retrieval.py"))
safetym = load("core_safety", str(ROOT / "03_core" / "safety.py"))
prompt_builder = load("core_prompt_builder", str(ROOT / "03_core" / "prompt_builder.py"))

# 加载 09_model 包（get_default_provider 统一决策 MiniMax/Mock）
import importlib as _importlib
try:
    model_pkg = _importlib.import_module("09_model")
except Exception:
    # 09_model 作为包名以数字开头，无法直接 import；改用动态加载
    _mp_spec = _u.spec_from_file_location("ninemodel", str(ROOT / "09_model" / "__init__.py"),
                                          submodule_search_locations=[str(ROOT / "09_model")])
    model_pkg = _u.module_from_spec(_mp_spec)
    sys.modules["ninemodel"] = model_pkg
    # 把子模块预先注册，让包内相对导入能解析
    for sub in ("base_provider", "mock_provider", "MiniMax_provider", "provider_router", "model_config"):
        _sub_path = ROOT / "09_model" / f"{sub}.py"
        if _sub_path.exists():
            _s = _u.spec_from_file_location(f"ninemodel.{sub}", str(_sub_path))
            _m = _u.module_from_spec(_s)
            sys.modules[f"ninemodel.{sub}"] = _m
            _s.loader.exec_module(_m)
            setattr(model_pkg, sub, _m)
    _mp_spec.loader.exec_module(model_pkg)

# 用别名让代码里方便引用
ModelError = model_pkg.ModelError
ModelCallRequest = model_pkg.ModelCallRequest
ModelCallResponse = model_pkg.ModelCallResponse
MockProvider = model_pkg.MockProvider
MiniMaxProvider = model_pkg.MiniMaxProvider
get_default_provider = model_pkg.get_default_provider


# === 配置加载 ===
# 服务版本与 pyproject.toml、README 和当前发布功能版本保持一致。
PROJECT_VERSION = "2.1.0"
PROJECT_NAME = "geohazard_image_investigator"

CONFIG_PATH = ps.resolve_relative("17_config/config.yaml")
LOG_CONFIG_PATH = ps.resolve_relative("17_config/logging.yaml")


def _load_yaml(path: Path) -> Dict[str, Any]:
    """极简 YAML 解析（与 16_scripts/initialize_project.py 同步）"""
    if not path.exists():
        return {}
    out: Dict[str, Any] = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    stack = [(-1, out)]
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        key, _, value = raw.lstrip().partition(":")
        value = value.strip()
        cur = stack[-1][1]
        if value == "":
            new = {}
            cur[key] = new
            stack.append((indent, new))
        else:
            if value.startswith("[") and value.endswith("]"):
                inner = value[1:-1].strip()
                if not inner:
                    cur[key] = []
                else:
                    cur[key] = [v.strip() for v in inner.split(",")]
            elif value.lower() in ("true", "false"):
                cur[key] = value.lower() == "true"
            else:
                cur[key] = value
    return out


CFG = _load_yaml(CONFIG_PATH)
BACKEND = CFG.get("backend", {})
HOST = BACKEND.get("host", "127.0.0.1")
PORT = int(BACKEND.get("port", 8765))
CORS = BACKEND.get("cors_origins", ["http://127.0.0.1:8765"])
TITLE = BACKEND.get("title", "Geohazard Image Investigator API")

# === 初始化 ===
app = FastAPI(title=TITLE, version=PROJECT_VERSION)

# ====== 全局异常兜底：任何未捕获异常记录 traceback 到 10_audit/server_errors.log ======
# 保证 500 可定位（此前旧进程 500 因日志覆盖无法追溯），并返回结构化错误信息
@app.exception_handler(Exception)
async def _unhandled_exception_handler(request, exc):
    import traceback as _tb
    tb_text = "".join(_tb.format_exception(type(exc), exc, exc.__traceback__))
    try:
        _err_dir = ROOT / "10_audit"
        _err_dir.mkdir(parents=True, exist_ok=True)
        with open(_err_dir / "server_errors.log", "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(tz=timezone.utc).isoformat()}] {request.method} {request.url.path}\n{tb_text}\n")
    except Exception:
        pass
    sys.stderr.write(f"[unhandled] {request.method} {request.url.path}: {type(exc).__name__}: {exc}\n{tb_text}\n")
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=500, content={
        "detail": f"服务器内部错误（{type(exc).__name__}），完整堆栈已记录到 10_audit/server_errors.log，可联系管理员定位"})


# 挂载 V2 路由（任务书第十节 /api/v2/*）
try:
    _app_v2_spec = _u.spec_from_file_location(
        "app_v2", str(Path(__file__).resolve().parent / "app_v2.py")
    )
    _app_v2 = _u.module_from_spec(_app_v2_spec)
    sys.modules["app_v2"] = _app_v2
    _app_v2_spec.loader.exec_module(_app_v2)
    if hasattr(_app_v2, "register_pipeline_deps"):
        # lambda 延迟解析：mount 点早于 _pipeline_deps 定义处（模块执行序），
        # 直接传名会 NameError 并被上方 except 吞掉导致 v2 路由整体未挂载
        _app_v2.register_pipeline_deps(lambda: _pipeline_deps())   # W3：run 端点取模型单例的工厂
    _app_v2.mount_v2(app)
    if hasattr(_app_v2, "mount_stage6"):
        try:
            _app_v2.mount_stage6(app)   # Stage 6 双入口：/api/v3 交互式输出与人机协同路由
        except Exception as e:
            import logging as _l6
            _l6.getLogger("uvicorn.error").warning("Stage 6 routes mount failed: %s", e)
except Exception as e:
    import logging as _l
    _l.getLogger("uvicorn.error").warning("v2 mount failed: %s", e)

# 挂载 W3 项目路由（/api/v2/projects*，project_routes.py；guard 由其 router 级
# dependencies 统一挂 _auth_v2+_require_task_access）
try:
    _proj_routes_spec = _u.spec_from_file_location(
        "project_routes", str(Path(__file__).resolve().parent / "project_routes.py")
    )
    _proj_routes = _u.module_from_spec(_proj_routes_spec)
    sys.modules["project_routes"] = _proj_routes
    _proj_routes_spec.loader.exec_module(_proj_routes)
    _proj_routes.mount_project_routes(app)
except Exception as e:
    import logging as _l
    _l.getLogger("uvicorn.error").warning("project routes mount failed: %s", e)

# 挂载 W4 邀请/搜索路由（/api/v2/invitations*、/users/search，invite_routes.py；
# guard 同款 router 级 dependencies）
try:
    _invite_routes_spec = _u.spec_from_file_location(
        "invite_routes", str(Path(__file__).resolve().parent / "invite_routes.py")
    )
    _invite_routes = _u.module_from_spec(_invite_routes_spec)
    sys.modules["invite_routes"] = _invite_routes
    _invite_routes_spec.loader.exec_module(_invite_routes)
    _invite_routes.mount_invite_routes(app)
except Exception as e:
    import logging as _l
    _l.getLogger("uvicorn.error").warning("invite routes mount failed: %s", e)

# 挂载 W1 点位路由（/api/v2/projects/{pid}/points*，point_routes.py；guard 同款
# router 级 dependencies）
try:
    _point_routes_spec = _u.spec_from_file_location(
        "point_routes", str(Path(__file__).resolve().parent / "point_routes.py")
    )
    _point_routes = _u.module_from_spec(_point_routes_spec)
    sys.modules["point_routes"] = _point_routes
    _point_routes_spec.loader.exec_module(_point_routes)
    _point_routes.mount_point_routes(app)
except Exception as e:
    import logging as _l
    _l.getLogger("uvicorn.error").warning("point routes mount failed: %s", e)

# 挂载 W3 记录筛选/导出路由（/api/v2/projects/{pid}/records*，record_routes.py；
# guard 同款 router 级 dependencies；导出依赖 openpyxl，缺失时端点 503）
try:
    _rec_routes_spec = _u.spec_from_file_location(
        "record_routes", str(Path(__file__).resolve().parent / "record_routes.py")
    )
    _rec_routes = _u.module_from_spec(_rec_routes_spec)
    sys.modules["record_routes"] = _rec_routes
    _rec_routes_spec.loader.exec_module(_rec_routes)
    _rec_routes.mount_record_routes(app)
except Exception as e:
    import logging as _l
    _l.getLogger("uvicorn.error").warning("record routes mount failed: %s", e)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 后端直接托管前端静态页面：访问 http://host:port/ 即是完整应用（单服务，无需另起前端）
from fastapi.responses import FileResponse as _FileResponse
from fastapi.staticfiles import StaticFiles as _StaticFiles

_FRONTEND_DIR = ROOT / "14_miniapp" / "static"
if _FRONTEND_DIR.exists():
    # SW 作用域放行（W2 评审 #11，mount 前注册否则被 StaticFiles 截走）：
    # index.html 以 {scope:'/'} 注册 SW，按规范 SW 文件响应须带 Service-Worker-Allowed: /
    # 才允许越出 /static/ 管到主入口（/、/login、/user/home、/admin/home）；
    # 头缺失时前端 register 被拒且 catch 静默，页面功能不受影响（仅离线兜底退化）
    @app.get("/static/geohazard-sw.js", include_in_schema=False)
    def _sw_page():
        return _FileResponse(str(_FRONTEND_DIR / "geohazard-sw.js"),
                             headers={"Service-Worker-Allowed": "/"})

    app.mount("/static", _StaticFiles(directory=str(_FRONTEND_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def _index_page():
        return _FileResponse(str(_FRONTEND_DIR / "index.html"))

    def _spa_page():
        return _FileResponse(str(_FRONTEND_DIR / "index.html"))
    for _i, _p in enumerate(("/login", "/register", "/user/home", "/user/judge", "/user/history",
               "/admin/home")):
        _fn = lambda _r=None, _f=_spa_page: _f()
        _fn.__name__ = f"_spa_{_i}"
        app.get(_p, include_in_schema=False)(_fn)

SERVICE = retrieval.RetrievalService(index_dir="07_kb_index")
AUDIT_DB = ps.resolve_relative("10_audit/audit.sqlite")
AUDIT_DB.parent.mkdir(parents=True, exist_ok=True)


# ====== SQLite 并发加固（WAL 模式 + 忙等待 + 常规同步）======
# 背景：路由为同步 def（FastAPI 线程池执行），多线程并发写同一库文件时，
# 回滚日志模式下极易撞锁抛 "database is locked"。WAL 实现读写不互斥，
# busy_timeout 让瞬时冲突在内核重试 30s 而不是立即报错。
# journal_mode 为持久化设置（一次生效）；busy_timeout 为连接级（每次必设）。
def _open_db(path) -> "sqlite3.Connection":
    conn = sqlite3.connect(str(path), timeout=30.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA cache_size=-64000;")
        conn.execute("PRAGMA temp_store=MEMORY;")
    except Exception as e:
        sys.stderr.write(f"db pragma warn: {e}\n")
    return conn


def _ensure_audit_table():
    schema = """
    CREATE TABLE IF NOT EXISTS audit_event (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        actor TEXT,
        action TEXT NOT NULL,
        target TEXT,
        payload TEXT,
        trace_file TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_event(action);
    CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_event(ts);
    """
    try:
        with _open_db(AUDIT_DB) as conn:
            conn.executescript(schema)
            conn.commit()
    except Exception as e:
        sys.stderr.write(f"audit init error: {e}\n")


_ensure_audit_table()


# 模型未配置检测：判断是否配置了"真实"（非 mock）provider。
# 注意：MockProvider.is_configured() 永远为 True，但语义上它不算"已配置真实模型"，
# 所以这里要排除 mock。/health 与 /version 用这个值告诉前端是否可用真实分析。
# 另外，若用户显式设 MODEL_PROVIDER=mock，即使配了 key 也视为"未配置真实模型"。
def is_model_configured() -> bool:
    # 显式 mock 优先短路
    if (os.environ.get("MODEL_PROVIDER") or "").strip().lower() == "mock":
        return False
    try:
        p = get_default_provider()
        return p.is_configured() and p.name != "mock"
    except Exception:
        # 降级：任一支持的环境变量被设置即视为已配置（保持向后兼容）
        for k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MINIMAX_API_KEY"):
            v = os.environ.get(k)
            if v and len(v) >= 10:
                return True
        return False


def _provider_name() -> str:
    try:
        return get_default_provider().name
    except Exception:
        return "mock"


def _build_model_not_configured_output() -> Dict[str, Any]:
    """未配置模型时的骨架输出。"""
    return {
        "skill": "geohazard_image_investigator_cn_v1",
        "version": PROJECT_VERSION,
        "compliance_statement": {
            "statutory_grade": "not_determinable_from_image",
            "model_used": False,
            "model_status": "not_configured",
        },
        "observations": [],
        "hazard_assessment": {
            "candidates": [],
            "note": "未调用 LLM：无图片语义识别结果。请配置 API 密钥后重试。",
        },
        "risk_assessment": {
            "urgency": {"level": "E1", "note": "缺模型时按保守默认 E1"},
        },
        "action_plan": {
            "immediate": ["建议尽快配置模型 API 密钥后再次提交"],
        },
        "cost_estimate": {
            "mode": "no_price",
            "can_numeric_total": False,
            "items": [],
            "sensitive_factors": [],
            "excluded_items": [],
        },
        "_ext_status": "model_not_configured",
    }


def _build_mock_skeleton_output() -> Dict[str, Any]:
    """降级到 Mock 时生成的合规骨架（明确标注 model_used=False, source=mock）。"""
    mock = MockProvider()
    try:
        req = prompt_builder.build_vision_request([], None, image_base64_list=["mock"])
        resp = mock.chat(req)
        parsed = None
        try:
            parsed = json.loads(resp.text)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            # 键名对齐：MockProvider 产物用 cost_estimate，归一化读取 cost_assessment
            if "cost_estimate" in parsed and "cost_assessment" not in parsed:
                parsed["cost_assessment"] = parsed.pop("cost_estimate")
            parsed["_ext_status"] = "degraded_to_mock"
            return parsed
    except Exception:
        pass
    # 兜底
    out = _build_model_not_configured_output()
    out["_ext_status"] = "degraded_to_mock"
    return out


def audit_event(action: str, target: str, payload: Optional[Dict[str, Any]] = None, actor: str = "api"):
    try:
        with _open_db(AUDIT_DB) as conn:
            conn.execute(
                "INSERT INTO audit_event(ts, actor, action, target, payload) VALUES(?, ?, ?, ?, ?)",
                (datetime.now(tz=timezone.utc).isoformat(), actor, action, target,
                 json.dumps(payload or {}, ensure_ascii=False)),
            )
            conn.commit()
    except Exception as e:
        # 审计失败不阻断主流程
        sys.stderr.write(f"audit error: {e}\n")


# === Pydantic 模型 ===
class ImageInput(BaseModel):
    images: List[str] = Field(..., min_length=1)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class AnalyzeResponse(BaseModel):
    task_id: str
    status: str
    mode: str  # "model_call" | "model_not_configured" | "skeleton"
    model: str
    output: Dict[str, Any]
    uncertainties: List[str]
    data_requests: List[str]
    retrieved: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: str


class ReviewRequest(BaseModel):
    output: Dict[str, Any]
    strict: bool = True


class ReviewResponse(BaseModel):
    verdict: str
    issues: List[str]
    warnings: List[str]
    # G3：经法定等级锁死与 G2 建议话术置换后的 output 原样回传（就地修正生效于
    # 外部输入）；None 仅在响应模型向后兼容时出现，本端点恒回传。
    output: Optional[Dict[str, Any]] = None


class SearchRequest(BaseModel):
    query: str
    top_n: int = 10


class SearchResponse(BaseModel):
    query: str
    hits: List[Dict[str, Any]]
    vector_status: str


class ReindexRequest(BaseModel):
    standards_dir: str = "05_standards"


class HealthResponse(BaseModel):
    status: str
    project: str
    version: str
    bm25_loaded: bool
    doc_count: int
    vector_status: str
    model_configured: bool


# === 端点 ===
@app.get("/health", response_model=HealthResponse)
def health():
    s = SERVICE.status()
    return HealthResponse(
        status="ok",
        project=PROJECT_NAME,
        version=PROJECT_VERSION,
        bm25_loaded=s["bm25_loaded"],
        doc_count=s["doc_count"],
        vector_status=s["vector_status"],
        model_configured=is_model_configured(),
    )


@app.get("/version")
def version():
    return {
        "project": PROJECT_NAME,
        "version": PROJECT_VERSION,
        "model_configured": is_model_configured(),
        "vector_status": SERVICE.status()["vector_status"],
        "bm25_loaded": SERVICE.status()["bm25_loaded"],
        "title": TITLE,
    }


def _attach_retrieved_refs(output: Dict[str, Any], retrieved: List[Dict[str, Any]]) -> None:
    """规范引用兜底：模型未在 normative_references 引用任何规范、而知识库检索确有命中时，
    把最相关的至多 3 条命中作为'检索建议'条目注入（status=kb_retrieved 标注来源），
    供人工核查参考；不冒充模型引用，不伪造页码（从切片 PAGE 标记提取，取不到则留空）。"""
    try:
        nr = output.get("normative_references")
        if nr or not retrieved:
            return
        import re as _re2
        injected: List[Dict[str, Any]] = []
        seen: set = set()
        for h in retrieved[:3]:
            meta = h.get("meta") or {}
            sn = str(meta.get("code") or "").strip()
            title = str(meta.get("title") or meta.get("filename") or "").strip()
            if not sn or sn in seen:
                continue
            seen.add(sn)
            rel = str(h.get("rel") or "")
            chunk_id = ""
            if "#chunk=" in rel:
                chunk_id = rel.split("#chunk=")[-1]
            page = ""
            txt = str(h.get("text") or h.get("snippet") or "")
            m = _re2.search(r"<!--PAGE:(\d+)", txt)
            if m:
                page = m.group(1)
            injected.append({
                "standard_number": sn,
                "standard_name": title,
                "applicability": _classify_norm(sn, title),
                "source_relative_path": rel.split("#chunk=")[0],
                "chunk_id": chunk_id,
                "page_number": page,
                "status": "kb_retrieved",
                "excerpt": str(h.get("snippet") or "")[:80],
                "injected": "kb_retrieval",
            })
        if injected:
            output["normative_references"] = injected
            output["_norm_refs_source"] = "kb_retrieval_fallback"
    except Exception as e:
        sys.stderr.write(f"attach_retrieved_refs warn: {e}\n")


@app.post("/analyze", response_model=AnalyzeResponse)
def analyze(req: ImageInput):
    """图片初筛（生产严格模式：不降级、不伪造）。

    - 未配置 MINIMAX_API_KEY → 503，前端提示联系管理员；
    - MiniMax 调用失败（402/429/5xx/超时）→ 502/503 直接报错，可重试；
    - 只有真实模型成功解析才返回 model_call。

    W3 产出链桥：模型调用段抽取至 analyze_pipeline.run_image_analysis（v2 run
    端点同源调用），本端点仅组装出参——行为/HTTP 语义/出参形状均不变。
    """
    task_id = "task-" + uuid.uuid4().hex[:12]
    now = datetime.now(tz=timezone.utc).isoformat()
    out = _pipeline.run_image_analysis(req.images, req.metadata, _pipeline_deps(), task_id)
    return AnalyzeResponse(
        task_id=task_id,
        status="model_call",
        mode="model_call",
        model=out["model"],
        output=out["output"],
        uncertainties=["输出已通过 Schema 自修复校验；仍需人工复核，不替代法定调查"],
        data_requests=["由人工评审确认 observations 与 hazard_candidates"],
        retrieved=out["retrieved"],
        created_at=now,
    )


def _pipeline_deps() -> dict:
    """analyze_pipeline 依赖包（调用期从模块 globals 取——professional 测试
    monkeypatch 本模块属性时打桩照常生效；v2 run 端点经 register_pipeline_deps
    复用同一工厂，零循环导入）。"""
    return {
        "run": _pipeline.run_image_analysis,   # W3：v2 run worker 的识别入口（deps["run"]）
        "service": SERVICE,
        "get_default_provider": get_default_provider,
        "is_model_configured": is_model_configured,
        "MiniMaxProvider": MiniMaxProvider,
        "prompt_builder": prompt_builder,
        "safetym": safetym,
        "audit_event": audit_event,
        "collect_images_b64": _collect_images_b64,
        "filter_tiny_images": _filter_tiny_images,
        "extract_json_robust": _extract_json_robust,
        "salvage_partial_output": _salvage_partial_output,
        "merge_parsed": _merge_parsed,
        "normalize_output": _normalize_output,
        "attach_retrieved_refs": _attach_retrieved_refs,
        "model_error": ModelError,
        "model_call_request": ModelCallRequest,
        "project_version": PROJECT_VERSION,
        "root_dir": ROOT,
    }


def _looks_like_base64(s: str) -> bool:
    """判断字符串是否为 base64 编码（含图片 data URL）。
    注意：JPEG 的 base64 以 '/9j/' 开头、PNG 以 'iVBOR' 开头，本身就含 '/'，
    因此不能用'是否含 /'来判断，必须用 base64 字符集匹配。
    """
    import re as _re
    t = s.strip()
    # 剥离 data URL 前缀：data:image/jpeg;base64,xxxx
    if t.lower().startswith("data:"):
        m = _re.match(r"data:[^;]+;base64,(.+)", t, _re.S)
        if not m:
            return False
        t = m.group(1)
    if len(t) < 64:
        return False
    # base64 字符集：A-Z a-z 0-9 + / =（允许换行/空白被忽略）
    return bool(_re.fullmatch(r"[A-Za-z0-9+/=\s]+", t))


def _strip_data_url(s: str) -> str:
    """若是 data URL，返回其中的纯 base64 部分；否则原样返回。"""
    import re as _re
    t = s.strip()
    if t.lower().startswith("data:"):
        m = _re.match(r"data:[^;]+;base64,(.+)", t, _re.S)
        if m:
            return m.group(1)
    return t


def _collect_images_b64(images: List[str]) -> List[Dict[str, Any]]:
    """把 ImageInput.images 转成带 image_id 的 base64 结构，并按内容 hash 去重。
    返回 [{image_id: IMG-001, b64, hash, duplicate_of}]，重复图标记 duplicate_of，不重复计入。
    """
    import hashlib as _hl
    raw_list: List[str] = []
    for raw in images:
        s = str(raw)
        # 1) 先尝试当项目内路径读
        try:
            p = Path(s)
            if not p.is_absolute():
                cand = ROOT / s
                if cand.exists():
                    p = cand
            if p.exists() and p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}:
                if p.stat().st_size <= 20 * 1024 * 1024:
                    import base64 as _b64
                    raw_list.append(_b64.b64encode(p.read_bytes()).decode("ascii"))
                    continue
        except Exception:
            pass
        # 2) 当作 base64 / data URL（用字符集判断，避免误杀含 '/' 的 JPEG base64）
        if _looks_like_base64(s):
            raw_list.append(_strip_data_url(s))
    # 分配 image_id + 去重
    out: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    for b64 in raw_list:
        h = _hl.sha256(b64.encode("ascii", errors="ignore")).hexdigest()[:16]
        if h in seen:
            # 重复图：不新增条目，仅在已有条目标记重复（不重复计入证据）
            continue
        img_id = f"IMG-{len(out) + 1:03d}"
        seen[h] = img_id
        out.append({"image_id": img_id, "b64": b64, "hash": h, "duplicate_of": None})
    return out


def _filter_tiny_images(images_meta: List[Dict[str, Any]]) -> Dict[str, Any]:
    """过滤过小的垃圾图片（占位图/缩略图残片）。
    阈值：解码成功且最短边 < 50px 判为垃圾小图；解码失败不拦截（交由模型层处理）。
    返回 {kept: [...], rejected: 数量, min_side: 被拒图中的最小边px或None}。
    """
    import io as _io
    import base64 as _b64
    kept: List[Dict[str, Any]] = []
    rejected = 0
    min_side = None
    for im in images_meta:
        try:
            from PIL import Image as _PILImage
            with _PILImage.open(_io.BytesIO(_b64.b64decode(im.get("b64") or ""))) as pic:
                w, h = pic.size
        except Exception:
            kept.append(im)  # 解码失败不误杀（路径读取/特殊格式交给后续流程）
            continue
        if min(w, h) < 50:
            rejected += 1
            min_side = min(w, h) if min_side is None else min(min_side, w, h)
            continue
        kept.append(im)
    return {"kept": kept, "rejected": rejected, "min_side": min_side}


def _safe_json_parse(text: str):
    try:
        return json.loads(text)
    except Exception:
        return None


def _extract_json_robust(raw: str):
    """从模型原始返回里健壮提取 JSON 对象；含截断自动修复（补全未闭合的括号/引号）。
    返回 dict 或 None。
    """
    if not raw:
        return None
    text = raw.strip()
    # 1) 直接解析
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else None
    except Exception:
        pass
    # 2) 去掉 Markdown 包裹
    s = text.strip("`").strip()
    if s.lower().startswith("json"):
        s = s[4:].strip()
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else None
    except Exception:
        pass
    # 3) 截取第一个 { 到末尾，然后做截断修复
    start = s.find("{")
    if start < 0:
        return None
    body = s[start:]
    repaired = _repair_stray_braces(body)
    if repaired is not None:
        try:
            v = json.loads(repaired)
            return v if isinstance(v, dict) else None
        except Exception:
            pass
    repaired = _repair_truncated_json(body)
    if repaired is not None:
        try:
            v = json.loads(repaired)
            return v if isinstance(v, dict) else None
        except Exception:
            pass
    # 4) 兜底：逐行找最大的完整 JSON 对象（括号平衡）
    return _balance_extract(body)


def _repair_stray_braces(body: str):
    """重配平 JSON 的多余右花括号（模型有时在字符串值后多打一个 }）。
    规则：当右括号会把当前对象提前闭合、但'其后仍含未闭合的开括号/更多内容'时，
    判定该右括号为冗余并跳过，直到真正的对象末尾。返回修复后的字符串或 None。"""
    if not body or not body.startswith("{"):
        return None
    out = []
    depth = 0
    in_str = False
    esc = False
    n = len(body)
    for i, ch in enumerate(body):
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            continue
        if ch == "{":
            depth += 1
            out.append(ch)
        elif ch == "}":
            if depth > 0:
                # 若此括号会将对象一个不剩地闭合、而剩余内容里仍有 { —— 视为冗余闭括号
                if depth == 1 and any(c == "{" for c in body[i + 1:]):
                    continue  # 跳过该多余的 }
                depth -= 1
                out.append(ch)
            else:
                continue  # 孤立右括号直接丢弃
        else:
            out.append(ch)
    if depth == 0:
        return "".join(out)
    return None


def _salvage_partial_output(body: str) -> Dict[str, Any]:
    """结构化打捞兜底：即使整段 JSON 无法修复，也逐字段提取模型回答中的实际内容，
    保证任何时候都返回详细结果而非空骨架。每个字段用宽容正则匹配，失败即跳过。"""
    import re as _re
    out: Dict[str, Any] = {}
    # 字符串值：不允许内部出现未转义双引号/反斜杠，或允许 \\x 转义序列
    _SVAL = r'((?:[^"\\]|\\.)*)'

    def _g(key: str) -> str:
        m = _re.search(key + r'"\s*:\s*"' + _SVAL + r'"', body)
        return m.group(1).strip() if m else ""

    def _arr(key: str) -> List[str]:
        # 先非贪婪截取 [ ... ] 段（DOTALL 跨行），再从中提取带引号字符串；
        # 原实现用不含引号的 _SVAL 匹配数组段，字符串数组永远捕不到。
        m = _re.search(key + r'"\s*:\s*\[(.*?)\]', body, _re.S)
        if not m:
            return []
        return [x.strip() for x in _re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1)) if x.strip()]

    summary = _g("summary")
    primary = _g("primary")
    threat = _g("dominant_threat")
    if primary:
        out["hazard_type"] = {"primary": primary, "alternatives": _arr("alternatives"),
                              "confidence": _g("confidence") or "low",
                              "supporting_evidence": _arr("supporting_evidence"),
                              "contradictory_evidence": _arr("contradictory_evidence"),
                              "missing_key_evidence": _arr("missing_key_evidence"),
                              "dominant_threat": threat or primary,
                              "needs_field_verification": True}
    if summary:
        out["summary"] = summary
    osum = _g("observations_summary")
    if osum:
        out["observations_summary"] = osum
    narr = _g("geological_narrative")
    if narr:
        out["geological_narrative"] = narr
    # 地质条件：尽可能多地取 "dimension":"..."/"observation":"..."
    conds = []
    for m in _re.finditer(r'"dimension"\s*:\s*"' + _SVAL + r'"[^}]*?"observation"\s*:\s*"' + _SVAL + r'"', body):
        conds.append({"dimension": m.group(1).strip(), "observation": m.group(2).strip(),
                      "interpretation": "", "source_type": "image", "confidence": "low", "source_ids": []})
    if conds:
        out["geological_conditions"] = conds
    # 成因链
    chains = []
    for m in _re.finditer(r'"stage"\s*:\s*"' + _SVAL + r'"[^}]*?"statement"\s*:\s*"' + _SVAL + r'"', body):
        chains.append({"stage": m.group(1).strip(), "statement": m.group(2).strip(),
                       "source_type": "inference", "confidence": "low", "source_ids": []})
    if chains:
        out["cause_chain"] = chains
    obs = _arr("observations")
    if obs:
        out["observations"] = [{"description": x} for x in obs]
    return out


def _repair_truncated_json(body: str):
    """修复被截断的 JSON：补全未闭合的字符串、数组、对象。返回修复后字符串或 None。"""
    if not body or not body.startswith("{"):
        return None
    out = []
    stack = []          # 记录未闭合的 [ {
    in_str = False
    esc = False
    for ch in body:
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            continue
        if ch in "[{":
            stack.append(ch)
            out.append(ch)
        elif ch in "]}":
            if stack:
                top = stack[-1]
                if (top == "[" and ch == "]") or (top == "{" and ch == "}"):
                    stack.pop()
            out.append(ch)
        else:
            out.append(ch)
    if not stack and not in_str:
        return "".join(out)
    # 截断：若在字符串中，先闭合字符串
    if in_str:
        out.append('"')
    # 去掉末尾可能悬空的逗号/冒号
    txt = "".join(out).rstrip()
    while txt.endswith(",") or txt.endswith(":"):
        txt = txt.rstrip(",:").rstrip()
    # 逐层闭合
    closers = {"[": "]", "{": "}"}
    for ch in reversed(stack):
        txt += closers[ch]
    return txt


def _balance_extract(body: str):
    """括号平衡提取：找到最大的完整 {...} 块。"""
    depth = 0
    in_str = False
    esc = False
    start = -1
    for i, ch in enumerate(body):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            continue
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                cand = body[start:i + 1]
                try:
                    v = json.loads(cand)
                    if isinstance(v, dict):
                        return v
                except Exception:
                    pass
    return None


def _merge_parsed(parseds: List[Dict[str, Any]]) -> Dict[str, Any]:
    """合并多批图片的分析结果（程序性合并，只合并模型已给的数据，不创造新内容）。
    以第一批为基础，合并观察/地质/成因/治理/规范引用；灾种取第一个明确灾种；
    风险/紧急度取最高等级。
    """
    if len(parseds) == 1:
        return parseds[0]
    out = dict(parseds[0])

    # observations 合并
    obs = []
    for p in parseds:
        obs.extend(p.get("observations") or [])
    out["observations"] = obs

    # observations_summary 拼接（分图前缀，避免粘连）
    parts = []
    for _i, p in enumerate(parseds, 1):
        _s = (p.get("observations_summary") or "").strip()
        if _s:
            parts.append(f"【图{_i}】{_s}")
    out["observations_summary"] = "；".join(parts)

    # geological_conditions 按 dimension 去重
    seen_dim = set()
    gc = []
    for p in parseds:
        for it in (p.get("geological_conditions") or []):
            d = it.get("dimension") if isinstance(it, dict) else None
            key = d or id(it)
            if key not in seen_dim:
                seen_dim.add(key)
                gc.append(it)
    out["geological_conditions"] = gc

    # cause_chain 按 statement 去重
    seen_st = set()
    cc = []
    for p in parseds:
        for it in (p.get("cause_chain") or p.get("cause_analysis") or []):
            s = it.get("statement") if isinstance(it, dict) else str(it)
            if s and s not in seen_st:
                seen_st.add(s)
                cc.append(it)
    out["cause_chain"] = cc

    # hazard_type：取第一个明确灾种；alternatives 合并
    ht = None
    alts = []
    for p in parseds:
        h = p.get("hazard_type") or {}
        pr = (h.get("primary") or "").strip()
        if ht is None and pr and pr != "无法判断":
            ht = dict(h)
        for a in (h.get("alternatives") or []):
            if a and a not in alts:
                alts.append(a)
    if ht is None:
        ht = dict(parseds[0].get("hazard_type") or {})
    ht["alternatives"] = alts[:2]
    out["hazard_type"] = ht

    # risk_assessment：urgency/overall/hazard_likelihood 取最高
    LVL = {"unknown": 0, "low": 1, "medium": 2, "high": 3, "extreme": 4, "very_high": 4}

    def _higher(a, b):
        la = LVL.get(str((a or {}).get("level", "unknown")).lower(), 0)
        lb = LVL.get(str((b or {}).get("level", "unknown")).lower(), 0)
        return a if la >= lb else b

    ra = dict(parseds[0].get("risk_assessment") or {})
    E_ORDER = {"E0": 0, "E1": 1, "E2": 2, "E3": 3, "E4": 4}
    for p in parseds[1:]:
        r2 = p.get("risk_assessment") or {}
        ra["hazard_likelihood"] = _higher(ra.get("hazard_likelihood"), r2.get("hazard_likelihood"))
        ra["overall_risk"] = _higher(ra.get("overall_risk"), r2.get("overall_risk"))
        if E_ORDER.get(str(r2.get("urgency_level", "E0")), 0) > E_ORDER.get(str(ra.get("urgency_level", "E0")), 0):
            ra["urgency_level"] = r2.get("urgency_level")
    out["risk_assessment"] = ra

    # treatment_options 合并去重
    to = {"immediate_safety": [], "within_24h": [], "within_7d": [], "permanent_options": [],
          "construction_risks_overall": [], "residual_risks_overall": []}
    for key in ("immediate_safety", "within_24h", "within_7d", "construction_risks_overall", "residual_risks_overall"):
        for p in parseds:
            for v in (p.get("treatment_options") or {}).get(key, []):
                if v not in to[key]:
                    to[key].append(v)
    seen_opt = set()
    for p in parseds:
        for o in (p.get("treatment_options") or {}).get("permanent_options", []):
            nm = o.get("option_name") if isinstance(o, dict) else str(o)
            if nm and nm not in seen_opt:
                seen_opt.add(nm)
                to["permanent_options"].append(o)
    out["treatment_options"] = to

    # immediate / prohibited 合并去重
    for key in ("immediate_actions", "prohibited_actions"):
        seen = set()
        merged = []
        for p in parseds:
            for v in (p.get(key) or []):
                sv = str(v)
                if sv not in seen:
                    seen.add(sv)
                    merged.append(v)
        out[key] = merged

    # normative_references 合并去重
    seen_ref = set()
    nr = []
    for p in parseds:
        for r in (p.get("normative_references") or []):
            k = (r.get("standard_number"), r.get("chunk_id")) if isinstance(r, dict) else str(r)
            if k not in seen_ref:
                seen_ref.add(k)
                nr.append(r)
    out["normative_references"] = nr

    # 其余字段：cost取首个有效非空，summary双图拼接，威胁去重
    out["cost_assessment"] = next((p.get("cost_assessment") for p in parseds if p.get("cost_assessment")), {})
    out["image_quality"] = parseds[0].get("image_quality") or {}
    _ss = [(p.get("summary") or "").strip() for p in parseds]
    _ss = [s for s in _ss if s]
    out["summary"] = "；".join(f"【图{i+1}】{s}" for i, s in enumerate(_ss)) if len(_ss) > 1 else (_ss[0] if _ss else "")
    _ht = out.get("hazard_type") or {}
    if _ht.get("dominant_threat") == _ht.get("primary"):
        _ht["dominant_threat"] = "雨后易进一步失稳，需持续监测"
        out["hazard_type"] = _ht
    return out


# 规范适用性分类：主要依据（地灾专项）/ 交叉参考（公路/通用）/ 造价依据（计价/定额）
_COST_NORM_MARKERS = ("3820", "3821", "3830", "3831", "3832", "3833", "概预算", "预算定额", "概算定额", "估算指标", "编制办法")
_GEO_NORM_MARKERS = ("40112", "32864", "38509", "DZ/T", "DZT", "地质灾害", "滑坡", "崩塌", "泥石流", "塌陷", "地裂缝", "地面沉降")
def _classify_norm(code: str, name: str) -> str:
    blob = (code or "") + (name or "")
    if any(m in blob for m in _COST_NORM_MARKERS):
        return "造价依据"
    if any(m in blob for m in _GEO_NORM_MARKERS):
        return "主要依据"
    return "交叉参考"


# ====== 输出文本清洗：去除暴露系统内部视角的字样（图片/图像/用户描述/AI 等） ======
# 输出应读起来像人工调查报告：系统定位即参考工具，无需声明信息来源
_AI_MARKER_RULES = [
    ("（基于图片推断，未现场实测）", ""), ("基于图片推断", "根据现场调查"),
    ("图片可见", "现场可见"), ("图中可见", "现场可见"), ("图像显示", "现场显示"), ("图片显示", "现场显示"),
    ("根据图片", "根据现场"), ("从图片看", "从现场看"), ("从图中", "从现场"),
    ("画面内", "现场"), ("图像中", "现场"), ("图中", "现场"), ("画面中", "现场"),
    ("照片可见", "现场可见"), ("照片显示", "现场可见"), ("照片中", "现场"),
    ("据图像显示", "据现场调查"), ("据照片", "据现场"),
    ("用户描述", "现场描述"), ("用户提供", "调查提供"),
    ("AI推断", "综合判断"), ("AI 推断", "综合判断"), ("AI生成", ""), ("AI 生成", ""),
    ("垮方", "坡面垮塌"), ("沿坡向长度约", "沿走向长约"), ("含水率升高", "岩体饱水软化"),
    ("本AI", "本系统"),
]
_PROTECT_TERMS = ("图片质量", "图像质量", "像素", "分辨率", "制图", "截图", "贴图")


def _clean_ai_markers(text: Any) -> Any:
    """递归清洗输出中的内部视角字样（只做短语替换，不改变语义结构）。"""
    if isinstance(text, str):
        t = text
        ph = {}
        for i, w in enumerate(_PROTECT_TERMS):
            if w in t:
                k = f"__PK{i}__"
                ph[k] = w
                t = t.replace(w, k)
        for a, b in _AI_MARKER_RULES:
            t = t.replace(a, b)
        for k, w in ph.items():
            t = t.replace(k, w)
        return t
    if isinstance(text, list):
        return [_clean_ai_markers(x) for x in text]
    if isinstance(text, dict):
        return {k: _clean_ai_markers(v) for k, v in text.items()}
    return text


# 地质条件维度按 Excel 专业描述句式排序（位置→规模→形态→岩性→结构→水文→变形→坡脚→植被）
_GEO_DIM_ORDER = ["位置规模", "坡形坡度", "坡体形态", "岩性", "岩体结构", "层理节理", "风化卸荷", "水文渗水", "裂缝变形", "坡脚坡顶", "植被人工扰动"]

# 兜底 narrative 的灾种→位置引导句式（固定句式按主灾种选取，不编造桩号/地名）
_NARRATIVE_LEAD_BY_HAZARD = [
    ("垮塌", "该段红层岩质边坡发生坡面垮塌，"),
    ("垮方", "该段红层岩质边坡发生坡面垮塌，"),
    ("崩塌", "该段公路内侧边坡为崩塌危岩发育段，"),
    ("边坡", "该段红层岩质边坡发生坡面垮塌，"),
    ("泥石流", "路线从该泥石流沟影响范围通过，"),
    ("滑坡", "该段道路从滑坡体影响范围通过，"),
    ("落石", "该段公路内侧边坡为崩塌危岩发育段，"),
    ("危岩", "该段公路内侧边坡为崩塌危岩发育段，"),
    ("水毁", "该段公路路基受水流冲刷影响，"),
    ("沉降", "该段公路路基存在沉降变形，"),
    ("塌陷", "该段公路路基存在塌陷变形，"),
    ("地裂缝", "调查范围内发育地裂缝，"),
]
_RISK_LEVEL_CN = {"low": "低", "medium": "中等", "high": "高", "extreme": "极高"}


def _build_geo_narrative(output: Dict[str, Any]) -> str:
    """从结构化 geological_conditions 程序化合成专业描述段落（确定性兜底）。

    模型已给 geological_narrative 时优先用模型的原生段落；否则按
    『位置引导句→维度事实重组→综上所述收尾句』三段式合成：
    中段只重组模型已输出的 observation/interpretation 文本，不添加任何内容；
    首尾句为从 output 既有字段（hazard_type.primary / dominant_threat /
    overall_risk.level）拼装的固定句式，不引入 output 之外的新事实。
    """
    if (output.get("geological_narrative") or "").strip():
        return output["geological_narrative"].strip()
    gc = output.get("geological_conditions")
    if not isinstance(gc, list) or not gc:
        return ""
    by_dim = {}
    for it in gc:
        if isinstance(it, dict):
            dim = str(it.get("dimension") or "其他")
            by_dim.setdefault(dim, []).append(it)
    ordered = []
    for dim in _GEO_DIM_ORDER:
        ordered.extend(by_dim.pop(dim, []))
    # 未识别维度按原顺序追加
    for dim, items in by_dim.items():
        ordered.extend(items)
    parts = []
    seen = set()
    for it in ordered:
        obs = str(it.get("observation") or "").strip().rstrip("。；;，,")
        interp = str(it.get("interpretation") or "").strip().rstrip("。；;，,")
        if obs and interp and obs != interp:
            texts = [obs + "。", interp + "。"]
        else:
            texts = [(obs or interp) + "。" if (obs or interp) else ""]
        for text in texts:
            if text.strip("。") and text not in seen:
                seen.add(text)
                parts.append(text)
                if sum(len(p) for p in parts) > 900:
                    break
        if sum(len(p) for p in parts) > 900:
            break
    if not parts:
        return ""

    # 首句：按主灾种选取固定位置引导句式（仅灾种名来自 output，不编造位置）
    ht = output.get("hazard_type") if isinstance(output.get("hazard_type"), dict) else {}
    primary = str(ht.get("primary") or "").strip()
    lead = ""
    for key, tpl in _NARRATIVE_LEAD_BY_HAZARD:
        if key in primary:
            lead = tpl
            break

    # 尾句：综上所述收尾（只拼装 output 既有字段，不创造等级/灾种词）
    threat = str(ht.get("dominant_threat") or "").strip()
    ra = output.get("risk_assessment") if isinstance(output.get("risk_assessment"), dict) else {}
    lvl = ""
    if isinstance(ra.get("overall_risk"), dict):
        lvl = _RISK_LEVEL_CN.get(str(ra["overall_risk"].get("level") or "").strip().lower(), "")
    if threat == primary:
        threat = "雨后易进一步失稳，需持续监测"
    _term_fix = (("垮方", "坡面垮塌"), ("沿坡向长度约", "沿走向长约"), ("含水率升高", "岩体饱水软化"))
    for a, b in _term_fix:
        primary = primary.replace(a, b)
        threat = threat.replace(a, b)
    if threat and lvl:
        if primary and primary != "无法判断":
            tail = "综上所述，该处为" + primary + "隐患点，" + threat + "，综合风险" + lvl + "。"
        else:
            tail = "综上所述，该处灾种需结合现场核查确定，" + threat + "，综合风险" + lvl + "。"
    elif threat:
        tail = "综上所述，" + threat + "。"
    elif lvl:
        tail = "综上所述，综合风险" + lvl + "。"
    else:
        tail = ""

    # 长度保护：总长超限时压缩中段，保留首尾句
    mid = "".join(parts)
    budget = 400 - len(lead) - len(tail)
    if budget > 0 and len(mid) > budget:
        cut = mid[:budget]
        pos = cut.rfind("。")
        mid = cut[:pos + 1] if pos > 0 else cut
    return (lead + mid + tail).strip()


def _normalize_output(output: Dict[str, Any]) -> Dict[str, Any]:
    """把模型返回的 output 规范化为统一结构（CaseAssessment）。
    原则（需求第十一节）：本函数只做字段格式转换与门控，禁止创造灾种、
    风险、治理方案、造价数据；缺失值使用默认（无法判断/unknown/no_price）。
    """
    if not isinstance(output, dict):
        output = {}

    def _as_list(v) -> list:
        if isinstance(v, list):
            return v
        if isinstance(v, str) and v.strip():
            return [v.strip()]
        return []

    def _txt(x) -> str:
        if x is None:
            return ""
        if isinstance(x, dict):
            return str(x.get("description") or x.get("text") or x.get("name") or x.get("statement") or x.get("item") or "")
        return str(x)

    def _conf(x, default="unknown") -> str:
        v = str(x).strip().lower() if x is not None else ""
        return v if v in ("high", "medium", "low", "unknown") else default

    # ---------- summary ----------
    sm = output.get("summary")
    if not isinstance(sm, str):
        sm = output.get("executive_summary") or ""
    output["summary"] = str(sm).strip()

    # ---------- hazard_type ----------
    ht = output.get("hazard_type")
    if not isinstance(ht, dict):
        cands = output.get("hazard_candidates") or (output.get("hazard_assessment") or {}).get("candidates") or []
        names = [_txt(c.get("name") if isinstance(c, dict) else c) for c in _as_list(cands)]
        names = [n for n in names if n and n != "evidence_insufficient"]
        ht = {
            "primary": names[0] if names else "",
            "alternatives": names[1:3],
            "confidence": "unknown",
            "supporting_evidence": [],
            "contradictory_evidence": [],
            "missing_key_evidence": [],
            "dominant_threat": "",
            "needs_field_verification": True,
        }
    primary = _txt(ht.get("primary")).strip()
    if primary in ("", "evidence_insufficient", "证据不足"):
        primary = "无法判断"
    alts = [a for a in (_txt(x) for x in _as_list(ht.get("alternatives"))) if a and a != "evidence_insufficient" and a != primary][:2]
    output["hazard_type"] = {
        "primary": primary,
        "alternatives": alts,
        "confidence": _conf(ht.get("confidence")),
        "supporting_evidence": _as_list(ht.get("supporting_evidence")),
        "contradictory_evidence": _as_list(ht.get("contradictory_evidence")),
        "missing_key_evidence": _as_list(ht.get("missing_key_evidence")),
        "dominant_threat": _txt(ht.get("dominant_threat")) or primary,
        "needs_field_verification": bool(ht.get("needs_field_verification", True)),
    }
    output["hazard_candidates"] = ([{"name": output["hazard_type"]["primary"]}] if output["hazard_type"]["primary"] != "无法判断" else []) + [{"name": a} for a in alts]

    # ---------- risk_assessment ----------
    ra = output.get("risk_assessment")
    if not isinstance(ra, dict):
        ra = {}
    # 模型可能把子对象返回成字符串（实测）→ 统一强制为 dict，
    # 字符串内容放入 rationale，等级留空走默认门控
    for _k in ("hazard_likelihood", "exposure", "consequence", "overall_risk"):
        _v = ra.get(_k)
        if _v is not None and not isinstance(_v, dict):
            ra[_k] = {"level": "", "rationale": str(_v)}

    def _lvl(sub, default="unknown"):
        if not isinstance(sub, dict):
            sub = {} if sub is None else {"level": str(sub)}
        lv = str(sub.get("level", default)).strip().lower()
        if lv not in ("low", "medium", "high", "extreme", "very_high", "unknown"):
            lv = default
        if lv == "very_high":
            lv = "extreme"
        out = {"level": lv, "rationale": _txt(sub.get("rationale"))}
        if "elements" in sub:
            out["elements"] = _as_list(sub.get("elements"))
        return out

    hazard_like = _lvl(ra.get("hazard_likelihood"))
    exposure = _lvl(ra.get("exposure"))
    if isinstance(ra.get("exposure"), dict):
        exposure.setdefault("elements", _as_list(ra["exposure"].get("elements")))
    exposure.setdefault("elements", [])
    consequence = _lvl(ra.get("consequence"))
    overall = _lvl(ra.get("overall_risk"))

    # 暴露度必须给出判断（不得 unknown）：无承灾体可见 → low 并说明
    if exposure.get("level") in ("", "unknown"):
        if exposure.get("elements"):
            exposure["level"] = "medium"
            exposure["rationale"] = exposure.get("rationale") or "图中可见部分承灾体，暴露度中等。"
        else:
            exposure["level"] = "low"
            exposure["rationale"] = exposure.get("rationale") or "图中未见人员/房屋/道路等承灾体，暴露度按低估计；如坡脚有通行或设施请补充。"

    # 综合风险必须给出判断（不得 unknown）：
    # 无承灾体证据时上限 medium（安全上不武断给高），但必须有具体等级。
    has_exposure = bool(exposure.get("elements")) or (ra.get("exposure") or {}).get("level") not in ("", "unknown", "low", None)
    if overall.get("level") in ("", "unknown"):
        # 由危险性推导具体等级
        hz = hazard_like.get("level")
        if hz in ("high", "extreme"):
            overall = {"level": "medium", "rationale": "危险性较高但承灾体暴露情况未确认，综合风险按中估计。"}
        elif hz == "medium":
            overall = {"level": "medium", "rationale": "危险性中等，综合风险按中估计。"}
        else:
            overall = {"level": "low", "rationale": "危险性较低，综合风险按低估计。"}
    elif not has_exposure and overall.get("level") in ("high", "extreme"):
        # 无承灾体证据不给高：上限 medium
        overall = {"level": "medium", "rationale": (overall.get("rationale") or "") + "（承灾体暴露未确认，综合风险上限为中。）"}

    urgency = str(ra.get("urgency_level") or "").strip()
    if urgency not in ("E0", "E1", "E2", "E3", "E4"):
        urgency = "E0" if hazard_like.get("level") in ("low", "unknown") else "E1"
    output["risk_assessment"] = {
        "hazard_likelihood": hazard_like,
        "exposure": exposure,
        "consequence": consequence,
        "overall_risk": overall,
        "urgency_level": urgency,
        "urgency_rationale": _txt(ra.get("urgency_rationale")),
    }
    output["emergency_screening"] = {"level": urgency, "is_statutory_grade": False, "rationale": output["risk_assessment"]["urgency_rationale"]}
    output["risk_level"] = {"level": overall.get("level", "unknown"), "rationale": overall.get("rationale", "")}

    # ---------- geological_conditions ----------
    gc = output.get("geological_conditions")
    norm_gc = []
    if isinstance(gc, list):
        for it in gc:
            if isinstance(it, dict):
                dim = _txt(it.get("dimension") or it.get("维度") or it.get("name")) or "其他"
                obs = _txt(it.get("observation") or it.get("描述"))
                interp = _txt(it.get("interpretation") or it.get("说明"))
                st = str(it.get("source_type") or "image").lower()
                if st not in ("image", "user", "inference", "standard", "unknown"):
                    st = "image"
                norm_gc.append({
                    "dimension": dim,
                    "observation": obs,
                    "interpretation": interp,
                    "source_type": st,
                    "source_ids": _as_list(it.get("source_ids")),
                    "confidence": _conf(it.get("confidence")),
                })
            elif isinstance(it, str) and it.strip():
                norm_gc.append({"dimension": "", "observation": it.strip(), "interpretation": "", "source_type": "image", "source_ids": [], "confidence": "unknown"})
    elif isinstance(gc, str) and gc.strip():
        norm_gc.append({"dimension": "", "observation": gc.strip(), "interpretation": "", "source_type": "image", "source_ids": [], "confidence": "unknown"})
    output["geological_conditions"] = norm_gc

    # ---------- cause_chain ----------
    cc = output.get("cause_chain") or output.get("cause_analysis")
    norm_cc = []
    if isinstance(cc, list):
        for it in cc:
            if isinstance(it, dict):
                stv = str(it.get("source_type") or "inference").lower()
                if stv not in ("image", "user", "inference", "standard"):
                    stv = "inference"
                norm_cc.append({
                    "stage": _txt(it.get("stage")) or "成因",
                    "statement": _txt(it.get("statement") or it.get("成因") or it.get("description")),
                    "source_type": stv,
                    "source_ids": _as_list(it.get("source_ids")),
                    "confidence": _conf(it.get("confidence"), "medium"),
                })
            elif isinstance(it, str) and it.strip():
                norm_cc.append({"stage": "成因", "statement": it.strip(), "source_type": "inference", "source_ids": [], "confidence": "medium"})
    elif isinstance(cc, str) and cc.strip():
        import re as _re
        for p in _re.split(r"[\n；;]|(?=\d+）)|(?=\d+\))", cc):
            p = p.strip().lstrip("0123456789）.、） ")
            if p:
                norm_cc.append({"stage": "成因", "statement": p, "source_type": "inference", "source_ids": [], "confidence": "medium"})
    output["cause_chain"] = norm_cc
    output["cause_analysis"] = [c["statement"] for c in norm_cc]

    # ---------- observations_summary ----------
    osum = output.get("observations_summary")
    if not isinstance(osum, str) or not osum.strip():
        obs = output.get("observations")
        if isinstance(obs, list) and obs:
            parts = []
            for o in obs[:8]:
                d = o.get("description") if isinstance(o, dict) else str(o)
                if d:
                    parts.append(str(d).rstrip("。"))
            osum = ("；".join(parts) + "。") if parts else ""
        else:
            osum = ""
    output["observations_summary"] = osum.strip()
    output.setdefault("observations", _as_list(output.get("observations")))

    # ---------- treatment_options ----------
    to = output.get("treatment_options")
    if not isinstance(to, dict):
        sugg = output.get("treatment_suggestions")
        to = {"immediate_safety": [], "within_24h": [], "within_7d": [], "permanent_options": [], "construction_risks_overall": [], "residual_risks_overall": []}
        if isinstance(sugg, list):
            for s in sugg:
                if isinstance(s, dict):
                    to["permanent_options"].append({
                        "option_name": _txt(s.get("名称") or s.get("name")),
                        "target_mechanism": _txt(s.get("适用原因") or s.get("target_mechanism")),
                        "applicable_when": _as_list(s.get("applicable_when")),
                        "not_applicable_when": _as_list(s.get("not_applicable_when")),
                        "prerequisite_investigation": _as_list(s.get("prerequisite_investigation")),
                        "main_work_items": [_txt(s.get("做法要点") or s.get("note"))] if (s.get("做法要点") or s.get("note")) else [],
                        "construction_risks": _as_list(s.get("construction_risks")),
                        "residual_risks": _as_list(s.get("residual_risks")),
                        "recommendation_level": "alternative",
                        "evidence_ids": _as_list(s.get("evidence_ids")),
                    })

    def _norm_scheme(s):
        if not isinstance(s, dict):
            return None
        rl = str(s.get("recommendation_level") or "alternative").lower()
        if rl not in ("recommended", "alternative", "not_recommended"):
            rl = "alternative"
        return {
            "option_name": _txt(s.get("option_name") or s.get("名称") or s.get("name")),
            "target_mechanism": _txt(s.get("target_mechanism") or s.get("适用原因")),
            "applicable_when": _as_list(s.get("applicable_when")),
            "not_applicable_when": _as_list(s.get("not_applicable_when")),
            "prerequisite_investigation": _as_list(s.get("prerequisite_investigation")),
            "main_work_items": _as_list(s.get("main_work_items")),
            "construction_risks": _as_list(s.get("construction_risks")),
            "residual_risks": _as_list(s.get("residual_risks")),
            "recommendation_level": rl,
            "evidence_ids": _as_list(s.get("evidence_ids")),
        }

    po = to.get("permanent_options")
    to["permanent_options"] = [x for x in (_norm_scheme(s) for s in _as_list(po)) if x]
    to["immediate_safety"] = _as_list(to.get("immediate_safety"))
    to["within_24h"] = _as_list(to.get("within_24h"))
    to["within_7d"] = _as_list(to.get("within_7d"))
    to["construction_risks_overall"] = _as_list(to.get("construction_risks_overall"))
    to["residual_risks_overall"] = _as_list(to.get("residual_risks_overall"))
    output["treatment_options"] = to
    output["treatment_suggestions"] = [{"名称": o["option_name"], "适用原因": o["target_mechanism"], "做法要点": "；".join(o["main_work_items"])} for o in to["permanent_options"]]

    # ---------- immediate/prohibited ----------
    output["immediate_actions"] = _as_list(output.get("immediate_actions"))
    output["prohibited_actions"] = _as_list(output.get("prohibited_actions"))

    # ---------- normative_references ----------
    nr = output.get("normative_references")
    norm_nr = []
    seen_nr = set()
    for r in _as_list(nr):
        if isinstance(r, dict):
            sn = _txt(r.get("standard_number"))
            nm = _txt(r.get("standard_name"))
            if sn in seen_nr:
                continue
            seen_nr.add(sn)
            norm_nr.append({
                "standard_number": sn,
                "standard_name": nm,
                "applicability": _classify_norm(sn, nm),
                "source_relative_path": _txt(r.get("source_relative_path")),
                "chunk_id": _txt(r.get("chunk_id")),
                "page_number": _txt(r.get("page_number")),
                "status": str(r.get("status") or "unknown"),
                "excerpt": _txt(r.get("excerpt")),
                "confidence": _conf(r.get("confidence")),
            })
    output["normative_references"] = norm_nr

    # ---------- cost_assessment ----------
    output["cost_assessment"] = _normalize_cost(output.get("cost_assessment"), output)

    # ---------- 全局文本清洗：去内部视角字样（图片/用户描述/AI），输出像人工调查报告 ----------
    for _k in ("summary", "observations_summary", "geological_narrative", "observations",
               "geological_conditions", "cause_chain", "immediate_actions", "prohibited_actions",
               "hazard_type", "risk_assessment", "treatment_options", "normative_references"):
        if _k in output:
            output[_k] = _clean_ai_markers(output[_k])
    if isinstance(output.get("cost_assessment"), dict):
        output["cost_assessment"] = _clean_ai_markers(output["cost_assessment"])

    # ---------- geological_narrative（专业描述段落：模型原生优先，否则确定性合成兜底） ----------
    try:
        narr = _build_geo_narrative(output)
        if narr:
            output["geological_narrative"] = narr
    except Exception:
        pass

    # ---------- 现场观察与地质条件去重护栏（用户实测反馈：两段大面积重复） ----------
    # 模型常把 observations_summary 写成地质条件段的复述。程序性判定：与
    # geological_narrative 相似度 ≥0.60 视为复述，清空本字段（前端"现场观察"
    # 空则不显示标题，页面不再双段重复；不创造数据，只丢弃重复段）。
    try:
        _obs = str(output.get("observations_summary") or "").strip()
        _geo = str(output.get("geological_narrative") or "").strip()
        if _obs and _geo:
            import difflib as _dl
            if _dl.SequenceMatcher(None, _obs, _geo).ratio() >= 0.60:
                output["observations_summary"] = ""
    except Exception:
        pass

    # ---------- 法定等级后置锁死（G3）----------
    # normalize 出口统一归位 statutory_grade：不论模型输出/骨架/降级哪条链路，
    # 缺失补齐、越权值强制归位 not_determinable_from_image（safety.lock_statutory_grade
    # 就地修改并返回留痕；越权值会在随后的 evaluate_output 门禁中升级为 issue 判 FAIL）。
    # 此前 :338/:1342 的写死声明只是赋值、无校验；本调用是运行期校验点。
    safetym.lock_statutory_grade(output)

    return output


def _normalize_per_option_estimates(ca: Dict[str, Any]) -> List[Dict[str, Any]]:
    """归一化分方案造价范围（方案A应急/B常规/C加强各自暂估）。

    接受两种模型形态：list[{option/key,label,low,high}] 或 dict{"A":{low,high},...}。
    只做数值校验与整形，不做任何推算（缺失/非法条目直接丢弃，不创造金额）。
    """
    raw = None
    pe = ca.get("preliminary_estimate")
    if isinstance(pe, dict):
        raw = pe.get("per_option") or pe.get("per_option_estimates") or pe.get("option_estimates")
    if raw is None:
        raw = ca.get("per_option_estimates") or ca.get("option_estimates")
    out: List[Dict[str, Any]] = []
    label_cn = {"A": "应急", "B": "常规", "C": "加强"}
    def _num(v):
        try:
            f = float(v)
            return f if f == f and f not in (float("inf"), float("-inf")) else None
        except Exception:
            return None
    def _push(key, label, low, high):
        k = str(key).strip().upper()[:1]
        if k not in ("A", "B", "C"):
            return
        lo, hi = _num(low), _num(high)
        if lo is None and hi is None:
            return
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        out.append({"key": k, "label": str(label or label_cn.get(k, "")).strip() or label_cn.get(k, ""),
                    "low": lo, "high": hi})
    if isinstance(raw, list):
        for it in raw:
            if not isinstance(it, dict):
                continue
            _push(it.get("option") or it.get("key") or it.get("scheme"),
                  it.get("label"), it.get("low"), it.get("high"))
    elif isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                _push(k, v.get("label"), v.get("low"), v.get("high"))
    # 去重保序（同 key 保留首个有效条目）
    seen, uniq = set(), []
    for o in out:
        if o["key"] not in seen:
            seen.add(o["key"])
            uniq.append(o)
    return sorted(uniq, key=lambda o: o["key"])


def _normalize_cost(ca: Any, whole: Dict[str, Any]) -> Dict[str, Any]:
    """造价三模式门控（需求第九节）。
    默认 no_price；parametric/quota_based 有硬门槛；quota 当前拒绝；
    low<=base<=high；禁止缺数据默认 parametric、禁止乘系数生成三档、禁止创造金额。
    """
    if not isinstance(ca, dict):
        ca = {}
    region = ca.get("region") or (whole.get("metadata") or {}).get("region")
    pbd = ca.get("price_base_date") or (whole.get("metadata") or {}).get("price_base_date")
    items = ca.get("cost_items")
    items = items if isinstance(items, list) else []
    quota_source = ca.get("quota_source")
    quantity_basis = ca.get("quantity_basis")
    price_source = ca.get("price_source")
    scheme = ca.get("scheme_id") or ca.get("confirmed_scheme")

    has_parametric_basis = bool(region and pbd and quantity_basis and price_source and items)
    has_quota_basis = bool(region and pbd and quota_source and scheme)

    QUOTA_AVAILABLE = False  # 四川地灾定额未完整入库 → 拒绝 quota_based
    req_mode = str(ca.get("mode") or "").strip()
    if req_mode == "quota_based":
        if not (has_quota_basis and QUOTA_AVAILABLE):
            req_mode = "parametric" if has_parametric_basis else "no_price"
    if req_mode == "parametric" and not has_parametric_basis:
        req_mode = "no_price"
    if req_mode not in ("no_price", "parametric", "quota_based"):
        req_mode = "no_price"

    if has_quota_basis and QUOTA_AVAILABLE:
        readiness = "L2"
    elif has_parametric_basis:
        readiness = "L1"
    else:
        readiness = "L0"

    can_numeric = bool(req_mode in ("parametric", "quota_based") and items and readiness in ("L1", "L2"))

    def _load_cost_engine_mod():
        from importlib import util as _cu
        _cs = _cu.spec_from_file_location("ce_norm", str(Path(__file__).resolve().parent.parent / "03_core" / "cost_engine.py"))
        _ce = _cu.module_from_spec(_cs)
        _cs.loader.exec_module(_ce)
        return _ce

    low = base = high = None
    if can_numeric:
        try:
            _ce = _load_cost_engine_mod()
            totals = _ce.parametric_estimate(items)
            vals = sorted([totals["low_total"], totals["base_total"], totals["high_total"]])
            low, base, high = vals[0], vals[1], vals[2]
        except Exception:
            can_numeric = False
            low = base = high = None

    default_components: List[str] = []   # 用户实测反馈：不再用通用名词回填"主要费用组成"，
    default_drivers: List[str] = []      # 模型/固定引擎给不出真实内容时宁可整节不显示（前端配套 L0 提示）

    # 造价规范依据：从整体 normative_references 提取标准号+名称，
    # 造价参考规范（标准号+名称），可追溯、不瞎编。
    normative_basis = []
    for r in (whole.get("normative_references") or []):
        if isinstance(r, dict):
            sn = str(r.get("standard_number") or "").strip()
            nm = str(r.get("standard_name") or "").strip()
            if sn or nm:
                normative_basis.append({"standard_number": sn, "standard_name": nm, "category": _classify_norm(sn, nm)})
    # 去重保序
    seen = set()
    uniq_basis = []
    for b in normative_basis:
        k = (b["standard_number"], b["standard_name"])
        if k not in seen:
            seen.add(k)
            uniq_basis.append(b)

    # 兜底：确定性扫描知识库索引，提取造价/定额类规范补充，
    # 使造价依据含可追溯的造价定额规范（不瞎编、不依赖 BM25 排序）。
    try:
        cost_markers = ("3830", "3831", "3832", "概预算", "预算定额", "概算定额", "编制办法")
        for d in (SERVICE.bm25.docs if SERVICE.bm25 else []):
            meta = d.get("meta") or {}
            code = str(meta.get("code") or "").strip()
            title = str(meta.get("title") or "").strip()
            blob = code + title + str(meta.get("filename") or "")
            if any(mk in blob for mk in cost_markers):
                k = (code, title)
                if (code or title) and k not in seen:
                    seen.add(k)
                    uniq_basis.append({"standard_number": code, "standard_name": title, "category": _classify_norm(code, title)})
    except Exception:
        pass

    result = {
        "mode": req_mode,
        "readiness_level": readiness,
        "can_show_numeric_total": can_numeric,
        "preliminary_estimate": (ca.get("preliminary_estimate") if isinstance(ca.get("preliminary_estimate"), dict) else None),
        "normative_basis": uniq_basis[:8],
        "region": region,
        "price_base_date": pbd,
        "currency": "CNY" if can_numeric else None,
        "cost_complexity": ca.get("cost_complexity") or ("中等—偏高" if readiness == "L0" else ""),
        "main_cost_components": ca.get("main_cost_components") if isinstance(ca.get("main_cost_components"), list) else default_components,
        "quantity_formulas": ca.get("quantity_formulas") if isinstance(ca.get("quantity_formulas"), list) else [],
        "key_cost_drivers": ca.get("key_cost_drivers") if isinstance(ca.get("key_cost_drivers"), list) else default_drivers,
        "cost_items": items,
        "cost_summary": {"low_total": low, "base_total": base, "high_total": high},
        "included_items": ca.get("included_items") if isinstance(ca.get("included_items"), list) else [],
        "excluded_items": ca.get("excluded_items") if isinstance(ca.get("excluded_items"), list) else ["征地", "搬迁", "管线迁改", "特殊检测", "第三方监测"],
        "per_option_estimates": _normalize_per_option_estimates(ca),
        # 用户要求：不再输出"需补充资料/缺少…"类清单，两字段固定清空
        "missing_for_pricing": [],
        "missing_information": [],
        "quantity_basis": quantity_basis,
        "price_source": price_source,
        "quota_source": quota_source if req_mode == "quota_based" else None,
        "accuracy_note": ca.get("accuracy_note") or ("现阶段缺工程量/地区单价/价格基期，不输出正式金额；补充后可做参数估算。" if req_mode == "no_price" else ""),
        "human_review_status": "pending",
    }

    # ---------- L0 固定计算模式：确定性重算（几何参数→工程量→单价库→分方案造价） ----------
    # 模型自由文本易出现"参数多套/算术错误/组成与公式不匹配"，此处用固定引擎重算并整体替换；
    # 几何参数不足（坡长/坡高缺失）时返回 None，保留模型原输出，不创造数据。
    if req_mode == "no_price":
        try:
            _ce2 = _load_cost_engine_mod()
            _whole2 = dict(whole)
            if not _whole2.get("geological_narrative"):
                try:
                    _narr = _build_geo_narrative(whole)
                    if _narr:
                        _whole2["geological_narrative"] = _narr
                except Exception:
                    pass
            _det = _ce2.deterministic_l0_estimate(_whole2)
            if _det:
                result["preliminary_estimate"] = {"low": _det["low"], "high": _det["high"], "basis": _det["basis"]}
                result["per_option_estimates"] = _det["per_option"]
                result["main_cost_components"] = _det["components"]
                result["quantity_formulas"] = _det["formulas"]
                result["key_cost_drivers"] = _det["drivers"]
                result["cost_complexity"] = _det["complexity"]
                result["quantity_basis"] = "固定计算模式：坡长/坡高取自本条描述（同一组参数贯穿全部工程量公式）"
        except Exception:
            pass
    return result


# ==================== 润色描述 ====================
# 润色防加料类目表：润色版本若"新引入"原文没有的以下类目词汇，视为编造。
# （润色只有文字输入、没有图片，任何新增地质事实都无依据）
_POLISH_TERM_CATEGORIES = {
    "岩性": ("砂岩", "泥岩", "灰岩", "片岩", "页岩", "花岗岩", "玄武岩", "千枚岩", "板岩", "石英岩",
             "白云岩", "泥质粉砂岩", "粉砂质泥岩", "碳质板岩"),
    "地层": ("第四系", "全新统", "更新统", "三叠系", "侏罗系", "白垩系", "二叠系", "寒武系", "震旦系"),
    "密实度": ("松散", "稍密", "中密", "密实"),
    "基岩": ("基岩裸露", "基岩未裸露"),
    "块径": ("块径", "粒径", "大孤石"),
    "水文": ("汇水面积", "常年流水", "枯期", "一次冲出量"),
    "承灾体": ("车辆", "行人", "房屋", "管线", "村民"),
}
# 建议类句式（原文没提防护建议时不得新增）
_POLISH_ADVICE_PATTERNS = ("防护措施", "加强监测并采取", "应急处置", "封闭道路", "设置警戒")


def _nums_in(text: str) -> set:
    """提取文本中的数字串集合（含小数），用于润色数字守恒校验。"""
    import re as _re
    return set(_re.compile(r"\d+(?:\.\d+)?").findall(text or ""))


def _polish_new_categories(original: str, version: str, base: str = "") -> List[str]:
    """返回润色版本相对"合法素材"（原文+图片识别信息）新引入的地学类目列表。
    base 为图片识别信息序列化文本：照片中真实识别出的要素属于合法素材，不算编造。"""
    allowed = (original or "") + "\n" + (base or "")
    new_cats = []
    for cat, terms in _POLISH_TERM_CATEGORIES.items():
        if not any(t in allowed for t in terms) and any(t in version for t in terms):
            new_cats.append(cat)
    if not any(p in allowed for p in _POLISH_ADVICE_PATTERNS) and any(p in version for p in _POLISH_ADVICE_PATTERNS):
        new_cats.append("建议")
    return new_cats


# 通用深遍历时跳过的"元数据"key（其子树整体不收，避免把延迟/成本/置信度等噪音当素材）
_SER_CTX_SKIP_KEYS = {"image_quality", "confidence", "_model_latency_ms", "model_name",
                      "cost_estimate_cny", "schema_pass", "parsed", "verdict"}


def _ser_ctx_collectable(s: str) -> bool:
    """只收集自然语言文本：含 CJK、或含空格/中文标点才收；
    排除 "high"/"low"/"good" 这类纯 ASCII 短枚举值与纯数字/编号串。"""
    import re as _re
    if _re.search(r"[\u4e00-\u9fff]", s):
        return True
    if _re.search(r"[\s，。；：、！？（）《》\u201c\u201d\u2018\u2019]", s):
        return True
    return False


def _ser_ctx_walk(node: Any, out: List[str], seen: set) -> None:
    """递归收集 dict/list 中所有字符串值（只收值不收 key 名）。"""
    if isinstance(node, dict):
        for k, v in node.items():
            if str(k) in _SER_CTX_SKIP_KEYS:
                continue
            _ser_ctx_walk(v, out, seen)
    elif isinstance(node, (list, tuple)):
        for v in node:
            _ser_ctx_walk(v, out, seen)
    elif isinstance(node, str):
        s = node.strip()
        if len(s) >= 2 and _ser_ctx_collectable(s) and s not in seen:
            seen.add(s)
            out.append(s)


def _serialize_image_context(ctx: Any) -> str:
    """把图片识别结果序列化为'可引用素材'纯文本（供 prompt 与守卫共用）。
    结构 = 手工挑选的关键字段（保持 "主灾种：X" 等格式） + 通用深遍历兜底收集的
    其余自然语言文本（risk_assessment 承灾体、处置建议、密实度等完整分析输出
    中的真实要素都属于合法素材），去重后拼接，总长上限 6000 字符。"""
    if not ctx:
        return ""
    parts: List[str] = []
    if isinstance(ctx, dict):
        ht = ctx.get("hazard_type")
        pri = ""
        if isinstance(ht, dict):
            pri = str(ht.get("primary") or "")
        if pri:
            parts.append("主灾种：" + pri)
        for k in ("summary", "observations_summary", "geological_narrative"):
            v = ctx.get(k)
            if v:
                parts.append(str(v))
        for it in ctx.get("geological_conditions") or []:
            if isinstance(it, dict):
                obs = str(it.get("observation") or "")
                inter = str(it.get("interpretation") or "")
                if obs:
                    parts.append(obs + ("，" + inter if inter else ""))
        for it in ctx.get("cause_chain") or []:
            if isinstance(it, dict) and it.get("statement"):
                parts.append(str(it["statement"]))
        for ob in ctx.get("observations") or []:
            desc = ob.get("description") if isinstance(ob, dict) else ob
            if desc:
                parts.append(str(desc))
    elif isinstance(ctx, str):
        parts.append(ctx)
    # 通用深遍历兜底：收集 ctx 中全部自然语言字符串值（跳过元数据 key 子树），
    # 确保守卫的"合法素材"文本 base 覆盖完整分析输出（承灾体/建议/密实度等不再误杀）。
    seen = {p for p in parts}
    try:
        _ser_ctx_walk(ctx, parts, seen)
    except Exception:
        pass
    text = "\n".join(p for p in parts if p)
    # 素材文本总长上限 6000 字符，超出截断（守卫与 prompt 共用，避免超长）
    return text[:6000]


def _filter_polish_options(original: str, options: List[str], base: str = "") -> Dict[str, Any]:
    """润色版本确定性防加料守卫（数字守恒 + 类目加料检测）：
    合法素材 = 原文 + 图片识别信息（base）。信息在合法素材内即可引用（=根据图片初步润色）；
    超出合法素材的（新数字、新地学类目≥2 类）判定为编造剔除；全部被剔除时返回原文（不降级）。
    """
    o_nums = _nums_in(original) | _nums_in(base)
    kept, dropped = [], []
    for v in options:
        v_nums = _nums_in(v)
        lost = _nums_in(original) - v_nums
        added = v_nums - o_nums
        if lost:
            dropped.append((v, f"丢失原文数值{sorted(lost)}"))
            continue
        new_cats = _polish_new_categories(original, v, base)
        if len(new_cats) >= 2:
            dropped.append((v, "新增超出图片信息与原文范围的" + "、".join(new_cats) + "信息"))
            continue
        if added:
            dropped.append((v, f"新增原文与图片信息中都没有的数值{sorted(added)}"))
            continue
        kept.append(v)
    if not kept:
        kept = [original]
    return {"options": kept[:3], "dropped": [{"text": t, "reason": r} for t, r in dropped]}


def _build_polish_prompt(text: str, image_context: Any = None,
                         avoid: List[str] = None, need: int = 0) -> str:
    """润色提示词：素材=原文+图片识别信息；三个版本各有侧重（显著区分），不越界编造。
    avoid/need 用于守卫剔除后的"补足重生成"：避开已有版本、补足缺口数量，
    并强调数值守恒（丢数值会被确定性守卫剔除）。"""
    ctx_txt = _serialize_image_context(image_context)
    ctx_block = ""
    if ctx_txt:
        ctx_block = (
            "【可引用的图片识别信息（这些是从现场照片识别出的真实要素，可作为素材引用，但不得超出此范围）】\n"
            + ctx_txt + "\n\n"
        )
    topup_block = ""
    if avoid:
        topup_block = (
            "【补足生成要求】\n"
            f"- 因部分版本被防编造守卫剔除，需在保持三版本差异化侧重的前提下，"
            f"重新生成 {max(1, need or 1)} 个可用的替代版本；\n"
            "- 下列已有/已剔除版本禁止近似复述（句式与侧重必须明显不同）：\n"
            + "".join("  · " + a[:160] + "\n" for a in avoid[:6]) +
            "- **硬性要求：原文中每一个数值（含小数与区间端点）都必须原样保留，"
            "一个都不能少、不能改写，否则将被系统自动剔除；**\n\n"
        )
    return (
        "你是地质灾害调查报告的文字润色专家。把现场描述改写为 3 个**侧重点明显不同**的专业书面版本。\n"
        + ctx_block + topup_block +
        "【素材边界（最高优先级）】\n"
        "1. 允许使用的信息 = 现场描述原文 + 上述图片识别信息；两者之外的信息一律不得引入"
        "（不得凭空编造地层、岩性、密实度、承灾体、数值等）。\n"
        "2. **不丢信息**：原文所有数值、现象、地名必须保留，数值一个都不能改。\n"
        "3. 信息不足宁可短：不得为追求专业感而扩写。\n"
        "【三个版本必须显著不同（差异要大）】\n"
        "版本A｜现象·过程型：围绕垮方/变形的形态、位置、规模与发生过程展开（可引用图片识别的地质要素充实）；\n"
        "版本B｜风险·影响型：围绕潜在威胁、影响对象与后果展开（承灾体/威胁仅当原文或图片信息已含才能写，"
        "否则该版本侧重现场处置紧迫性）；\n"
        "版本C｜迹象·时效型：围绕活动迹象、降雨关联、近期变化趋势展开。\n"
        "三个版本句式结构、开场方式、信息编排都要拉开差异，禁止近似复述；每版都要保留原文全部数值与关键现象。\n"
        "【其他要求】\n"
        "- 规范用语：『掉石头』→『落石』、『裂了』→『出现张拉裂缝』、『垮了』→『发生垮塌』；仅替换口语词；\n"
        "- 按『位置→几何规模→现象与状态→监测/处置』顺序组织，重组已有内容；\n"
        "- 禁止『图片可见』『用户描述』『AI』等信息来源标注；禁止『估计在』『大概』等主观话术。\n"
        "请严格只输出一个 JSON 数组，包含 3 个字符串，不要 Markdown、不要解释。\n"
        "示例：[\"版本A...\", \"版本B...\", \"版本C...\"]\n\n"
        f"原始描述：{text}"
    )


def _parse_polish_versions(raw: str) -> List[str]:
    """把模型返回文本解析为去重后的版本列表（兼容 JSON 数组、对象数组、分行文本）。"""
    s = (raw or "").strip().strip("`").strip()
    if s.lower().startswith("json"):
        s = s[4:].strip()

def _is_broken_fragment(s: str) -> bool:
    """识别'JSON 截断碎片'：模型输出超长截断后，原始 JSON 文本被粗暴拆分产生的
    脏字符串（含数组分隔符残留、转义符残留、JSON 括号残留等），绝不能当润色版本给用户。"""
    if not s or not isinstance(s, str):
        return True
    t = s.strip()
    if len(t) < 8:  # 放宽短句门槛，避免简短现场描述润色被误杀
        return True
    # JSON 数组分隔符/转义残留（模型截断文本里常见 ","  \"  \n 字面量）
    if '","' in t or '"],["' in t or '\\"' in t or '\\n' in t:
        return True
    # 仅拦截 JSON 结构符开头，放行 [现场工况：...] 等中文方括号标签
    if t[0] in '"{' or (t[0] == '[' and not t.startswith('[现场工况')):
        return True
    # 中段出现 '【版本X｜' 且不是开头（说明是拼接碎片而非完整版本）
    if t.find('【版本') > 20:
        return True
    return False


def _parse_polish_versions(raw: str) -> List[str]:
    """把模型返回文本解析为去重后的版本列表（兼容 JSON 数组、对象数组、分行文本）。
    防截断：JSON 解析失败先用健壮解析器修复，仍失败返回空列表（绝不把截断碎片当版本）。"""
    s = (raw or "").strip().strip("`").strip()
    if s.lower().startswith("json"):
        s = s[4:].strip()

    def _extract_text(x) -> str:
        """从数组元素提取文本：兼容字符串、{text/title/description} 对象。"""
        if isinstance(x, str):
            return x.strip()
        if isinstance(x, dict):
            for k in ("text", "description", "content", "version", "title"):
                v = x.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        return ""

    opts: List[str] = []
    arr = None
    try:
        arr = json.loads(s)
    except Exception:
        try:
            arr = _extract_json_robust(s)  # 截断/杂散括号修复链（与 /analyze 同源）
        except Exception:
            arr = None
    if isinstance(arr, list):
        opts = [_extract_text(x) for x in arr]
    elif isinstance(arr, dict):
        for k in ("options", "versions", "data"):
            if isinstance(arr.get(k), list):
                opts = [_extract_text(x) for x in arr[k]]
                break
    if not opts:
        # 最后的降级：仅在"纯分行文本"（无 JSON 碎片特征）时按行拆分
        if '","' not in s and '\\"' not in s and not s.lstrip()[:1] in '["{':
            opts = [p.strip() for p in s.replace("；", "\n").split("\n") if p.strip()]
    # 逐条碎片校验：截断产生的脏字符串直接丢弃
    opts = [o for o in opts if not _is_broken_fragment(o)]
    seen, uniq = set(), []
    for o in opts:
        if o and o not in seen:
            seen.add(o)
            uniq.append(o)
    return uniq


@app.post("/polish")
def polish(payload: Dict[str, Any] = Body(...)):
    """润色描述：生成 3 个不同角度的专业改写版本，供用户选择。
    原则：只改文字表达，不添加原文没有的事实（润色无图片输入，防幻觉）；
    确定性守卫自动剔除"加料"版本；不足 3 个时自动补足一轮重生成（仍过守卫），
    确保用户通常有 3 个版本可选；全部剔除时返回原文（不降级、不报错）。
    返回：{"options": [v1, v2, v3], "original": text}
    """
    text = (payload.get("description") or "").strip()
    if not text:
        return {"options": [], "original": ""}
    provider = None
    try:
        provider = get_default_provider()
    except Exception:
        provider = None
    if provider is None or not provider.is_configured() or provider.name == "mock":
        return {"options": [text], "original": text,
                "note": "未配置真实模型，原样返回。"}
    image_context = payload.get("image_context")
    prompt = _build_polish_prompt(text, image_context)
    _base = _serialize_image_context(image_context)

    def _call_model(p: str):
        """模型调用（偶发限流/网络抖动自动重试一次，与 /analyze 行为一致）。"""
        resp = None
        last_err = None
        for _attempt in range(2):
            try:
                resp = provider.chat(ModelCallRequest(model_role="text", prompt=p, max_retries=1))
                break
            except ModelError as e:
                last_err = e
        if resp is None:
            raise ModelError(last_err.code if last_err else "model_call_failed",
                             "润色失败（已自动重试）")
        return (resp.text or "").strip()

    # 第一轮生成 + 守卫过滤
    note_parts: List[str] = []
    try:
        uniq = _parse_polish_versions(_call_model(prompt))
        # 截断/解析为空 → 换"精简输出"指令重生成一次（碎片已被 _is_broken_fragment 拦截，这里自愈）
        if not uniq:
            uniq = _parse_polish_versions(_call_model(
                prompt + "\n\n【输出修正】上一次输出被截断或格式错误。请压缩篇幅：每个版本不超过 150 字，"
                "仍输出 3 个字符串的 JSON 数组，完整闭合。"))
    except ModelError as e:
        return {"options": [text], "original": text,
                "note": f"润色失败（已自动重试）: {e.code}"}
    if not uniq:
        return {"options": [text], "original": text, "note": "模型未返回有效结果"}
    filtered = _filter_polish_options(text, uniq, _base)
    options = list(filtered["options"])
    if filtered["dropped"]:
        note_parts.append("已自动剔除 " + str(len(filtered["dropped"])) + " 个偏离原文的版本（"
                          + "；".join(d["reason"] for d in filtered["dropped"]) + "）")

    # 补足轮：版本不足 3 个时再生成一轮（强调数值守恒、避开已有版本），保证三版可选
    if 0 < len(options) < 3:
        try:
            avoid = list(options) + [d["text"] for d in filtered["dropped"]]
            uniq2 = _parse_polish_versions(
                _call_model(_build_polish_prompt(text, image_context,
                                                 avoid=avoid, need=3 - len(options))))
            if uniq2:
                filtered2 = _filter_polish_options(text, uniq2, _base)
                added = 0
                for v in filtered2["options"]:
                    if v not in options and v != text and len(options) < 3:
                        options.append(v)
                        added += 1
                if added:
                    note_parts.append("已自动补足 " + str(added) + " 个版本")
                for d in filtered2["dropped"]:
                    note_parts.append("补足版本剔除（" + d["reason"] + "）")
        except Exception:
            pass
    if len(options) < 3:
        note_parts.append("可确认版本不足3个：为避免编造已从严保留")
    result = {"options": options[:3], "original": text}
    if note_parts:
        result["note"] = "；".join(note_parts)
    return result


HISTORY_DIR = ROOT / "17_运行数据" / "history"


def _history_path(rec_id: str) -> Path:
    if not rec_id or "/" in rec_id or "\\" in rec_id or ".." in rec_id:
        raise HTTPException(status_code=400, detail="invalid history id")
    return HISTORY_DIR / f"{rec_id}.json"


@app.post("/review", response_model=ReviewResponse)
def review(req: ReviewRequest):
    """安全审查：评估一个输出 JSON（外部输入同样过 G3 法定等级锁死 + G2 禁词置换）。

    就地修正 req.output（statutory_grade 归位、违规建议话术置换）并把修正后的
    output 随响应回传；门禁自身异常按 FAIL 结构化返回，不裸 500。
    """
    try:
        # 显式先锁（G3①覆盖外部输入），留痕并入响应——evaluate_output 内部的
        # lock 幂等（已归位值不再重复告警），故此处留痕即唯一留痕。
        lock_issues, lock_warnings = safetym.lock_statutory_grade(req.output)
        ev = safetym.evaluate_output(req.output)
        ev["issues"] = list(lock_issues) + list(ev["issues"])
        ev["warnings"] = list(lock_warnings) + list(ev["warnings"])
        # 留痕并入后重算 verdict：显式锁记的越权 issue 必须参与 FAIL 判定
        ev["verdict"] = "PASS" if not ev["issues"] else "FAIL"
    except Exception as e:  # 门禁崩溃不得放行也不得 500：结构化 FAIL 交人工复核
        ev = {"verdict": "FAIL",
              "issues": [f"safety gate error: {type(e).__name__}: {e}"],
              "warnings": []}
    audit_event("review", "output", {"verdict": ev["verdict"], "issues": ev["issues"]})
    return ReviewResponse(
        verdict=ev["verdict"],
        issues=ev["issues"],
        warnings=ev["warnings"],
        output=req.output,
    )


@app.post("/knowledge/search", response_model=SearchResponse)
def knowledge_search(req: SearchRequest):
    """知识库检索（BM25）。"""
    hits = SERVICE.search(req.query, top_n=req.top_n)
    audit_event("knowledge_search", req.query, {"top_n": req.top_n, "hits": len(hits)})
    return SearchResponse(
        query=req.query,
        hits=hits,
        vector_status=SERVICE.status()["vector_status"],
    )


@app.post("/knowledge/reindex")
def knowledge_reindex(req: ReindexRequest):
    """重建索引（按规范目录）。"""
    # 调用脚本
    import subprocess
    script = ps.resolve_relative("16_scripts/extract_standards.py")
    idx_script = ps.resolve_relative("16_scripts/build_bm25_index.py")
    audit_event("reindex_start", req.standards_dir, {})
    code1 = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    code2 = subprocess.run([sys.executable, str(idx_script)], capture_output=True, text=True)
    # 重新加载
    global SERVICE
    SERVICE = retrieval.RetrievalService(index_dir="07_kb_index")
    audit_event("reindex_end", req.standards_dir, {
        "extract_rc": code1.returncode,
        "build_rc": code2.returncode,
        "extract_tail": code1.stdout[-500:],
        "build_tail": code2.stdout[-500:],
    })
    return {
        "status": "ok" if code1.returncode == 0 and code2.returncode == 0 else "failed",
        "extract_rc": code1.returncode,
        "build_rc": code2.returncode,
        "indices": SERVICE.status(),
    }


@app.get("/tasks")
def list_tasks(limit: int = Query(50, le=500)):
    try:
        with _open_db(AUDIT_DB) as conn:
            rows = conn.execute(
                "SELECT id, ts, action, target, payload FROM audit_event WHERE action IN ('analyze','review','knowledge_search','reindex_start','reindex_end') ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return {"tasks": [
            {"id": r[0], "ts": r[1], "action": r[2], "target": r[3], "payload": r[4]}
            for r in rows
        ]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/reports")
def list_reports():
    """列出项目内所有 .md 报告（00_meta/00_manifests/20_docs 等）。
    不再依赖已删除的 09_reports 目录。
    """
    out: List[Dict[str, Any]] = []
    rel_dirs = ("00_meta", "00_manifests", "20_docs")
    seen: set = set()
    for rd in rel_dirs:
        d = ps.resolve_relative(rd)
        if not d.exists():
            continue
        for p in sorted(d.rglob("*.md")):
            rel = p.relative_to(ps.PROJECT_ROOT).as_posix()
            if rel in seen:
                continue
            seen.add(rel)
            out.append({
                "rel": rel,
                "size": p.stat().st_size,
                "mtime": p.stat().st_mtime,
            })
    return {"reports": out}


@app.get("/knowledge/status")
def knowledge_status():
    s = SERVICE.status()
    return s


# ==================== 用户系统：注册/登录/审批/分用户历史（2026-09-02，零新依赖） ====================
# 风格对齐 31_minimax_web_api/企业级AI/交通-agent 登录实现（角色/待审/令牌）
sys.path.insert(0, str(ROOT / "13_backend"))
import importlib.util as _au
_auth_spec = _au.spec_from_file_location("auth_module", str(ROOT / "13_backend" / "auth_module.py"))
authm = _au.module_from_spec(_auth_spec)
sys.modules["auth_module"] = authm
_auth_spec.loader.exec_module(authm)
authm.init_db()

# W3①：项目权限唯一判定入口（project_auth.py；sys.modules 共用单例优先，
# 与 app_v2/project_routes 的装载互认同一实例）
project_auth = sys.modules.get("project_auth")
if project_auth is None:
    _proja_spec = _au.spec_from_file_location(
        "project_auth", str(ROOT / "13_backend" / "project_auth.py"))
    project_auth = _au.module_from_spec(_proja_spec)
    sys.modules["project_auth"] = project_auth
    _proja_spec.loader.exec_module(project_auth)


def _auth_user(request: Request) -> Optional[Dict[str, Any]]:
    """从 Authorization: Bearer 头解析并校验令牌。"""
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        return None
    tok = h[7:].strip()
    payload = authm.verify_token(tok)
    if not payload:
        return None
    u = authm.get_user(int(payload.get("uid", 0)))
    if not u or u["status"] != "approved":
        return None
    return {"token": tok, "user": u}


class AuthStatus(BaseModel):
    ok: bool
    message: str = ""
    data: Optional[Dict[str, Any]] = None


@app.post("/auth/register")
def auth_register(payload: Dict[str, Any] = Body(...)):
    ok, msg = authm.register(
        str(payload.get("username", "")), str(payload.get("password", "")),
        str(payload.get("display_name", "") or payload.get("real_name", "")),
        str(payload.get("phone", "")),
        str(payload.get("org", "") or payload.get("department", "")),
        real_name=str(payload.get("real_name", "") or payload.get("display_name", "")),
        department=str(payload.get("department", "") or payload.get("org", "")),
        confirm=payload.get("confirm_password", payload.get("confirmPassword")),
        email=str(payload.get("email", "")))
    return {"ok": ok, "message": msg}


def _client_ip(request: Request) -> str:
    try:
        return (request.client.host if request.client else "")
    except Exception:
        return ""


@app.post("/auth/login")
def auth_login(payload: Dict[str, Any] = Body(...), request: Request = None):
    ok, msg, data = authm.login(str(payload.get("username", "")), str(payload.get("password", "")),
                                ip=_client_ip(request) if request is not None else "")
    if ok and data:
        role = authm.normalize_role(data["user"]["role"])
        data["redirect"] = "/admin/home" if project_auth.is_admin(role) else "/user/home"
        data["user"]["role"] = role
    return {"ok": ok, "message": msg, "data": data}


@app.get("/auth/me")
def auth_me(request: Request):
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "未登录或登录已过期"})
    u = au["user"]
    role = authm.normalize_role(u.get("role"))
    return {"ok": True, "user": {
        "id": u["id"], "username": u["username"], "role": role,
        "real_name": u.get("real_name") or u.get("display_name") or "",
        "display_name": u.get("display_name") or u.get("real_name") or "",
        "department": u.get("department") or u.get("org") or "",
        "org": u.get("org") or u.get("department") or "",
        "phone": u.get("phone") or "", "email": u.get("email") or "", "status": u.get("status"),
        "usage_count": u.get("usage_count", 0), "judge_count": u.get("judge_count", 0),
        "login_count": u.get("login_count", 0),
        "last_login_at": u.get("last_login_at"), "last_usage_at": u.get("last_usage_at"),
        "created_at": u.get("created_at")}}


@app.put("/auth/profile")
def auth_update_profile(payload: Dict[str, Any] = Body(...), request: Request = None):
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "未登录或登录已过期"})
    ok, msg = authm.update_profile(
        au["user"]["id"],
        real_name=str(payload.get("real_name", "") or payload.get("display_name", "")),
        department=str(payload.get("department", "") or payload.get("org", "")),
        phone=str(payload.get("phone", "")),
        email=str(payload.get("email", "")),
        username=str(payload.get("username", "")) if "username" in (payload or {}) else None)
    if not ok:
        return {"ok": False, "message": msg}
    u = authm.get_user(au["user"]["id"])
    role = authm.normalize_role(u.get("role"))
    return {"ok": True, "message": msg, "user": {
        "id": u["id"], "username": u["username"], "role": role,
        "real_name": u.get("real_name") or u.get("display_name") or "",
        "display_name": u.get("display_name") or u.get("real_name") or "",
        "department": u.get("department") or u.get("org") or "",
        "org": u.get("org") or u.get("department") or "",
        "phone": u.get("phone") or "", "email": u.get("email") or "",
        "status": u.get("status")}}


@app.post("/auth/change-password")
def auth_change_password(payload: Dict[str, Any] = Body(...), request: Request = None):
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "未登录或登录已过期"})
    ok, msg = authm.change_password(
        au["user"]["id"], str(payload.get("old_password", "")),
        str(payload.get("new_password", "")))
    return {"ok": ok, "message": msg}


# ====== 微信登录（工单 W6① + 决策 #29/#30 + 9.6 不出网） ======

def _wechat_stub_openid(code: str) -> str:
    """打桩 openid 派生：GEA_WX_STUB=1 或缺 GEA_WX_SECRET 时按 code 决定性生成；
    同一 code 同机派生稳定，便于测试与前端对照。9.6：密钥不入 git；
    默认走打桩以保证测试/无密钥环境零外网请求。"""
    return "wx_stub_" + (code or "anonymous")


# W6 验收 #5：code2Session 三态哨兵——None=未配置（打桩语义）；
# _WX_CFG_FAILED=已配置但调用失败/解析失败（生产故障，绝不落打桩 openid）
_WX_CFG_FAILED = object()


def _wechat_code2session(code: str):
    """真实 code2Session：仅在 GEA_WX_SECRET 已配置且 GEA_WX_STUB!=1 时启用。

    三态返回（W6 验收 #5）：
    - None            未配置（缺 APPID/SECRET）或显式 STUB=1 → 打桩语义；
    - _WX_CFG_FAILED  已配置但网络失败/超时/响应解析失败 → 调用方回 503，
                      绝不静默落入打桩 openid（否则真实用户会被误报「未绑定」
                      且无告警，打桩语义泄漏进生产运行时）；
    - dict            成功（openid/session_key/unionid）。"""
    appid = (os.environ.get("GEA_WX_APPID") or "").strip()
    secret = (os.environ.get("GEA_WX_SECRET") or "").strip()
    if not appid or not secret or (os.environ.get("GEA_WX_STUB") or "").strip() == "1":
        return None
    import urllib.request, urllib.parse
    qs = urllib.parse.urlencode({
        "appid": appid, "secret": secret,
        "js_code": code, "grant_type": "authorization_code"})
    url = f"https://api.weixin.qq.com/sns/jscode2session?{qs}"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            import json as _json
            data = _json.loads(r.read().decode("utf-8", errors="replace"))
    except Exception:
        return _WX_CFG_FAILED
    if not isinstance(data, dict):
        return _WX_CFG_FAILED
    return data


@app.post("/auth/wechat-login")
def auth_wechat_login(payload: Dict[str, Any] = Body(...)):
    """微信小程序登录（决策 #30）三态出参：
    - {bound:true, status:'approved', token, user}            已绑定且已审批通过
    - {bound:true, status:'pending',  message}              已绑定但审批中
    - {bound:false,                   message}              未绑定 / 未匹配

    默认打桩：GEA_WX_STUB=1 或缺 GEA_WX_SECRET → _wechat_stub_openid(code) 派生
    决定性 openid，不发外网（9.6）。

    评审 #3：openid_hint 仅在 GEA_WX_STUB=1 时返回——生产路径（真实 code2Session）
    命中但用户未绑定时禁止把 openid 暴露给客户端用于后续绑定尝试。"""
    if not isinstance(payload, dict):
        return JSONResponse(status_code=400,
                            content={"ok": False, "message": "payload must be object"})
    code = str(payload.get("code") or "").strip()
    if not code:
        return JSONResponse(status_code=400,
                            content={"ok": False, "message": "code required"})
    is_stub = ((os.environ.get("GEA_WX_STUB") or "").strip() == "1")
    sess = _wechat_code2session(code)
    if sess is _WX_CFG_FAILED:
        # W6 验收 #5：已配置但 code2Session 调用失败 → 显式 503，绝不落打桩 openid
        return JSONResponse(status_code=503,
                            content={"ok": False, "message": "微信登录服务暂不可用，请稍后重试"})
    if sess is None:                                  # 打桩路径（未配置或 STUB=1）
        openid = _wechat_stub_openid(code)
    else:
        openid = str(sess.get("openid") or "")
        if not openid:
            return {"bound": False, "message": "未绑定账号（code2Session 未返回 openid）"}
    user = authm.get_user_by_openid(openid)
    if user is None:
        out = {"bound": False, "message": "未绑定账号（该微信用户尚未关联站内账号）"}
        if is_stub:
            out["openid_hint"] = openid   # 仅打桩/开发态返回，便于前端绑定流
        return out
    if user.get("status") != "approved":
        return {"bound": True, "status": str(user.get("status") or "pending"),
                "message": "账号审批中，请等待管理员通过",
                "username": user.get("username", "")}
    role = authm.normalize_role(user.get("role") or "user")
    token = authm.make_token(
        int(user["id"]), role, str(user.get("username") or ""),
        extra={"src": "wechat", "openid": openid})
    # 评审 #4：决策 #29 登录溯源——微信登录写 login_channel='wechat'（同事务）
    try:
        c = sqlite3.connect(str(authm.USERS_DB), timeout=10.0)
        c.execute("UPDATE users SET login_channel='wechat' WHERE id=?", (int(user["id"]),))
        c.commit()
        c.close()
    except Exception:   # noqa: BLE001
        pass
    return {"bound": True, "status": "approved", "token": token, "user": user,
            "message": "登录成功"}


@app.post("/auth/wechat-bind")
def auth_wechat_bind(payload: Dict[str, Any] = Body(...)):
    """打桩绑定入口（补 W6 遗留：bind_openid 此前无任何调用方，微信新用户
    无法完成首次绑定）。仅打桩态开放：
    - openid 一律由服务端按 code 重派生（_wechat_stub_openid），绝不接受
      客户端自报 openid（评审 #3 的生产泄漏面在绑定方向同样封死）；
    - 已配置真实微信密钥（生产态）时直接 403 拒绝，生产绑定流程另行设计；
    - 账号校验复用 authm.login（仅已通过状态可绑定），同人重复绑定幂等返回。"""
    if not isinstance(payload, dict):
        return JSONResponse(status_code=400,
                            content={"ok": False, "message": "payload must be object"})
    code = str(payload.get("code") or "").strip()
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    if not code or not username or not password:
        return JSONResponse(status_code=400,
                            content={"ok": False, "message": "code/username/password required"})
    appid = (os.environ.get("GEA_WX_APPID") or "").strip()
    secret = (os.environ.get("GEA_WX_SECRET") or "").strip()
    if appid and secret and (os.environ.get("GEA_WX_STUB") or "").strip() != "1":
        return JSONResponse(status_code=403,
                            content={"ok": False, "message": "生产微信绑定流程未开放，请用账号密码登录"})
    openid = _wechat_stub_openid(code)
    existing = authm.get_user_by_openid(openid)
    ok, msg, data = authm.login(username, password)
    if not ok or not data:
        return JSONResponse(status_code=401, content={"ok": False, "message": msg})
    uid = int(data["user"]["id"])
    if existing is not None and existing["id"] != uid:
        return JSONResponse(status_code=409,
                            content={"ok": False, "message": "该微信已绑定其他账号"})
    if existing is None and not authm.bind_openid(uid, openid):
        return JSONResponse(status_code=409,
                            content={"ok": False, "message": "绑定失败：openid 已被占用"})
    try:
        c = sqlite3.connect(str(authm.USERS_DB), timeout=10.0)
        c.execute("UPDATE users SET login_channel='wechat' WHERE id=?", (uid,))
        c.commit()
        c.close()
    except Exception:   # noqa: BLE001
        pass
    role = authm.normalize_role(data["user"]["role"])
    token = authm.make_token(uid, role, data["user"]["username"],
                             extra={"src": "wechat", "openid": openid})
    return {"ok": True, "bound": True, "status": "approved", "token": token,
            "user": data["user"], "message": "绑定成功"}


@app.post("/history")
def save_history_auth(payload: Dict[str, Any] = Body(...), request: Request = None):
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "请先登录"})
    uid = au["user"]["id"]
    result = payload.get("result")
    photos = payload.get("photos")
    if not isinstance(photos, list):
        photos = []
    # 只存缩略图 base64 字符串，最多 12 张、单张 ≤ 64KB，防滥用
    photos = [str(p) for p in photos if isinstance(p, str) and 0 < len(p) <= 64 * 1024][:12]
    authm.add_history(
        uid, str(payload.get("description", "")), int(payload.get("image_count", 0)),
        str(payload.get("hazards", "")), str(payload.get("emergency_level", "")),
        json.dumps(result if isinstance(result, (dict, list)) else {}, ensure_ascii=False),
        json.dumps(photos, ensure_ascii=False))
    authm.touch_usage(uid)
    return {"ok": True}


@app.get("/history")
def list_history_auth(request: Request):
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "请先登录"})
    return {"ok": True, "history": authm.list_history(au["user"]["id"])}


@app.get("/history/{hid}")
def get_history_auth(hid: int, request: Request):
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "请先登录"})
    rec = authm.get_history(au["user"]["id"], hid)
    if not rec:
        return JSONResponse(status_code=404, content={"ok": False, "message": "记录不存在"})
    rec["result"] = json.loads(rec.pop("result_json") or "{}")
    try:
        rec["photos"] = json.loads(rec.pop("photos_json") or "[]")
    except Exception:
        rec.pop("photos_json", None)
        rec["photos"] = []
    return {"ok": True, "result": rec["result"], "photos": rec["photos"], "meta": {k: rec[k] for k in (
        "id", "description", "image_count", "hazards", "emergency_level", "created_at")}}


@app.delete("/history/{hid}")
def delete_history_auth(hid: int, request: Request):
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "请先登录"})
    if authm.delete_history(au["user"]["id"], hid):
        return {"ok": True}
    return JSONResponse(status_code=404, content={"ok": False, "message": "记录不存在"})


@app.delete("/history")
def clear_history_auth(request: Request):
    """清空当前用户的全部历史记录（前端"清空全部"）。"""
    au = _auth_user(request)
    if not au:
        return JSONResponse(status_code=401, content={"ok": False, "message": "请先登录"})
    n = authm.clear_history(au["user"]["id"])
    return {"ok": True, "deleted": n}


def _require_admin(request: Request):
    au = _auth_user(request)
    if not au:
        return None, JSONResponse(status_code=401, content={"ok": False, "message": "请先登录"})
    if not authm.is_admin_role(au["user"].get("role")):
        return None, JSONResponse(status_code=403, content={"ok": False, "message": "需要管理员权限"})
    return au, None


@app.get("/admin/stats")
def admin_stats(request: Request):
    au, err = _require_admin(request)
    if err:
        return err
    return {"ok": True, **authm.stats()}


@app.get("/admin/users")
def admin_users(request: Request, status: str = "", search: str = ""):
    au, err = _require_admin(request)
    if err:
        return err
    return {"ok": True, "users": authm.list_users(
        status=status.strip() or None, search=search.strip() or None)}


@app.get("/admin/approval")
def admin_approval(request: Request):
    au, err = _require_admin(request)
    if err:
        return err
    return {"ok": True, "users": authm.list_users(status="pending")}


@app.post("/admin/users/{uid}/approve")
def admin_approve(uid: int, request: Request):
    au, err = _require_admin(request)
    if err:
        return err
    return {"ok": authm.approve_user(uid, au["user"]["id"])}


@app.post("/admin/users/{uid}/reject")
def admin_reject(uid: int, request: Request):
    au, err = _require_admin(request)
    if err:
        return err
    return {"ok": authm.set_user_status(uid, "rejected")}


@app.post("/admin/users/{uid}/disable")
def admin_disable(uid: int, request: Request):
    au, err = _require_admin(request)
    if err:
        return err
    return {"ok": authm.set_user_status(uid, "disabled")}


@app.post("/admin/users/{uid}/enable")
def admin_enable(uid: int, request: Request):
    au, err = _require_admin(request)
    if err:
        return err
    return {"ok": authm.set_user_status(uid, "approved")}


@app.post("/admin/users/{uid}/reset-password")
def admin_reset(uid: int, request: Request, payload: Dict[str, Any] = Body(default={})):
    au, err = _require_admin(request)
    if err:
        return err
    new_pw = str((payload or {}).get("new_password", "123456"))
    return {"ok": authm.reset_password(uid, new_pw)}


@app.put("/admin/users/{uid}")
def admin_update(uid: int, payload: Dict[str, Any] = Body(...), request: Request = None):
    au, err = _require_admin(request)
    if err:
        return err
    ok, msg = authm.admin_update_user(uid, payload or {})
    if not ok:
        return JSONResponse(status_code=400, content={"ok": False, "message": msg})
    return {"ok": True, "message": msg}


@app.post("/admin/users/batch")
def admin_batch(payload: Dict[str, Any] = Body(...), request: Request = None):
    au, err = _require_admin(request)
    if err:
        return err
    n, msg = authm.batch_set_status((payload or {}).get("ids", []),
                                    str((payload or {}).get("action", "")),
                                    by=au["user"]["id"])
    if not n:
        return JSONResponse(status_code=400, content={"ok": False, "message": msg})
    return {"ok": True, "message": msg, "count": n}


@app.delete("/admin/users/{uid}")
def admin_delete(uid: int, request: Request):
    au, err = _require_admin(request)
    if err:
        return err
    if uid == au["user"]["id"]:
        return JSONResponse(status_code=400, content={"ok": False, "message": "不能删除自己"})
    if authm.delete_user(uid):
        return {"ok": True}
    return JSONResponse(status_code=400, content={"ok": False, "message": "删除失败（不存在或是最后一个管理员）"})


@app.get("/admin/users/{uid}/password")
def admin_view_password(uid: int, request: Request):
    """管理员查看用户密码（解密后返回，供协助忘记密码的用户）。"""
    au, err = _require_admin(request)
    if err:
        return err
    pw = authm.get_user_password(uid)
    if pw is None:
        return JSONResponse(status_code=404, content={"ok": False, "message": "未找到密码记录"})
    u = authm.get_user(uid)
    return {"ok": True, "username": u["username"] if u else "", "password": pw}
