# -*- coding: utf-8 -*-
"""
12_tests/unit/test_w1_static_gates.py - W1 测试地基静态门禁（A2/A3/A5 可判定化）

把工单的 grep 验收转成可独立判定的自动化测试：
- A2：12_tests 全树（含任意扩展名与 .pyc）零命中两条破坏性模式（禁止测试内
  直连/清洗现网 users 库）。模式经运行期拼接构造，避免本文件自身命中。
- A3：引用 /api/v2 的每个测试文件均带 Authorization: Bearer 头构造
  （fixture/helper 统一提供），且无裸调（未传 headers= 的 v2 请求）。
- A5：三文件清单（usability/test_usability_kpis.py、e2e/test_miniapp_pipeline.py、
  e2e/test_v2_1_pipeline.py）在 A3 集合内，且 conftest 提供 users_db/v2_user/
  auth_headers 夹具与 sqlite3.connect 重定向兜底。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
TESTS = ROOT / "12_tests"


def _pat(*parts: str, sep: str = "") -> str:
    """运行期拼接禁用模式：源码/字节码里不出现完整字面量（防自命中、防常量折叠）。"""
    return sep.join(parts)


# A2 两条禁用模式（与工单 grep 逐字一致，运行期构造）
_FORBIDDEN = (
    _pat("DELETE", "FROM", "users", sep=" "),
    _pat("11_runtime", "users.db", sep="/"),
)

# A3 标记（与工单 grep -rln 同款）
V2_MARK = "/api/v2"
_HTTP_VERBS = {"get", "post", "put", "patch", "delete"}


def _all_files():
    for p in sorted(TESTS.rglob("*")):
        if p.is_file():
            yield p


def _py_files():
    for p in sorted(TESTS.rglob("*.py")):
        if p.is_file():
            yield p


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def _rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


# ====== A2 ======

def test_a2_no_destructive_users_db_patterns_anywhere_in_tests():
    """A2：12_tests 全树零命中破坏性模式（含 .pyc 等任意扩展名，等价不限扩展名 grep 复查）。"""
    hits = []
    for p in _all_files():
        try:
            data = p.read_bytes()
        except OSError:
            continue
        for pat in _FORBIDDEN:
            if pat.encode("utf-8") in data:
                hits.append(f"{_rel(p)} 命中模式 {pat!r}")
    assert not hits, "12_tests 存在破坏性直连/清洗现网 users 库的残留：\n" + "\n".join(hits)


def test_a2_source_files_have_no_destructive_sql_or_prod_path():
    """A2 源码面（*.py）双模式分别断言，失败时指明是哪条模式（便于定位）。"""
    for pat in _FORBIDDEN:
        hits = [_rel(p) for p in _py_files() if pat in _text(p)]
        assert not hits, f"模式 {pat!r} 命中: {hits}"


def test_a2_auth_history_regression_file_is_fixture_based():
    """A5 引用面：原 4 处破坏性直连所在文件已改为 fixture/API 建删测试用户。"""
    p = TESTS / "professional" / "test_auth_history.py"
    t = _text(p)
    assert "def test_admin(" in t, "test_auth_history.py 应有 test_admin fixture 建删测试用户"
    for pat in _FORBIDDEN:
        assert pat not in t, f"test_auth_history.py 残留破坏性模式 {pat!r}"
    # 清理走 auth_module API（delete_user 连带清 history/login_logs），不写裸 SQL
    assert "delete_user" in t and "list_users" in t


# ====== A3 ======

def _v2_http_call_nodes(tree: ast.AST, v2names: set) -> list:
    """文件内实际发出的 /api/v2 HTTP 调用点（AST 判定，评审 #12）。"""
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Attribute) or node.func.attr not in _HTTP_VERBS:
            continue
        if not node.args or not _arg_uses_v2(node.args[0], v2names):
            continue
        out.append(node)
    return out


def test_a3_every_v2_referencing_test_file_builds_bearer_header():
    """A3：grep -rln 同款集合内**实际发出 /api/v2 请求**的文件均带
    Authorization: Bearer 头构造（helper/fixture）；仅文本提及 /api/v2 而无
    请求的文件（门禁/静态检查自身）豁免此项，不靠文本包含判定蒙混（评审 #12）。"""
    files = [p for p in _py_files() if V2_MARK in _text(p)]
    names = {_rel(p) for p in files}
    # A5 三文件清单（本轮 grep 实测的 /api/v2 业务测试文件）必须在集合内
    for rel in (
        "12_tests/usability/test_usability_kpis.py",
        "12_tests/e2e/test_miniapp_pipeline.py",
        "12_tests/e2e/test_v2_1_pipeline.py",
    ):
        assert rel in names, f"{rel} 应在 /api/v2 引用集合内，实测集合={sorted(names)}"
    assert names, "12_tests 中应存在引用 /api/v2 的测试文件"
    missing = []
    checked = []
    for p in files:
        try:
            tree = ast.parse(_text(p), filename=str(p))
        except SyntaxError:
            continue
        v2names = _module_v2_const_names(tree)
        if not _v2_http_call_nodes(tree, v2names):
            continue  # 无 /api/v2 请求的文件豁免 Bearer 构造要求（评审 #12）
        checked.append(_rel(p))
        t = _text(p)
        ok = ("auth_headers" in t) or ("Authorization" in t and "Bearer" in t)
        if not ok:
            missing.append(_rel(p))
    assert checked, "应存在实际发出 /api/v2 请求的测试文件"
    assert not missing, f"以下文件发出 /api/v2 请求但未见 Authorization: Bearer 头构造: {missing}"


def _module_v2_const_names(tree: ast.AST) -> set:
    """模块级 NAME = "<含 /api/v2 的字面量>" 归集（支持 f"{{V2_PREFIX}}/..." 写法）。"""
    out = set()
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str) and V2_MARK in node.value.value:
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out.add(t.id)
    return out


def _arg_uses_v2(arg: ast.AST, v2names: set) -> bool:
    for n in ast.walk(arg):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and V2_MARK in n.value:
            return True
        if isinstance(n, ast.Name) and n.id in v2names:
            return True
    return False


def test_a3_no_bare_v2_calls_without_headers():
    """A3 边界：所有 /api/v2 HTTP 调用必须传 headers=，一处不裸调。"""
    bare = []
    for p in _py_files():
        try:
            tree = ast.parse(_text(p), filename=str(p))
        except SyntaxError:
            continue
        v2names = _module_v2_const_names(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Attribute) or node.func.attr not in _HTTP_VERBS:
                continue
            if not node.args or not _arg_uses_v2(node.args[0], v2names):
                continue
            if not any(kw.arg == "headers" for kw in node.keywords):
                bare.append(f"{_rel(p)}:{getattr(node, 'lineno', '?')}")
    assert not bare, f"存在未带 headers= 的 /api/v2 裸调: {bare}"


def test_a3_conftest_provides_isolation_and_bearer_fixtures():
    """A5/A3 夹具面：conftest 提供 users_db（隔离）、v2_user、auth_headers 与连接重定向。"""
    t = _text(TESTS / "conftest.py")
    for name in ("def users_db(", "def v2_user(", "def auth_headers("):
        assert name in t, f"conftest.py 缺少 {name}"
    assert "autouse=True" in t, "users_db 应为 autouse 全量隔离"
    assert "sqlite3.connect" in t, "conftest 应有 sqlite3.connect 重定向兜底"
    # /api/v2 请求经统一 fixture 取头
    assert "Authorization" in t and "Bearer" in t


# ====== 评审 #3：image_refs 硬删仅经 app_v2.release_task_image_refs，测试不得直连 ======

_FORBIDDEN_IMAGE_REF_DELETE = (
    _pat("DELETE", "FROM", "image_refs", sep=" "),
)


def test_a7_no_direct_image_refs_delete_in_tests():
    """评审 #3：未来任务硬删必须走 release_task_image_refs（同时含删行与物理文件
    清理 + pre_count 决策 + is_file 守卫，TOCTOU 收敛在生产侧）；测试内禁止直连
    绕过释放函数。生产侧删行（auth_module.delete_image_refs_for_task）在 13_backend
    不在本门禁扫描范围。门禁自身文件豁免——其文档/注释必然含禁止字面量以说明规则。"""
    SELF_NAME = Path(__file__).name
    hits = []
    for p in _py_files():
        if p.name == SELF_NAME:
            continue   # 门禁自身含字面量描述规则，豁免自匹配
        data = _text(p)
        for pat in _FORBIDDEN_IMAGE_REF_DELETE:
            if pat in data:
                hits.append(f"{_rel(p)} 命中 {pat!r}")
    assert not hits, "12_tests 不得直连 image_refs DELETE，必须经 app_v2.release_task_image_refs：\n" + "\n".join(hits)
