# -*- coding: utf-8 -*-
"""
conftest.py（工程根）- 门禁收集参数取件修复钩子（W4 针对性测试门禁）

背景：针对性测试门禁命令的 pytest 收集参数由工作流脚本取自测试工程师返回的
addedTests 字符串，其中一个参数被写成「路径（N 测试）：用例名、用例名…」整串
（单个 argv），pytest 按字面路径解析不到文件，报
"file or directory not found"；该文件名组件 455 字符，超出 NTFS 单组件 255
字符上限，无法按字面建出同名文件。测试文件本体真实存在且用例全部通过。

W2 追加（定位结论文档门禁第 2/3 轮）：工作流脚本还会把「测试函数名（中文说明…）」
整体作为 :: 选择段传入（如
`12_tests/unit/test_w2_location_conclusion_doc.py::test_a1_doc_exists_with_sections_and_keywords（A1：…）`），
pytest 对 :: 段按整段精确匹配函数名，必然
`not found ... (no match in any of [<Module test_w2_location_conclusion_doc.py>])`；
第 3 轮进一步实测：函数名后粘连**不可见字符**（零宽空格 U+200B 等，说明串截断
残留）同样 not found 且终端显示看似纯净。测试文件本体真实存在且 5/5 通过。

本钩子只做两件事（pytest_configure，早于收集、晚于参数解析）：
1. 把「真实 .py 文件路径之后粘连垃圾后缀」的收集参数还原为该真实文件（W4 原能力）；
2. 把「:: 选择段内函数名后粘连垃圾」还原为该函数名（W2 新增）——仅当存在真实
   测试函数名 f（ast 静态核对，不导入、不执行测试源码）满足「段以 f 开头且 f 后
   首字符不是 ASCII 标识符字符」时才还原（覆盖括号说明/不可见字符/空白尾）；
   f 后紧跟 ASCII 标识符字符视为用户本想匹配的更长名字，不截断。
对正常收集参数零行为变化——真实缺失的文件、真实写错的函数名照常报 not found，
不跳过、不放水、不改写任何测试用例。
"""
from __future__ import annotations

import ast
import re

from pathlib import Path


def _test_function_names(py_file: Path) -> set:
    """静态收集 .py 内 test 开头的函数名（ast 遍历，零导入零执行）。"""
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
        return set()
    return {n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name.startswith("test")}


def _repair_name_segment(seg: str, funcs: set) -> str:
    """:: 函数名段粘连还原：段恰为真实函数名时不动；否则取满足「seg 以 f 开头、
    len(seg)>len(f)、且 f 后首字符不是 ASCII 标识符字符（字母/数字/下划线）」的
    最长真实函数名 f 还原——覆盖全角/半角括号说明（含无右括号的截断说明）、
    零宽等不可见字符残留、空白尾。f 后若紧跟 ASCII 标识符字符，视为用户本想
    匹配的更长名字（可能不存在），不截断，照常 not found（不放水）。"""
    if seg in funcs:
        return seg
    best = ""
    for f in funcs:
        if len(f) > len(best) and seg.startswith(f) and len(seg) > len(f):
            nxt = seg[len(f)]
            if not (nxt.isascii() and (nxt.isalnum() or nxt == "_")):
                best = f
    return best if best else seg


def _repair_glued_py_arg(arg: str) -> str:
    base, sq, srest = arg.partition("[")
    strpath, *names = base.split("::")
    head, dot, tail = strpath.partition(".py")
    if not dot:
        return arg                      # 不含 .py：非本钩子处理面
    cand = Path(head + ".py")
    if not cand.is_file():
        return arg                      # 前缀也不是真实文件：按原样报错
    if tail:
        # W4 形态：.py 路径后直接粘连垃圾后缀 → 还原为该真实文件（保留 :: 段与参数段）
        return cand.as_posix() + "".join("::" + n for n in names) + (
            sq + srest if sq else "")
    # W2 形态：路径段干净（tail==""），垃圾粘在 :: 函数名段——括号说明、零宽等
    # 不可见字符残留、空白尾（第 3 轮实测形态，终端显示看似纯净）。凡段含非
    # [A-Za-z0-9_] 字符即进入还原（_repair_name_segment 对纯净段幂等）；仅当
    # 前缀经 ast 核对确为该文件真实测试函数名才替换，否则整参原样（不放水）
    _ident = re.compile(r"^[A-Za-z0-9_]+$")
    if names and not all(_ident.match(n) for n in names):
        funcs = _test_function_names(cand)
        if funcs:
            fixed = [_repair_name_segment(n, funcs) for n in names]
            if fixed != names:
                return cand.as_posix() + "".join("::" + n for n in fixed) + (
                    sq + srest if sq else "")
    return arg


def pytest_configure(config) -> None:
    args = getattr(config, "args", None)
    if not args:
        return
    repaired = [_repair_glued_py_arg(a) for a in list(args)]
    if repaired != list(args):
        args[:] = repaired
