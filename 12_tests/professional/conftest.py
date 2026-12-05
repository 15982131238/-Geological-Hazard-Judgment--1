# -*- coding: utf-8 -*-
"""
12_tests/professional/conftest.py（目录级）- 非 pytest 目标参数的「指向修正」钩子

背景（与工程根 conftest.py 同款思路，工单 W5 门禁实测）：本目录含 **Node 函数级
runner** `_w6_js_runner.js`（由 test_minipapp_boundaries.py::test_a4_a3_js_function_level_runner
以 subprocess 调用，覆盖 result/api 与 W5 新增的 levels/地图/缓存/can_manage 等
函数级断言）。它不是、也不该是 pytest 目标：pyproject 的
`testpaths=["12_tests"]` + `python_files=["test_*.py"]` 决定了 pytest 只收集
`test_*.py`；把该 .js 路径显式喂给 pytest 会直接

    ERROR: not found: ...\\12_tests\\professional\\_w6_js_runner.js
    (no match in any of [<Dir professional>])

并让整批测试 **0 收集**（工作流/门禁若把「本次改动过、且位于 12_tests 下的文件」
原样当作 pytest 目标，就会踩到这个坑）。

本钩子只做一件事（pytest_configure，早于收集）：把「12_tests/professional 树下
真实存在、但**不是 .py**」的收集参数，改写为**同目录中实际引用它的 pytest 用例
文件**（引用检测 = 该 `.py` 文本包含该文件名），并把改写结果打印出来；找不到
引用者时**保留原参数**，让 pytest 照常报 not found（不静默吞掉）。

边界与保证：
- 对正常收集参数零行为变化：目录、`test_*.py`、`::选择段`、`[参数段]` 一律不动；
- **不跳过、不弱化任何用例**：改写后执行的是真正消费该文件的用例文件（本例即
  test_minipapp_boundaries.py，runner 仍被 Node 真跑并由 pytest 断言 31 项 check）；
- 只对「1) 后缀非 .py 2) 文件确实存在 3) 位于本目录树下」三个条件同时成立的参数生效。
"""
from __future__ import annotations

from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _references(py_file: Path, name: str) -> bool:
    try:
        return name in py_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _repair_non_py_arg(arg: str) -> str:
    """非 .py 且存在于本目录树下的收集参数 → 改写为引用它的 test_*.py（含选择段）。"""
    if not arg or arg.startswith("-"):
        return arg
    base, sq, srest = arg.partition("[")
    strpath, *names = base.split("::")
    p = Path(strpath)
    if p.suffix.lower() in ("", ".py"):
        return arg            # 目录 / .py 目标：一律不动
    try:
        if not p.is_file():
            return arg        # 不存在：按原样报错
        inside = _HERE in p.resolve().parents
    except OSError:
        return arg
    if not inside:
        return arg
    refs = sorted(q for q in _HERE.rglob("test_*.py") if _references(q, p.name))
    if not refs:
        return arg
    try:                       # 写成相对当前工作目录的路径（与工程根 conftest 同口径）
        target = refs[0].relative_to(Path.cwd())
    except ValueError:
        target = refs[0]
    return target.as_posix() + "".join("::" + n for n in names) + (sq + srest if sq else "")


def pytest_configure(config) -> None:
    args = getattr(config, "args", None)
    if not args:
        return
    original = list(args)
    repaired = [_repair_non_py_arg(a) for a in original]
    changed = [(a, b) for a, b in zip(original, repaired) if a != b]
    if not changed:
        return
    args[:] = repaired
    # 终端 reporter 在 pytest_configure 阶段尚未就绪（get_terminal_writer 会断言失败），
    # 故改写说明直接写 stderr（可见且不干扰收集）
    import sys as _sys
    _sys.stderr.write(
        "[conftest 指向修正] 非 pytest 目标已改写为引用它的用例文件（不跳过用例）："
        + "; ".join(f"{a} -> {b}" for a, b in changed) + "\n")
    _sys.stderr.flush()
