# -*- coding: utf-8 -*-
"""
12_tests/frontend/test_w4_export_extra_structure.py - W4 ⑧筛选与导出 结构补断言（读静态文件）

与 test_w4_export_static_structure.py / test_web_export_screen.py 互补的三个窄缝
（全部读文件即可判定，零浏览器零出网）：
- 「修改次数|修改历史」在 W4 改动的前端文件（既有检查只覆盖 xlsx 表头——e2e
  test_records_filter_export.py:307——与 W3 三新屏；⑧屏 UI 文本与 W4 触碰的
  index/styles/SW 无人查）
- 令牌不进 URL 的深断言：Blob 取舍不止「无 window.open」（实现方已测）——任何
  查询串构造不得含 token 键、不得拼接 token 进路径；清 token 只允许出现在 401
  登出路径（fetchBlob 绕过 api() 全局拦截的补偿）
- buildQuery 单一来源的结构级收口：恰两处调用（命中数/导出），export.xlsx 拼接
  唯一且直接接 q.toString()——「导出与当前筛选一致」不留旁路查询串
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def _fn_body(src: str, header: str) -> str:
    import re as _re
    m = _re.search(_re.escape(header) + r".*?\n  \}", src, _re.S)
    assert m, f"未找到函数：{header}"
    return m.group(0)


def test_w4_touched_files_no_revision_trace_words():
    for name in ("v2_export.js", "v2_ui.js", "index.html", "styles.css",
                 "geohazard-sw.js", "auth_ui.js"):
        text = _read(name)
        assert "修改次数" not in text and "修改历史" not in text, \
            f"{name} 出现修改痕迹字样（定稿 UI 验收 L252/D16）"


def test_token_never_enters_url_construction():
    src = _read("v2_export.js")
    code_only = "\n".join(l for l in src.splitlines() if not l.strip().startswith("//"))
    # 查询串/路径不得携带令牌（Blob+Bearer 取舍的根因：query token 进历史/代理日志）
    assert "token=" not in code_only, "任何 URL 构造不得含 token 参数"
    assert not re.search(r"['\"]\s*\+\s*window\.__ghzToken", code_only), \
        "令牌不得拼接进任何 URL 字符串（只允许进 Authorization 头）"
    bq = _fn_body(src, "function buildQuery() {")
    assert "token" not in bq, "同参查询构造不得混入 token"
    fb = _fn_body(src, "function fetchBlob(path) {")
    assert "'Authorization': 'Bearer ' + (window.__ghzToken || '')" in fb, \
        "令牌只经 Authorization 头传递"
    # 清 token 仅在 401 登出补偿路径（与 auth_ui 会话口径对齐）
    assert "localStorage.removeItem('ghz_token')" in src
    i_rm = src.index("localStorage.removeItem('ghz_token')")
    i_401 = src.index("st === 401")
    assert i_401 < i_rm <= i_401 + 400, "清 token 必须紧邻 401 判定（不得在别处误清）"


def test_buildquery_single_source_no_bypass_querystring():
    src = _read("v2_export.js")
    # 同参单一来源：恰两处**调用**（命中数 limit=1 / 导出全量；= 前缀排除定义行），
    # 无第三条旁路查询串
    n = src.count("= buildQuery()")
    assert n == 2, f"buildQuery 应恰被命中数与导出两处调用（实际 {n}）"
    assert src.count("export.xlsx?") == 1, "导出 URL 拼接应唯一"
    do = _fn_body(src, "function doExport() {")
    m = re.search(r"export\.xlsx\?' \+ (q\.toString\(\))", do)
    assert m and m.group(1) == "q.toString()", "导出 URL 必须直接使用 buildQuery 结果（同参一致）"
