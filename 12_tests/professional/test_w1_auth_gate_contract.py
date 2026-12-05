# -*- coding: utf-8 -*-
"""
12_tests/professional/test_w1_auth_gate_contract.py - W1 A4：鉴权覆盖门的独立判定

对 test_auth_coverage.py（门禁）做独立复核，避免门禁自身漏检假绿：
- 独立 AST 扫描 13_backend 全部 /api/v2 路由（APIRouter 前缀 / include_router
  前缀 / 直挂三种写法均可解析），与门禁模块发现的路由集合双向对账
- 与 app_v2.py 的 FastAPI 运行时路由表对账（源/运行时一致）
- guard 契约：_auth_v2 与 _require_task_access 必须同批落地（0 条或 2 条定义，
  只出现一条 = 契约破坏即红）；挂载批落地后每条路由必须同时引用两条 guard，
  且不得挂契约外鉴权函数；W1 期两条 guard 均未定义时为门禁预置态，本测试亦绿
- 路由面只增不减（当前 app_v2.py 实测 18 条），防扫描器塌缩成空集假绿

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
_STRAY_AUTH_NAMES = {"_auth_user", "_require_admin"}
_HTTP_METHODS = ("get", "post", "put", "patch", "delete")
_METHOD_VERBS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_SURFACE_FLOOR = 18  # W1 实测 app_v2.py 挂 18 条；方案 7.2 契约只增不减

GATE_FILE = ROOT / "12_tests" / "professional" / "test_auth_coverage.py"


class Route(NamedTuple):
    method: str
    path: str
    handler: str
    file: str
    node: ast.AST
    # 装配点级挂载（APIRouter/include_router 的 dependencies=）回溯到本路由的鉴权名
    mount_names: frozenset = frozenset()


def _backend_files() -> List[Path]:
    base = ROOT / "13_backend"
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _join(prefix: str, path: str) -> str:
    if path.startswith("/api/"):
        return path
    if not path.startswith("/"):
        path = "/" + path
    return (prefix.rstrip("/") + path) if prefix else path


def _merge_prefix(prefixes: Dict[str, str], name: str, prefix: str) -> None:
    """前缀合并非空优先（与门禁模块同款，评审 #3）：空前缀占位不得盖掉
    include_router(prefix=...) 的非空前缀。"""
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
    """装配点级挂载（dependencies=）里的鉴权名（与门禁模块同款，评审 #13）。"""
    for kw in call_node.keywords:
        if kw.arg == "dependencies":
            return _names_in_ast(kw.value) & (_STRAY_AUTH_NAMES | set(REQUIRED_GUARDS))
    return set()


def _routes_in_source(src: str, filename: str) -> List[Route]:
    tree = ast.parse(src, filename=filename)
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

    routes: List[Route] = []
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
                routes.append(Route(dec.func.attr.upper(), full, node.name, filename, node, mount))
    return routes


def _discover_all() -> List[Route]:
    out: List[Route] = []
    for f in _backend_files():
        out.extend(_routes_in_source(f.read_text(encoding="utf-8"), f.name))
    return out


def _guard_presence() -> Dict[str, List[str]]:
    """guard 名在 13_backend 的出现位置：def 或任意引用（与门禁模块同款，
    转实触发不只看 def 所在目录，评审 #13）。"""
    present: Dict[str, List[str]] = {}
    for f in _backend_files():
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


def _names_in(fn_node: ast.AST) -> Set[str]:
    return _names_in_ast(fn_node)


_ROUTES = _discover_all()


@pytest.fixture(scope="module")
def v2_router_mod():
    """独立装载 app_v2（无 app.py 全量装配），取运行时 router 路由表。"""
    from importlib import util as _u
    spec = _u.spec_from_file_location("appv2_w1probe", str(ROOT / "13_backend" / "app_v2.py"))
    mod = _u.module_from_spec(spec)
    sys.modules["appv2_w1probe"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def runtime_v2_routes(v2_router_mod) -> Set[Tuple[str, str]]:
    out: Set[Tuple[str, str]] = set()
    for r in v2_router_mod.router.routes:
        path = getattr(r, "path", "")
        methods = getattr(r, "methods", None) or set()
        if path.startswith(V2_PREFIX):
            for m in methods & _METHOD_VERBS:
                out.add((m, path))
    return out


# ====== 门禁存在性（A4 前半句） ======

def test_a4_gate_file_exists_and_parametrizes_every_route():
    assert GATE_FILE.exists(), "test_auth_coverage.py 不存在"
    t = GATE_FILE.read_text(encoding="utf-8")
    for marker in ("test_each_v2_route_passes_auth_gate", "parametrize",
                   GUARD_AUTH, GUARD_ACCESS, "test_source_and_runtime_route_sets_agree"):
        assert marker in t, f"门禁文件缺少 {marker}"


# ====== 发现面：独立扫描 vs 门禁模块 ======

def test_independent_scan_matches_gate_module_discovery():
    """独立扫描与门禁模块发现的路由集合完全一致（防任一侧漏检/多检）。"""
    from importlib import util as _u
    spec = _u.spec_from_file_location("tac_probe_w1", str(GATE_FILE))
    mod = _u.module_from_spec(spec)
    sys.modules["tac_probe_w1"] = mod
    spec.loader.exec_module(mod)

    mine = {(r.method, r.path) for r in _ROUTES}
    theirs = {(r.method, r.path) for r in mod._ROUTES}
    assert mine == theirs, (
        f"独立扫描与门禁发现不一致：仅独立扫描有 {sorted(mine - theirs)}；"
        f"仅门禁有 {sorted(theirs - mine)}")
    assert len(mine) >= _SURFACE_FLOOR, f"路由面塌缩: {sorted(mine)}"


def test_ast_scan_agrees_with_runtime_router(runtime_v2_routes):
    """源码扫描与 FastAPI 运行时路由表双向对账（app_v2 范围）。"""
    src = {(r.method, r.path) for r in _ROUTES if r.file == "app_v2.py"}
    assert src == runtime_v2_routes, (
        f"源码与运行时不一致：仅源码有 {sorted(src - runtime_v2_routes)}；"
        f"仅运行时有 {sorted(runtime_v2_routes - src)}")
    assert len(runtime_v2_routes) >= _SURFACE_FLOOR


def test_scanner_handles_both_route_writings():
    """合成源码：APIRouter(prefix=...) 写法、直挂 app 写法与
    APIRouter()+include_router(prefix=...) 混写法均可被发现（评审 #3）。"""
    synth_router = (
        'from fastapi import APIRouter\n'
        'router = APIRouter(prefix="/api/v2", tags=["v2"])\n'
        '@router.post("/projects")\n'
        'async def create_project(payload):\n'
        '    return payload\n'
    )
    synth_direct = (
        'from fastapi import FastAPI\n'
        'app = FastAPI()\n'
        '@app.get("/api/v2/invitations/{code}")\n'
        'async def get_invitation(code: str):\n'
        '    return {}\n'
    )
    synth_mixed = (
        'from fastapi import APIRouter, FastAPI\n'
        'router = APIRouter()\n'
        '@router.get("/parameter-review")\n'
        'async def get_review():\n'
        '    return {}\n'
        'app = FastAPI()\n'
        'app.include_router(router, prefix="/api/v2")\n'
    )
    got = {(r.method, r.path) for r in _routes_in_source(synth_router, "project_routes.py")}
    assert ("POST", "/api/v2/projects") in got
    got |= {(r.method, r.path) for r in _routes_in_source(synth_direct, "invite_routes.py")}
    assert ("GET", "/api/v2/invitations/{code}") in got
    got |= {(r.method, r.path) for r in _routes_in_source(synth_mixed, "mixed_routes.py")}
    assert ("GET", "/api/v2/parameter-review") in got, f"混写法漏检: {got}"


# ====== guard 契约 ======

def test_guard_defs_all_or_nothing():
    """_auth_v2/_require_task_access 必须同批落地：0 条（W1 预置态）或 2 条；
    只出现一条（def 或引用）= 契约破坏，红（评审 #13：转实触发不只看 def）。"""
    present = _guard_presence()
    assert len(present) in (0, len(REQUIRED_GUARDS)), (
        f"guard 出现不完整: {present}，要求 0 条或 {len(REQUIRED_GUARDS)} 条同批落地")


def test_each_route_satisfies_guard_contract():
    """逐条路由：不得挂契约外鉴权函数；挂载批落地（两条 guard 均已出现）后
    必须同时引用 _auth_v2+_require_task_access（handler 内或装配点 dependencies=）；
    预置态（均未出现）本测试亦绿。"""
    present = _guard_presence()
    enforced = set(present) == set(REQUIRED_GUARDS)
    problems = []
    for r in _ROUTES:
        names = _names_in(r.node) | set(r.mount_names)
        stray = (names & (_STRAY_AUTH_NAMES | set(REQUIRED_GUARDS))) - set(REQUIRED_GUARDS)
        if stray:
            problems.append(f"{r.file}::{r.handler} 挂契约外鉴权函数 {sorted(stray)}")
        if enforced:
            missing = [g for g in REQUIRED_GUARDS if g not in names]
            if missing:
                problems.append(f"{r.file}::{r.handler} ({r.method} {r.path}) 缺 {missing}")
    assert not problems, "\n".join(problems)


def test_every_route_is_registered_in_gate_and_bound_to_guard_pair():
    """每条 /api/v2 路由都被门禁登记（进入 test_auth_coverage 的参数化），且
    契约 guard 对零豁免——真对账（评审 #9）：与门禁模块 _ROUTES（即
    @pytest.mark.parametrize 的参数源）逐条比对，并经门禁的 _guard_obligation
    校验 guard 对绑定；任一路由漏登记/绑错即红。"""
    from importlib import util as _u
    spec = _u.spec_from_file_location("tac_probe_reconcile", str(GATE_FILE))
    mod = _u.module_from_spec(spec)
    sys.modules["tac_probe_reconcile"] = mod
    spec.loader.exec_module(mod)

    assert _ROUTES, "13_backend 未发现任何 /api/v2 路由"
    gate_set = {(r.method, r.path) for r in mod._ROUTES}
    mine = {(r.method, r.path) for r in _ROUTES}
    missing_in_gate = mine - gate_set
    assert not missing_in_gate, (
        f"以下路由未进入门禁参数化（不会被逐条断言）: {sorted(missing_in_gate)}")

    # 门禁 parametrize 的参数源就是 _ROUTES（装饰器直接引用），集合一致即登记一致
    for r in mod._ROUTES:
        obligation = mod._guard_obligation(r)
        assert obligation == mod.REQUIRED_GUARDS, (
            f"{r.file}::{r.handler} 的 guard 对绑定异常: {obligation}")
        assert set(obligation) == {GUARD_AUTH, GUARD_ACCESS}, obligation


# ====== Bearer 探针（A3 行为面 + A4 404 契约） ======

def test_v2_probe_with_bearer_header_missing_task_404(v2_router_mod, auth_headers):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    a = FastAPI()
    v2_router_mod.mount_v2(a)
    client = TestClient(a)
    r = client.get(f"{V2_PREFIX}/analysis-tasks/w1c_probe_missing", headers=auth_headers)
    assert r.status_code == 404, (r.status_code, r.text)
