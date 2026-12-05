# -*- coding: utf-8 -*-
"""
12_tests/professional/test_w3_static_contracts.py - W3 静态契约（验收 A1/A6/A7）

可静态判定的契约面（不发 HTTP、不触真实模型）：
- A1 DDL 幂等与表形：init_db 连跑两次无报错；projects/project_members/
  project_tasks 在位；project_tasks 摘要列（【补缺 #R33】urgency/hazard/
  confidence/risk_level/summary_text/cost_tier/thumb_ref/image_count）齐备且
  owner_uid NOT NULL 无 DEFAULT；role 判定唯一入口（grep "role ==|role in"
  13_backend 全树仅命中 project_auth.py 作下限 + AST Compare 级检测堵住
  row["role"] == 下标式漏网【评审2#R8/R10】；get_project_role/require_project/
  require_project_admin 各只定义一次且都在 project_auth.py）
- A6 「响应不扫 17_运行数据/tasks 盘」（代码评审点）：list_project_tasks 函数体
  AST 无任何文件 I/O 调用、不引用 task_identity/_task_json_path 兜底、非常量
  触及任务盘目录——读 project_tasks 索引是唯一取数面
- A7 取舍登记：project_auth.py 头部【后续票登记】同时登记 delete_user 级联
  （决策 #24）与 admin 治理接口（决策 #25）为「本期不做」的后续票；restore/
  治理接口在 project_routes.py 同步标注后续票

guard 挂载（A2「18+N 条全部经 _auth_v2+_require_task_access」）由
professional/test_auth_coverage.py 与 test_w1_auth_gate_contract.py 判定，
本文件不重复。
"""
from __future__ import annotations
import ast
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BACKEND = ROOT / "13_backend"
PROJECT_AUTH = BACKEND / "project_auth.py"
PROJECT_ROUTES = BACKEND / "project_routes.py"

# 项目任务摘要列（【补缺 #R33】，W5 迁移票回填；建列留空、禁止猜值）
_SUMMARY_COLS = ("urgency", "hazard", "confidence", "risk_level",
                 "summary_text", "cost_tier", "thumb_ref", "image_count")


def _backend_py_files():
    return sorted(p for p in BACKEND.rglob("*.py") if "__pycache__" not in p.parts)


# ====== A1：DDL 幂等 + 表形 + role 判定唯一入口 ======

def test_a1_init_db_idempotent_and_project_tasks_ddl(users_db):
    """init_db 连跑两次无报错（幂等）；三表在位；project_tasks 表形符合
    【补缺 #R33】：八个摘要列齐备、owner_uid NOT NULL 且无 DEFAULT。"""
    am = sys.modules.get("auth_module")
    assert am is not None, "conftest 应已装载 auth_module"
    am.init_db()
    am.init_db()
    conn = sqlite3.connect(str(users_db))
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"projects", "project_members", "project_tasks"} <= names, sorted(names)
        info = {r[1]: {"type": r[2], "notnull": r[3], "dflt": r[4]}
                for r in conn.execute("PRAGMA table_info(project_tasks)")}
    finally:
        conn.close()
    for col in ("task_id", "project_id", "owner_uid", "status", "created_at", *_SUMMARY_COLS):
        assert col in info, (col, sorted(info))
    assert info["owner_uid"]["notnull"] == 1, info["owner_uid"]
    assert info["owner_uid"]["dflt"] is None, info["owner_uid"]


def _role_compare_hits():
    """AST Compare 级 role 比较检测（评审2#R8/R10）：Compare 任一侧命中
    Name id=='role' / Attribute attr=='role' / Subscript slice 常量=='role'
    即报——堵住 grep "role ==" 抓不住的 row["role"] == 下标式写法。
    豁免面=project_auth.py 全文 + auth_module 的 normalize_role/is_admin_role
    函数体（角色归一化/判定的唯一自留地）。"""
    allow = {"project_auth.py": None,
             "auth_module.py": {"normalize_role", "is_admin_role"}}
    hits = []
    for p in _backend_py_files():
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        fn_of = {}
        for fn in [n for n in ast.walk(tree)
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            for sub in ast.walk(fn):
                fn_of.setdefault(id(sub), fn.name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            touch = False
            for o in [node.left] + list(node.comparators):
                for n in ast.walk(o):
                    if isinstance(n, ast.Name) and n.id == "role":
                        touch = True
                    elif isinstance(n, ast.Attribute) and n.attr == "role":
                        touch = True
                    elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) \
                            and n.slice.value == "role":
                        touch = True
            if not touch:
                continue
            p_allow = allow.get(p.name, set())
            if p_allow is None:
                continue
            fn = fn_of.get(id(node), "<module>")
            if fn in p_allow:
                continue
            hits.append(f"{p.name}:{node.lineno} in {fn}")
    return hits


def test_a1_role_compare_only_in_project_auth():
    """A1：grep "role ==|role in" 13_backend 全树（递归，含子目录）仅命中
    project_auth.py（下限）；AST Compare 级检测（Name/Attribute/Subscript 命中
    role）除豁免面外零命中（评审2#R8/R10）；且 get_project_role/require_project/
    require_project_admin 各只定义一次、全部在 project_auth.py（权限唯一入口
    不旁落）。"""
    pat = re.compile(r"role ==|role in")
    hits = []
    for p in _backend_py_files():
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                hits.append(f"{p.name}:{i}")
    assert hits, "13_backend 应有 project_auth.py 承载角色判定"
    assert all(h.startswith("project_auth.py:") for h in hits), hits
    assert _role_compare_hits() == [], _role_compare_hits()

    entry_defs = {"get_project_role": [], "require_project": [], "require_project_admin": []}
    for p in _backend_py_files():
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node.name in entry_defs:
                entry_defs[node.name].append(p.name)
    for name, files in entry_defs.items():
        assert files == ["project_auth.py"], (name, files)


# ====== A6：列表实现只读索引（代码评审点转可判定） ======

def _fn_node(path: Path, fn_name: str) -> ast.FunctionDef:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == fn_name:
            return node
    raise AssertionError(f"{path.name} 未找到函数 {fn_name}")


def test_a6_list_project_tasks_reads_index_only_no_disk_io():
    """GET /projects/{pid}/tasks 的实现（project_auth.list_project_tasks）不扫盘：
    函数体内无任何文件 I/O 调用、不走 task_identity/_task_json_path 盘兜底、
    字符串常量不触及任务盘目录；取数只经 project_tasks 索引 SQL（决策 #12）。"""
    fn = _fn_node(PROJECT_AUTH, "list_project_tasks")
    doc_node = None
    if fn.body and isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant):
        doc_node = fn.body[0].value   # 文档字符串节点（允许描述「不扫盘」口径）
    called = set()
    consts = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                called.add(f.id)
            elif isinstance(f, ast.Attribute):
                called.add(f.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node is not doc_node:
            consts.append(node.value)
    io_names = {"open", "read_text", "read_bytes", "write_text", "write_bytes",
                "listdir", "scandir", "glob", "iterdir", "exists", "is_file",
                "is_dir", "stat", "loads", "load",
                "_task_json_path", "task_identity"}   # 盘兜底入口同样禁入列表实现
    assert not (called & io_names), sorted(called & io_names)
    # 常量面：除文档字符串外不得出现盘路径
    disk_consts = [s for s in consts if "17_运行数据" in s]
    assert not disk_consts, disk_consts
    assert any("project_tasks" in s for s in consts), "取数应走 project_tasks 索引 SQL"


# ====== A7：取舍登记（后续票） ======

def test_a7_tradeoffs_registered_as_later_tickets():
    """A7：delete_user 级联（决策 #24）与 admin 治理接口（决策 #25）在
    project_auth.py 头部【后续票登记】标注「本期不做」的后续票；restore/治理
    接口在 project_routes.py 同步标注后续票。"""
    text = PROJECT_AUTH.read_text(encoding="utf-8")
    start = text.find("【后续票登记")
    assert start != -1, "project_auth.py 应有【后续票登记】段"
    end = text.find('"""', start)
    assert end != -1
    section = text[start:end]
    assert "delete_user" in section and "级联" in section, section
    assert "决策 #24" in section, section
    assert "admin" in section and "治理接口" in section, section
    assert "决策 #25" in section, section
    assert section.count("本期不做") >= 2, section
    routes_text = PROJECT_ROUTES.read_text(encoding="utf-8")
    assert "后续票" in routes_text, "project_routes.py 应同步登记 restore/治理后续票"
