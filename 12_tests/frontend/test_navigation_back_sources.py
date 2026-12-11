# -*- coding: utf-8 -*-
"""12_tests/frontend/test_navigation_back_sources.py — 返回路径契约门禁

背景：
  历史上各返回按钮各自硬编码目标（`go('projects')` / `go('p/x/map')`），从不同
  入口进来都跳到同一处。20261211 统一为「导航来源栈」：auth_ui.js 在唯一路由
  入口 go() 上记录来路，返回按钮走 window.__ghzNavBack()，目标优先级为
  显式来源 > 栈顶 > 兜底。

为什么分两层（20261211 独立审查的教训）：
  本文件首版只做文本匹配，结果两个用户必然踩到的缺陷在测试全绿的情况下上线：
    ① 返回仍经 go() 压栈，「点位记录 ⇄ 结果页」来回跳、永远回不到地图；
    ② 刷新页面后 ROUTE 初值 'judge' 被当作来路入栈，首按 ← 跳到项目列表。
  所以这里不再只看「代码里有没有某个标识符」：

  行为层（真的执行）：用 Node 运行从 auth_ui.js 原样抽出的栈逻辑，断言
    连续返回能一路回到地图、刷新后首按走兜底、登出后栈清空。
  结构层（文本）：先剥掉注释与字符串字面量再判定，防止「加一行注释」绕过；
    找不到绑定直接失败而不是 skip。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "14_miniapp" / "static"
AUTH_UI_PATH = STATIC / "auth_ui.js"
AUTH_UI = AUTH_UI_PATH.read_text(encoding="utf-8")

# (文件, 按钮 id, 兜底路由里应出现的上级页面片段)
# 这些按钮的语义是「回到来处」，必须经 __ghzNavBack（只消费栈、不压栈）。
BACK_BUTTONS = [
    ("v2_map.js", "ptBack", "/map"),
    ("v2_map.js", "recBack", "/map"),
    ("v2_capture.js", "capBack", "/map"),
    ("v2_invite.js", "invBack", "/members"),
    ("v2_invite.js", "invDeniedBack", "/members"),
    ("v2_members.js", "memBack", "/map"),
    ("v2_edit.js", "editBack", "/result/"),
    ("v2_edit.js", "editDeniedBack", "/result/"),
    ("v2_edit.js", "editCancel", "/result/"),      # 「取消」语义等同返回
    ("v2_result.js", "resBack", "/records/"),
]

# 刻意不走来路栈的返回按钮，及其设计理由。写在这里是为了让豁免可见、可审。
# 新增返回按钮时必须有归属：要么进上面的列表，要么在这里登记理由。
EXPLICIT_TARGET_BUTTONS = {
    ("v2_export.js", "expBack"): "查询中心是项目地图的子视图，← 固定回地图（设计目标位）",
    ("v2_members.js", "memBackProjects"): "文案即目标：「返回我的项目」，固定去项目列表",
    ("v2_invite.js", "inotBack"): "文案即目标：「返回我的项目」，固定去项目列表",
    ("v2_ui.js", "projBack"): "文案即目标：「返回我的项目」，固定去项目列表",
    ("auth_ui.js", "histBackBtn"): "不走路由，只调用页内渲染函数 renderHistoryPage()",
}

# 由 URL 显式来源决定目标、不读来路栈的按钮：地图页 ←
# （from=export 回查询中心，否则回项目列表）。它不是「固定目标」，
# 所以单独用 test_map_back_honors_explicit_from_export 断言 backTo 依赖 from。
SOURCE_AWARE_BUTTONS = {("v2_map.js", "mapBack")}


# ============================================================ 工具

def _extract_function(src: str, header_pattern: str) -> str:
    """按花括号配对取出函数/赋值体，返回「去注释、保留字符串内容」的原文片段。

    配对在 `blanks` 文本上做：它与去注释版逐字符等长，只是每个字符串字面量
    被替换成等长的空格，因此字符串里的 "{" "}" 不会干扰配对，而下标可以
    直接用于去注释版，截出的就是带字符串内容的原文片段。
    """
    kept = _scan_js(src, mode="keep")
    blanks = _scan_js(src, mode="blank")
    assert len(kept) == len(blanks), "内部错误：占位文本与去注释文本不等长"
    # 函数头要在 kept 里找：blanks 把字符串内容换成了空格，$('ptBack') 会变成
    # $('       ')，在它上面匹配按钮名必然失败。两份文本等长，下标通用。
    m = re.search(header_pattern, kept)
    assert m, f"未找到：{header_pattern}"
    start = blanks.find("{", m.end() - 1)
    assert start >= 0
    depth = 0
    for i in range(start, len(blanks)):
        if blanks[i] == "{":
            depth += 1
        elif blanks[i] == "}":
            depth -= 1
            if depth == 0:
                return kept[start:i + 1]
    raise AssertionError(f"花括号未配对：{header_pattern}")


def _strip_js_comments_and_strings(body: str) -> str:
    """去掉注释，字符串字面量替换成空串——只留下真正的代码。"""
    return _scan_js(body, mode="drop")


_SCAN_JS_KEEP_CASES = [
    ("$('expBack').onclick = function () {};", ["'expBack'"], []),
    ("var a = 'it\\'s ok'; var b = 1;", ["'it\\'s ok'"], []),
    ("var p = 'p/' + pid + '/map';", ["'p/'", "'/map'"], []),
    ('var s = "has // inside"; var t = 2;', ['"has // inside"'], []),
    ("var y = `tpl ${x} tail`; var z = 3;", ["`tpl ${x} tail`"], []),
    ("var w = 'a\\\\'; var v = 4;", ["'a\\\\'"], []),
    ("var u = 'x'; /* c */ var w2 = 'y';", ["'x'", "'y'"], []),
    ("var line = 'a'; // trailing\nvar next = 'b';", ["'a'", "'b'"], ["trailing"]),
    ("// $('fakeBack').onclick = f;\nvar real = 1;", [], ["fakeBack"]),
    ("/* $('ghostBack') */ var q = $('ptBack');", ["'ptBack'"], ["ghostBack"]),
    # 正则字面量：其中的引号不是字符串起点（真实文件 v2_map.js / levels.js 有此写法）
    ("var name = s.replace(/[\\\\/:*?\"<>|]/g, '_'); var ok = 'yes';",
     ["'_'", "'yes'"], []),
]


@pytest.mark.parametrize("text,keep,bait", _SCAN_JS_KEEP_CASES)
def test_scan_js_keep_preserves_strings_and_drops_comments(text, keep, bait):
    """扫描器自测：字符串字面量必须原样保留，注释内容必须被剔除。

    这些用例对应首版扫描器出过的错（每个字符串的右引号被吃掉），当时
    在错误文本上得出的「全部通过」是无效结论。
    """
    out = _scan_js(text, mode="keep")
    for lit in keep:
        assert lit in out, f"丢失字符串字面量 {lit}：{out!r}"
    for b in bait:
        assert b not in out, f"注释内容未被剔除：{b}"


def test_scan_js_blank_is_same_length_and_brace_safe():
    """blank 模式与 keep 模式逐字符等长，且字符串里的括号不再参与配对。"""
    src = "f = function () { return '}{'; }; // x\n"
    kept = _scan_js(src, mode="keep")
    blanks = _scan_js(src, mode="blank")
    assert len(kept) == len(blanks)
    body = _extract_function(src, r"f\s*=\s*function\s*\([^)]*\)\s*")
    assert body == "{ return '}{'; }", body


def test_scan_js_rejects_unterminated_string():
    with pytest.raises(AssertionError):
        _scan_js("var a = 'never closed;", mode="keep")


def test_hardcoded_back_button_hidden_by_comment_is_rejected():
    """反向用例：按钮目标被写死，仅在注释里提到统一入口——必须被拦下。

    首版只做子串匹配，这种写法能通过。
    """
    src = ("function render() {\n"
           "  $('capBack').onclick = function () {\n"
           "    /* TODO 改用 window.__ghzNavBack */\n"
           "    go('p/' + pid + '/map');\n"
           "  };\n"
           "}\n")
    code = _strip_js_comments_and_strings(
        _extract_function(src, r"\$\('capBack'\)\.onclick\s*=\s*function\s*\([^)]*\)\s*"))
    assert "__ghzNavBack" not in code, "注释里的字样不应被当成代码"
    assert re.search(r"\bgo\(", code), "目标仍是被写死的 go(...)"


def _scan_js(text: str, mode: str) -> str:
    """逐字符扫描 JS，跳过注释，并按 mode 处理字符串字面量：
      "keep"  原样保留字符串内容
      "blank" 字符串内容替换成等长的空格（引号保留）
      "drop"  整个字符串替换成 ""
    keep 与 blank 两种输出逐字符等长，下标可以互相通用。

    实现约束（20261211 教训）：首版在这里用 `i += 1` 手推下标，每个字符串的
    右引号都被吃掉，导致在错误文本上做出的判定全部无效。现在每个分支都显式
    给出「消费到哪个下标」，并由 test_scan_js_* 用已知输入逐字符验证。
    """
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'`":
            quote = ch
            j = i + 1
            while j < n and text[j] != quote:
                if text[j] == "\\":
                    j += 1          # 跳过被转义的字符（含被转义的引号）
                j += 1
            if j >= n:
                raise AssertionError(f"字符串字面量未闭合，起始于第 {text.count(chr(10), 0, i) + 1} 行")
            literal = text[i:j + 1]
            if mode == "keep":
                out.append(literal)
            elif mode == "blank":
                # 引号保留、内容换成等长空格（换行除外，保持行号不变）
                inner = "".join("\n" if c == "\n" else " " for c in literal[1:-1])
                out.append(literal[0] + inner + literal[-1])
            else:                     # "drop"
                out.append('""')
            i = j + 1               # 越过右引号
        elif text.startswith("//", i):
            j = text.find("\n", i)
            if j < 0:
                break
            i = j                   # 保留换行符本身
        elif text.startswith("/*", i):
            j = text.find("*/", i)
            assert j >= 0, f"块注释未闭合，起始于第 {text.count(chr(10), 0, i) + 1} 行"
            i = j + 2
        elif ch == "/" and _regex_can_start_here(text, i, out):
            # 正则字面量（如 /[\\"<>|]/g）：其中的引号不是字符串起点。
            # 不识别它会让之后的引号配对全部错位，所以必须跳过整个字面量。
            j = _regex_literal_end(text, i)
            literal = text[i:j]
            if mode == "keep":
                out.append(literal)
            elif mode == "blank":
                out.append("".join("\n" if c == "\n" else " " for c in literal))
            else:                     # "drop"
                out.append('""')
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


# 「能结束一个值的字符」：其后的 / 只能是除号，不可能开始一个正则字面量
_VALUE_END_KEYWORDS = {"return", "typeof", "case", "in", "of", "instanceof", "new",
                       "delete", "void", "do", "else", "yield", "await", "throw"}


def _regex_can_start_here(text: str, i: int, out: list[str]) -> bool:
    """判断 text[i] 的 "/" 是否开始一个正则字面量（而不是除号或注释）。"""
    code_before = "".join(out)[-24:]
    stripped = code_before.rstrip()
    if not stripped:
        return True
    last = stripped[-1]
    if last in ")]}":
        # 右括号之后通常是除号；但 `if (...) /re/.test(x)` 这类写法无法靠局部
        # 信息区分。保守处理：当作除号——测试文件里没有这种写法，
        # 真出现时会在字符串未闭合处报错，而不是静默出错。
        return False
    if last in "\"'`":
        return True
    if last.isalnum() or last in "_$":
        # 关键字之后是正则（return /x/），标识符/数字之后是除号
        word = re.search(r"([A-Za-z_$][A-Za-z0-9_$]*)$", stripped)
        return bool(word) and word.group(1) in _VALUE_END_KEYWORDS
    return True


def _regex_literal_end(text: str, start: int) -> int:
    """返回正则字面量结束后的下标（含标志位）。字符类 [...] 内的 / 不结束正则。"""
    i = start + 1
    n = len(text)
    in_class = False
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "\n":
            break
        if in_class:
            if c == "]":
                in_class = False
        elif c == "[":
            in_class = True
        elif c == "/":
            i += 1
            while i < n and text[i].isalpha():
                i += 1
            return i
        i += 1
    raise AssertionError(
        f"正则字面量未闭合，起始于第 {text.count(chr(10), 0, start) + 1} 行")


def _binding_code(fname: str, btn: str) -> str:
    """按钮 onclick 处理函数的「纯代码」：去掉注释，字符串字面量替换为空串。"""
    src = (STATIC / fname).read_text(encoding="utf-8")
    return _strip_js_comments_and_strings(_extract_function(src, _binding_header(fname, btn)))


def _run_nav_script(scenario_js: str) -> dict:
    """在 Node 里执行「真实栈逻辑 + 场景脚本」。

    栈相关代码从 auth_ui.js 原样切出（不手抄），go() 用与真实实现相同的
    压栈/置位顺序复刻其「与导航栈有关的那几行」。
    """
    a = AUTH_UI.index("var NAV_STACK = [];")
    b = AUTH_UI.index("function go(r) {")
    nav_block = AUTH_UI[a:b]
    go_nav_lines = re.search(
        r"_pushNav\(ROUTE, r\);\s*ROUTE = r;\s*NAV_BOOT = false;", AUTH_UI)
    assert go_nav_lines, "go() 内应保留 _pushNav(ROUTE, r); ROUTE = r; NAV_BOOT = false; 三步"
    script = (
        "var ROUTE = 'judge';\n"
        "var CURRENT = {role: 'user'};\n"
        "var LOG = [];\n"
        "var TRAIL = [ROUTE];\n"
        "function go(r) {\n"
        "  LOG.push(r);\n"
        + go_nav_lines.group(0) + "\n"
        "  TRAIL.push(ROUTE);\n"
        "}\n"
        + nav_block.replace("window.__ghzNavBack", "__ghzNavBack")
                     .replace("window.__ghzBackTarget", "__ghzBackTarget")
        + "\n" + scenario_js + "\n"
        "console.log(JSON.stringify({trail: TRAIL, log: LOG}));\n"
    )
    node = shutil.which("node")
    if not node:
        pytest.fail("需要 Node.js 才能执行导航栈行为测试")
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0, f"导航脚本执行失败：\n{proc.stderr}"
    # 场景脚本可以自己多打印结果行；合并所有合法 JSON 行，后出现的键覆盖先出现的
    merged: dict = {}
    for line in proc.stdout.strip().splitlines():
        try:
            merged.update(json.loads(line))
        except ValueError:
            continue
    assert merged, f"导航脚本没有输出结果：\n{proc.stdout}"
    return merged


# ============================================================ 行为层

def test_behavior_two_backs_reach_map_not_ping_pong():
    """地图 → 点位记录 → 结果页，连按两次 ← 应回到地图，而不是在两页间震荡。

    这是首版的真实缺陷：返回经 go() 压栈，轨迹为 结果→记录→结果→记录…
    """
    out = _run_nav_script(
        "go('p/1/map'); go('p/1/records/9'); go('p/1/result/T1');\n"
        "__ghzNavBack('p/1/records/9');\n"      # 结果页 ←
        "__ghzNavBack('p/1/map');\n"            # 点位记录 ←
        "__ghzNavBack('projects');\n"          # 地图 ←（栈空，走兜底）
    )
    assert out["trail"] == ["judge", "p/1/map", "p/1/records/9", "p/1/result/T1",
                            "p/1/records/9", "p/1/map", "projects"], out["trail"]


def test_behavior_back_does_not_push_the_screen_it_leaves():
    """返回时「刚离开的屏」不得重新入栈（这是来回跳的根因）。"""
    out = _run_nav_script(
        "go('p/1/map'); go('p/1/members');\n"
        "__ghzNavBack('p/1/map');\n"            # 成员 ← 回地图，且不把 members 压回栈
        "__ghzNavBack('projects');\n"          # 地图 ←：栈应已空，走兜底
    )
    assert out["trail"][-1] == "projects", (
        f"第二次返回又跳回了刚离开的页面：{out['trail']}")


def test_behavior_after_reload_first_back_uses_fallback():
    """刷新/直达内页后（ROUTE 仍为初值 'judge'），首按 ← 必须走兜底。

    首版把初值 'judge' 当来路入栈，实机表现为跳到项目列表并弹「快速识别已下线」。
    """
    out = _run_nav_script(
        "go('p/1/records/9');\n"                # 会话恢复时直接落到内页
        "__ghzNavBack('p/1/map');\n"
    )
    assert out["log"] == ["p/1/records/9", "p/1/map"], out["log"]
    assert "judge" not in out["log"], f"哨兵路由 'judge' 被当成了返回目标：{out['log']}"


def test_behavior_explicit_source_wins_over_stack():
    """显式来源优先：查询中心 → 结果页，← 应回查询中心而非栈顶的查询中心行点击之前的页面。"""
    out = _run_nav_script(
        "go('p/1/map'); go('p/1/export'); go('p/1/result/T1');\n"
        "__ghzNavBack('p/1/records/9', 'p/1/export');\n"
    )
    assert out["trail"][-1] == "p/1/export", out["trail"]


def test_behavior_session_reset_clears_previous_users_trail():
    """登出/登录后栈必须清空：上一个会话的页面不得成为返回目标。"""
    out = _run_nav_script(
        "go('projects'); go('p/7/map'); go('p/7/records/3');\n"
        "_resetNavSession();\n"                  # 登出或新登录
        "LOG = []; TRAIL = [ROUTE];\n"           # 只看重置之后的跳转
        "go('projects'); go('p/8/map');\n"       # 另一个用户会话里的另一个项目
        "__ghzNavBack('projects');\n"
        "__ghzNavBack('projects');\n"
    )
    assert out["log"] == ["projects", "p/8/map", "projects", "projects"], (
        f"重置后的返回目标泄漏了上一个会话的页面：{out['log']}")


def test_behavior_stack_is_bounded():
    """栈有上限，长会话不会无限增长。"""
    out = _run_nav_script(
        "for (var i = 0; i < 200; i++) { go('p/1/map'); go('p/1/members'); }\n"
        "console.log(JSON.stringify({depth: NAV_STACK.length, log: LOG, trail: TRAIL}));\n"
    )
    assert out["depth"] <= 30, f"导航栈深度 {out['depth']} 超过上限 30"
    assert out["depth"] > 0, "来回切换 400 次后栈不应为空（否则没有记录来路）"


# ============================================================ 结构层

def test_nav_back_entry_exists_and_go_pushes_unless_boot_or_popping():
    """统一返回入口存在；go() 只在「非首次落定、非返回触发」时压栈。"""
    m = re.search(r"window\.__ghzNavBack\s*=\s*function\s*\(([^)]*)\)", AUTH_UI)
    assert m, "auth_ui.js 应暴露 window.__ghzNavBack（统一返回入口）"
    assert [p.strip() for p in m.group(1).split(",")] == ["fallback", "explicitFrom"]

    push = _extract_function(AUTH_UI, r"function _pushNav\([^)]*\)\s*")
    code = _strip_js_comments_and_strings(push)
    assert "NAV_BOOT" in code and "NAV_POPPING" in code, (
        "_pushNav 必须同时排除首次落定（NAV_BOOT）与返回触发（NAV_POPPING）")

    # 返回入口必须置 NAV_POPPING 后再调 go()
    nav_back = _extract_function(AUTH_UI, r"window\.__ghzNavBack\s*=\s*function\s*\([^)]*\)\s*")
    nb = _strip_js_comments_and_strings(nav_back)
    assert nb.index("NAV_POPPING = true") < nb.index("go(target)"), (
        "__ghzNavBack 应先置 NAV_POPPING=true 再调 go(target)，否则返回会把刚离开的屏压回栈")


def test_go_marks_boot_finished_after_first_route():
    assert re.search(r"ROUTE = r;\s*NAV_BOOT = false;", AUTH_UI), (
        "go() 应在首个路由落定后关闭 NAV_BOOT（否则后续真实跳转都不入栈）")


def test_session_reset_called_on_logout_login_and_restore():
    """三处会话边界都必须清栈：登出、登录成功、刷新后会话恢复。"""
    reset = AUTH_UI.count("_resetNavSession();")
    assert reset >= 3, f"_resetNavSession() 应在登出/登录成功/会话恢复三处调用，实际 {reset} 处"
    logout_body = _extract_function(AUTH_UI, r"function logout\(\)\s*")
    assert "_resetNavSession();" in logout_body, "logout() 应清空导航栈"
    assert re.search(r"CURRENT = r\.user;\s*_resetNavSession\(\);\s*enterByRole\(\);", AUTH_UI), (
        "会话恢复路径应在 enterByRole() 前清空导航栈")


@pytest.mark.parametrize("fname,btn,parent", BACK_BUTTONS)
def test_back_button_goes_through_nav_back(fname: str, btn: str, parent: str):
    """每个「回到来处」按钮都必须经 __ghzNavBack，且兜底指向合理的上级页面。

    判定前先剥掉注释与字符串：首版只做子串匹配，处理函数里加一行
    `/* TODO __ghzBackTarget */` 就能把写死目标的按钮放过去。
    """
    code = _binding_code(fname, btn)          # 找不到绑定时直接抛错，不再 skip
    calls = re.findall(r"__ghzNavBack\(([^;]*?)\);", code)
    if btn == "resBack":
        # resBack 自己算目标：允许 navBack(fallback, explicit) 两参形式
        assert "__ghzNavBack(" in code, (
            f"{fname}:{btn} 未经过统一返回入口 __ghzNavBack")
        return
    assert len(calls) == 1, (
        f"{fname}:{btn} 应恰好调用一次 __ghzNavBack，实际 {len(calls)} 次。\n"
        "返回必须只消费来路栈、不压栈；不要写 go(__ghzBackTarget(...))。")
    assert " go(" not in " " + code.replace("__ghzNavBack", ""), (
        f"{fname}:{btn} 同时出现了裸 go() 调用，会绕过返回入口")
    # 兜底路由里应体现该页的上级页面。此时要看字符串内容，所以用未剥字符串的
    # 原始处理函数（但注释已去掉，注释里写 '/map' 不算数）。
    assert parent.strip("/") in _raw_binding_body(fname, btn), (
        f"{fname}:{btn} 的兜底路由应指向 {parent}")


def _bound_back_button_ids(src: str) -> set[str]:
    r"""源码里「被取元素」的按钮 id 中，名字带 Back 的那些（注释已剔除）。

    $\('id'\) 的 id 本身写在字符串里，所以这里只去注释、保留字符串字面量。
    """
    code = _scan_js(src, mode="keep")
    return {m.group(1) for m in re.finditer(r"\$\('([A-Za-z0-9_]*[Bb]ack[A-Za-z0-9_]*)'\)", code)}


def _binding_header(fname: str, btn: str) -> str:
    """返回该按钮 onclick 处理函数的「函数头正则」（两种绑定写法都支持）。"""
    src = (STATIC / fname).read_text(encoding="utf-8")
    direct = re.escape(f"$('{btn}').onclick") + r"\s*=\s*function\s*\([^)]*\)\s*"
    if re.search(direct, src):
        return direct
    alias = re.search(r"var\s+(\w+)\s*=\s*\$\('" + re.escape(btn) + r"'\)\s*;", src)
    assert alias, f"{fname}:{btn} 未找到 onclick 绑定（按钮被删或改了绑定方式，请同步更新本测试）"
    return re.escape(alias.group(1)) + r"\.onclick\s*=\s*function\s*\([^)]*\)\s*"


def _raw_binding_body(fname: str, btn: str) -> str:
    """按钮 onclick 处理函数原文（保留字符串字面量，仅去注释）。"""
    src = (STATIC / fname).read_text(encoding="utf-8")
    return _extract_function(src, _binding_header(fname, btn))


def test_no_back_button_is_left_unclassified():
    """新增返回按钮不得漏网：所有名字带 Back 的被取元素按钮，要么走统一入口，
    要么登记了豁免理由。"""
    seen_exempt = set()
    seen_wired = set()
    for path in sorted(STATIC.glob("*.js")):
        fname = path.name
        for btn in _bound_back_button_ids(path.read_text(encoding="utf-8")):
            key = (fname, btn)
            if key in EXPLICIT_TARGET_BUTTONS or key in SOURCE_AWARE_BUTTONS:
                seen_exempt.add(key)
                continue
            wired = [b for f, b, _ in BACK_BUTTONS if f == fname and b == btn]
            assert wired, (
                f"发现未登记的返回按钮 {fname}:{btn}。"
                "若它应回到来处，请加入 BACK_BUTTONS；若目标固定，请在 EXPLICIT_TARGET_BUTTONS 写明理由。")
            seen_wired.add(key)
    # 清单完整性一：豁免清单里的按钮必须都还存在（防止清单里留着已删除的按钮）
    assert seen_exempt == (set(EXPLICIT_TARGET_BUTTONS) | SOURCE_AWARE_BUTTONS), (
        f"豁免清单里有已不存在的按钮："
        f"{(set(EXPLICIT_TARGET_BUTTONS) | SOURCE_AWARE_BUTTONS) - seen_exempt}")
    # 清单完整性二：BACK_BUTTONS 里的按钮必须都还存在。名字带 Back 的由上面的
    # 扫描覆盖；名字不带 Back 的（如 editCancel）按名直接确认其绑定存在。
    for f, b, _p in BACK_BUTTONS:
        if (f, b) not in seen_wired:
            _binding_header(f, b)          # 找不到绑定时会在这里报错
    assert {(f, b) for f, b, _ in BACK_BUTTONS} - seen_wired <= {
        (f, b) for f, b, _ in BACK_BUTTONS if "back" not in b.lower()}, (
        f"BACK_BUTTONS 里有未被扫描到的按钮：{set((f, b) for f, b, _ in BACK_BUTTONS) - seen_wired}")


def test_map_back_honors_explicit_from_export():
    """查询中心 → 地图 → ← 必须回筛选与导出；地图 ← 不入栈（固定目标跳转）。"""
    map_src = (STATIC / "v2_map.js").read_text(encoding="utf-8")
    render = _extract_function(map_src, r"function renderMapScreen\([^)]*\)\s*")
    rc = _strip_js_comments_and_strings(render)
    assert "var backTo" in rc, "地图页应有 backTo（来源感知返回目标）"
    # backTo 的取值必须依赖 from 参数（不能被写死）
    assert re.search(r"var backTo\s*=\s*\(?from === 'export'\)?\s*\?", map_src), (
        "地图页 backTo 应由 from 参数决定（from === 'export' ? 查询中心 : 项目列表）")

    export_src = (STATIC / "v2_export.js").read_text(encoding="utf-8")
    assert "&from=export" in export_src, "查询中心「在地图上查看」应带 &from=export"
    ui_src = (STATIC / "v2_ui.js").read_text(encoding="utf-8")
    assert ".get('from')" in ui_src, "v2_ui 应解析 from query 传给地图页"
