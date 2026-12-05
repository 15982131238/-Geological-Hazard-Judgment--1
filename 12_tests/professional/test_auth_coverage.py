# -*- coding: utf-8 -*-
"""
12_tests/professional/test_auth_coverage.py - /api/v2 鉴权覆盖门（门禁预置）

动态枚举 13_backend 下挂 /api/v2 的全部路由（当前 app_v2.py 实测 18 条；
W3/W4 新增的 project_routes.py、invite_routes.py 落地即自动纳入——按目录
全量扫描 + 源/运行时双向对账，不写死文件清单），断言每条路由经过
_auth_v2 + _require_task_access（函数命名依据方案 7.3 接口契约）。

门禁预置语义（W1）：
- _auth_v2 / _require_task_access 现尚未在 13_backend 定义（W2/W3 落地挂载，
  见方案 7.3），挂载校验处于预置态：路由发现、源/运行时一致性、guard 契约
  与排他校验逐条过检全部生效，每条路由都经本门禁登记并绑定契约 guard 对；
- 转实触发（任一 REQUIRED_GUARD 名在 13_backend 出现——def 或任意引用，
  含装配点挂载，不只看 def 所在目录）即视为挂载批落地，两条 guard 的真实
  挂载断言即刻全量强制：每条路由必须同时挂 _auth_v2 与 _require_task_access，
  只挂一条即红；只出现一条 = 契约破坏，直接红。预置态下逐条用例显式断言
  「两条 guard 均未出现」，不会以恒真断言冒充已校验。
  本文件无需随 W2/W3 返工。

挂载形态支持（与方案 7.3 对齐，评审 #11/#13）：
- handler/装饰器内引用（含 Depends(_auth_v2) 写在路由装饰器）；
- 装配点级挂载：APIRouter(dependencies=[Depends(_auth_v2), ...]) 或
  app.include_router(router, dependencies=[...])，沿 APIRouter 赋值名回溯；
- 中间件统一挂载不在识别范围（AST 无法归因到单条路由），会按缺挂载红——
  W2/W3 请用上述两种形态之一挂 guard，勿只挂中间件。

已知边界（fail-closed，不会静默漏检）：
- f-string 路径（JoinedStr）不被源码扫描识别，但源/运行时对账会显式红，
  逼人补扫描器而非漏门禁；
- _KNOWN_AUTH_NAMES 排他断言只覆盖已知鉴权入口名（改名/新增的鉴权函数
  不会被排他断言捕获），但「武装后必须引用两条契约 guard」的断言兜底。

所有 /api/v2 请求携带 Authorization: Bearer 头（conftest 的 auth_headers
fixture 统一提供）。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Set, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

V2_PREFIX = "/api/v2"
GUARD_AUTH = "_auth_v2"
GUARD_ACCESS = "_require_task_access"
REQUIRED_GUARDS: Tuple[str, ...] = (GUARD_AUTH, GUARD_ACCESS)
# 13_backend 现存/曾出现过的鉴权入口名（V1 的 _auth_user/_require_admin 在 app.py）。
# /api/v2 路由只允许挂契约 guard 对，挂到其他名字即为契约破坏。
# 覆盖面说明（评审 #11）：排他断言只对下列已知名生效；改名/新增的鉴权函数名
# 不在其内（不会被排他断言捕获），由「武装后必须引用 REQUIRED_GUARDS」兜底。
_KNOWN_AUTH_NAMES = set(REQUIRED_GUARDS) | {"_auth_user", "_require_admin"}
_HTTP_METHODS = ("get", "post", "put", "patch", "delete")
_METHOD_VERBS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
# W1 实测 app_v2.py 挂 18 条（方案 7.2 契约只增不减）；新路由文件落地后数量只会增加
_SURFACE_FLOOR = 18


class V2Route(NamedTuple):
    method: str
    path: str
    handler: str
    file: str
    node: ast.AST
    # 装配点级挂载（APIRouter/include_router 的 dependencies=）回溯到本路由的鉴权名
    mount_names: frozenset = frozenset()


def _route_files() -> List[Path]:
    """13_backend 下全部源文件（含 W3/W4 将新增的 project_routes.py、invite_routes.py）。"""
    base = ROOT / "13_backend"
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _join(prefix: str, path: str) -> str:
    if path.startswith("/api/"):
        return path
    if not path.startswith("/"):
        path = "/" + path
    return (prefix.rstrip("/") + path) if prefix else path


def _merge_prefix(prefixes: Dict[str, str], name: str, prefix: str) -> None:
    """前缀合并非空优先（评审 #3）：`router = APIRouter()` 的空前缀占位不得
    盖掉随后 `include_router(router, prefix="...")` 的非空前缀；已持非空前缀时
    后到的值（含空值）不再覆盖。"""
    if name not in prefixes or (not prefixes[name] and prefix):
        prefixes[name] = prefix


def _names_in_ast(node: ast.AST) -> Set[str]:
    names: Set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            names.add(n.id)
        elif isinstance(n, ast.Attribute):
            names.add(n.attr)
    return names


def _dep_auth_names(call_node: ast.Call) -> Set[str]:
    """APIRouter(...)/include_router(..., dependencies=[...]) 里的鉴权名
    （装配点级挂载识别，评审 #13）。"""
    for kw in call_node.keywords:
        if kw.arg == "dependencies":
            return _names_in_ast(kw.value) & _KNOWN_AUTH_NAMES
    return set()


def _routes_in_source(src: str, filename: str) -> List[V2Route]:
    """从单个源文件解析出挂在 /api/v2 的路由（router 前缀 / include_router
    前缀 / 直挂），并回溯装配点级 dependencies= 挂载。"""
    tree = ast.parse(src, filename=filename)
    # router 前缀：X = APIRouter(prefix="...") ；以及 include_router(X, prefix="...")
    prefixes: Dict[str, str] = {}
    router_deps: Dict[str, Set[str]] = {}

    def _add_deps(name: str, names: Set[str]) -> None:
        if names:
            router_deps.setdefault(name, set()).update(names)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            fn = node.value.func
            if isinstance(fn, ast.Name) and fn.id == "APIRouter":
                prefix = ""
                for kw in node.value.keywords:
                    if kw.arg == "prefix" and isinstance(kw.value, ast.Constant):
                        prefix = kw.value.value or ""
                deps = _dep_auth_names(node.value)
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        _merge_prefix(prefixes, t.id, prefix)
                        _add_deps(t.id, deps)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "include_router" and node.args:
            arg = node.args[0]
            deps = _dep_auth_names(node)
            for kw in node.keywords:
                if kw.arg == "prefix" and isinstance(kw.value, ast.Constant) and isinstance(arg, ast.Name):
                    _merge_prefix(prefixes, arg.id, kw.value.value or "")
            if isinstance(arg, ast.Name):
                _add_deps(arg.id, deps)

    routes: List[V2Route] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            if dec.func.attr not in _HTTP_METHODS:
                continue
            if not dec.args or not isinstance(dec.args[0], ast.Constant):
                continue
            path = dec.args[0].value
            if not isinstance(path, str):
                continue
            base = dec.func.value
            if path.startswith("/api/"):
                full = path
            elif isinstance(base, ast.Name) and base.id in prefixes:
                full = _join(prefixes[base.id], path)
            else:
                continue
            if full.startswith(V2_PREFIX):
                mount = frozenset(router_deps.get(base.id, ())) if isinstance(base, ast.Name) else frozenset()
                routes.append(V2Route(dec.func.attr.upper(), full, node.name, filename, node, mount))
    return routes


def _discover_source_routes() -> List[V2Route]:
    out: List[V2Route] = []
    for f in _route_files():
        out.extend(_routes_in_source(f.read_text(encoding="utf-8"), f.name))
    return out


def _guard_presence() -> Dict[str, List[str]]:
    """REQUIRED_GUARD 名在 13_backend 的出现位置：def 或任意引用（含装配点挂载）。

    转实触发（评审 #13a）：不只看 def 所在目录——任一 guard 名被 13_backend
    源码引用（如 router 级 dependencies=[Depends(_auth_v2)]，或 guard 定义在
    13_backend 之外但被路由引用）即视为挂载批已启动，避免门禁永不转实。"""
    present: Dict[str, List[str]] = {}
    for f in _route_files():
        tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
        for node in ast.walk(tree):
            hit = tag = None
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in REQUIRED_GUARDS:
                hit, tag = node.name, f"def@{f.name}:{getattr(node, 'lineno', '?')}"
            elif isinstance(node, ast.Name) and node.id in REQUIRED_GUARDS:
                hit, tag = node.id, f"ref@{f.name}:{getattr(node, 'lineno', '?')}"
            elif isinstance(node, ast.Attribute) and node.attr in REQUIRED_GUARDS:
                hit, tag = node.attr, f"ref@{f.name}:{getattr(node, 'lineno', '?')}"
            if hit:
                present.setdefault(hit, []).append(tag)
    return present


def _auth_names_in(fn_node: ast.AST) -> Set[str]:
    return _names_in_ast(fn_node) & _KNOWN_AUTH_NAMES


def _guard_obligation(route: V2Route) -> Tuple[str, ...]:
    """路由→契约 guard 对映射：全部 /api/v2 路由零豁免，一律经 _auth_v2+_require_task_access。"""
    assert route.path.startswith(V2_PREFIX), route.path
    return REQUIRED_GUARDS


# 收集期完成发现，供逐条参数化；解析失败会在收集期即报错（不会静默漏检）
_ROUTES = _discover_source_routes()


@pytest.fixture(scope="module")
def gate_app():
    """与兄弟测试同款 importlib 方式装载 app.py，取 FastAPI 运行时路由表。"""
    from importlib import util as _u
    spec = _u.spec_from_file_location("app_gate", str(ROOT / "13_backend" / "app.py"))
    mod = _u.module_from_spec(spec)
    sys.modules["app_gate"] = mod
    spec.loader.exec_module(mod)
    return mod.app


@pytest.fixture(scope="module")
def runtime_v2_routes(gate_app) -> Set[Tuple[str, str]]:
    out: Set[Tuple[str, str]] = set()
    for r in gate_app.routes:
        path = getattr(r, "path", "")
        methods = getattr(r, "methods", None) or set()
        if path.startswith(V2_PREFIX):
            for m in methods & _METHOD_VERBS:
                out.add((m, path))
    return out


def test_source_and_runtime_route_sets_agree(runtime_v2_routes):
    """源码扫描与 FastAPI 运行时路由表双向对账：扫描器漏检/多检都会红，
    新路由文件（含任何写法）落地后若扫描不到会在这里显式失败而非静默漏门禁。"""
    src = {(r.method, r.path) for r in _ROUTES}
    assert src == runtime_v2_routes, (
        f"源码扫描与运行时不一致：仅源码有 {sorted(src - runtime_v2_routes)}；"
        f"仅运行时有 {sorted(runtime_v2_routes - src)}"
    )


def test_v2_route_surface_floor(runtime_v2_routes):
    """W1 实测 18 条（app_v2.py）；方案 7.2 契约只增不减，防扫描器塌缩成空集假绿。"""
    assert len(runtime_v2_routes) >= _SURFACE_FLOOR, sorted(runtime_v2_routes)


def test_guard_arming_state_is_contractual():
    """两条 guard 必须同批落地：只出现一条（def 或引用）= 契约破坏，直接红。
    转实触发不只看 def 所在目录（评审 #13a）。"""
    present = _guard_presence()
    if len(present) == 1:
        only = sorted(present)[0]
        pytest.fail(
            f"13_backend 只出现 {only}（{present[only]}），契约要求 {GUARD_AUTH}+{GUARD_ACCESS} "
            f"同批落地；请在同一批改动里补齐另一条并挂到全部 /api/v2 路由"
        )


def test_scanner_covers_future_route_files():
    """W3/W4 的 project_routes.py、invite_routes.py 落地即自动纳入：
    扫描按 13_backend 目录全量进行，路由写法（APIRouter 前缀 / 直挂 /
    APIRouter()+include_router(prefix=...) 混写）均可解析（评审 #3）。"""
    synth_router = (
        'from fastapi import APIRouter\n'
        'router = APIRouter(prefix="/api/v2", tags=["v2"])\n'
        '@router.post("/projects")\n'
        'async def create_project(payload):\n'
        '    return payload\n'
        '@router.get("/projects/{project_id}")\n'
        'async def get_project(project_id: str):\n'
        '    return {}\n'
    )
    synth_direct = (
        'from fastapi import FastAPI\n'
        'app = FastAPI()\n'
        '@app.post("/api/v2/invitations/{code}/accept")\n'
        'async def accept_invitation(code: str):\n'
        '    return {}\n'
    )
    # 第三种常见写法（评审 #3）：APIRouter() 无前缀 + include_router 带前缀，
    # 空前缀占位不得把路由静默判为非 /api/v2
    synth_mixed = (
        'from fastapi import APIRouter, FastAPI\n'
        'router = APIRouter()\n'
        '@router.get("/parameter-review")\n'
        'async def get_review():\n'
        '    return {}\n'
        'app = FastAPI()\n'
        'app.include_router(router, prefix="/api/v2")\n'
    )
    # 装配点级挂载（评审 #13）：guard 挂在 APIRouter(dependencies=...) 上
    synth_deps = (
        'from fastapi import APIRouter, Depends\n'
        'from auth_module import _auth_v2, _require_task_access\n'
        'router = APIRouter(prefix="/api/v2",\n'
        '                   dependencies=[Depends(_auth_v2), Depends(_require_task_access)])\n'
        '@router.get("/deps-probe")\n'
        'async def deps_probe():\n'
        '    return {}\n'
    )
    got_router = {(r.method, r.path) for r in _routes_in_source(synth_router, "project_routes.py")}
    assert ("POST", "/api/v2/projects") in got_router
    assert ("GET", "/api/v2/projects/{project_id}") in got_router
    got_direct = {(r.method, r.path) for r in _routes_in_source(synth_direct, "invite_routes.py")}
    assert ("POST", "/api/v2/invitations/{code}/accept") in got_direct
    got_mixed = {(r.method, r.path) for r in _routes_in_source(synth_mixed, "mixed_routes.py")}
    assert ("GET", "/api/v2/parameter-review") in got_mixed, f"混写法漏检: {got_mixed}"
    deps_routes = _routes_in_source(synth_deps, "deps_routes.py")
    assert len(deps_routes) == 1
    assert set(deps_routes[0].mount_names) == set(REQUIRED_GUARDS), deps_routes[0].mount_names


def test_v2_surface_accepts_bearer_token(gate_app, auth_headers):
    """携带 Authorization: Bearer 头的请求不因鉴权被拒（401）；
    不存在的 task 按方案 7.1 统一 404（V2_AUTH=strict 落地后同样成立）。"""
    from fastapi.testclient import TestClient
    client = TestClient(gate_app)
    r = client.get(f"{V2_PREFIX}/analysis-tasks/w1_gate_probe_missing", headers=auth_headers)
    assert r.status_code == 404, (r.status_code, r.text)


@pytest.mark.parametrize("route", _ROUTES, ids=[
    f"{r.file}::{r.handler}({r.method} {r.path})" for r in _ROUTES])
def test_each_v2_route_passes_auth_gate(route: V2Route, runtime_v2_routes):
    """逐条断言每条 /api/v2 路由经过 _auth_v2+_require_task_access。

    预置态（W1）：guard 未落地，本路由已纳入门禁并绑定契约 guard 对，
    且不得挂契约外的鉴权函数；挂载批落地（任一 guard 出现 def 或引用）后
    本断言即刻强制真实挂载，无需改本文件。
    """
    assert (route.method, route.path) in runtime_v2_routes, route
    # 挂载检测兼容两种形态（评审 #11/#13）：handler 内引用 + 装配点 dependencies=
    referenced = _auth_names_in(route.node) | set(route.mount_names)
    stray = referenced - set(REQUIRED_GUARDS)
    assert not stray, (
        f"{route.file}::{route.handler} 挂了契约外的鉴权函数 {sorted(stray)}；"
        f"/api/v2 路由只允许经 {'+'.join(REQUIRED_GUARDS)}"
    )
    present = _guard_presence()
    if set(present) == set(REQUIRED_GUARDS):
        missing = [g for g in REQUIRED_GUARDS if g not in referenced]
        assert not missing, (
            f"{route.file}::{route.handler} ({route.method} {route.path}) "
            f"未挂 {'+'.join(missing)}，须经 _auth_v2+_require_task_access"
        )
    else:
        # 预置态显式断言（评审 #4，替换原恒真式）：两条 guard 均未出现，
        # A4 的真实挂载断言此时尚未武装；任一 guard 单独出现（挂载批不完整）
        # 会在本断言与 test_guard_arming_state_is_contractual 双双红灯。
        assert not present, (
            f"guard 挂载批不完整（13_backend 只出现 {sorted(present)}: {present}），"
            f"契约要求 {GUARD_AUTH}+{GUARD_ACCESS} 同批落地并挂到全部 /api/v2 路由"
        )
