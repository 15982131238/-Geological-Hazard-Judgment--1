#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""地灾判别小程序 · 静态校验脚本

仅依赖 Python 3 标准库，零第三方依赖。

用法：
    python tools/validate_mp.py [工程根目录]

不传参数时，工程根目录默认取「本脚本所在目录的上一级」（即 minipapp 根）；
也可把工程根目录作为命令行第一个参数传入。

检查项：
  1. 全工程所有 .json 文件严格合法（无注释、无尾逗号）
  2. app.json 含顶层 lazyCodeLoading
  3. app.json 声明的每个页面，.js/.json/.wxml/.wxss 四个文件齐全
  4. 页面 .json 的 usingComponents、wxml 的 include/import/src、wxss 的 @import
     都指向真实存在的本地文件（大小写一致）
  5. wxml 不出现 HTML 标签与 ?. / ?? 表达式
  6. 全工程源码不残留 127.0.0.1 / http:// / wx.request( / BASE_URL +
  7. 每个 createMiniProgramWorkBuddyCloud / createWorkBuddyCloud 调用点
     都传了 endpoint 与 publishableKey
  8. 路由有效性：已注册 7 页源码 + app.js + components 里的
     wx.navigateTo/redirectTo/reLaunch/switchTab 的 url 目标必须在 app.json.pages 内
     （按约定不扫描 7 个未注册的隐藏页源码，也不扫描 utils / node_modules）
  9. 登录组件接线：components/login-panel/login-panel 至少被一个已注册页面的
     usingComponents 引用，且该组件 .js/.json/.wxml/.wxss 四个文件齐备

全通过退出码 0；存在任一问题退出码 1。
"""

import json
import os
import re
import sys

# Windows 控制台默认 GBK，强制 UTF-8 输出中文，避免乱码或编码异常
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

# 扫描时跳过的目录：依赖产物、发布构建产物、脚本自身
SKIP_DIRS = {
    "node_modules", "miniprogram_npm", "dist", "tools",
    ".git", ".idea", ".vscode", "__pycache__",
}

# 视为「源码」的扩展名。.md 文档不在其中（README 里的历史联调说明不参与禁用串检查）
SOURCE_EXTS = {
    ".js", ".ts", ".jsx", ".tsx", ".wxs",
    ".json", ".wxml", ".wxss", ".css", ".scss", ".less",
}

# 云服务版禁止残留的旧版本地联调痕迹
BANNED_TOKENS = ["127.0.0.1", "http://", "wx.request(", "BASE_URL +"]

# 小程序里不允许出现的 HTML 标签。
# 注意：<form>/<label>/<textarea>/<input>/<button>/<image>/<icon>/<picker> 等
# 是小程序原生组件，不能列入黑名单；<image> 用边界与 <img> 区分。
HTML_TAGS = [
    "div", "span", "img", "p", "a", "ul", "ol", "li",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "table", "thead", "tbody", "tfoot", "tr", "td", "th",
    "section", "article", "header", "footer", "nav", "aside",
    "br", "hr", "i", "b", "em", "strong", "small", "pre", "code",
    "iframe", "select", "option",
    "dl", "dt", "dd", "figure", "figcaption", "main", "center", "font",
]
# 标签名后必须紧跟空白、/ 或 >，避免把 <image>/<icon>/<picker> 等误判
HTML_TAG_RE = re.compile(
    r"<(/?)\s*(" + "|".join(HTML_TAGS) + r")(?=[\s/>])", re.IGNORECASE
)
INTERP_RE = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
TAG_RE = re.compile(r"<([a-zA-Z][\w-]*)([^>]*?)/?>")
# (?<![\w-]) 保证只认真正的 src 属性，不匹配 data-src / :src 等
SRC_ATTR_RE = re.compile(r"(?<![\w-])src\s*=\s*[\"']([^\"']*)[\"']")
IMPORT_RE = re.compile(r"@import\s+(?:url\(\s*)?[\"']([^\"']+)[\"']")
CLOUD_CALL_RE = re.compile(
    r"(?:createMiniProgramWorkBuddyCloud|createWorkBuddyCloud)\s*\("
)
# 路由跳转调用（不含 navigateBack / navigateToMiniProgram）
NAV_CALL_RE = re.compile(
    r"wx\.(?:navigateTo|redirectTo|reLaunch|switchTab)\s*\("
)
# url 字面量：单引号 / 双引号(\x22) / 反引号，用反向引用保证闭合引号一致
URL_QUOTED_RE = re.compile(r"url\s*:\s*(['\x22`])([^'\x22`]*)\1")

# 需要被已注册页面接线的登录组件（相对工程根、不带扩展名）
LOGIN_PANEL_REL = "components/login-panel/login-panel"

# 网络/运行时资源前缀，不是本地文件引用，跳过存在性检查
REMOTE_PREFIXES = (
    "http://", "https://", "//", "data:", "cloud://", "wxfile://",
    "blob:", "about:", "javascript:",
)

PROBLEMS = []


def relpath(root, path):
    return os.path.relpath(path, root).replace("\\", "/")


def report(path, msg):
    PROBLEMS.append((path, msg))


def iter_files(root, exts):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if os.path.splitext(name)[1].lower() in exts:
                yield os.path.join(dirpath, name)


def case_sensitive_exists(abs_path):
    """逐级比对磁盘上目录项的真实大小写，模拟大小写敏感文件系统。"""
    p = os.path.normpath(abs_path)
    if not os.path.exists(p):
        return False
    drive, tail = os.path.splitdrive(p)
    segs = [s for s in tail.replace("\\", "/").split("/") if s and s != "."]
    cur = (drive + os.sep) if drive else os.sep
    for seg in segs:
        try:
            entries = os.listdir(cur)
        except OSError:
            return False
        if seg not in entries:  # 精确大小写不匹配
            # 忽略大小写能匹配 → 确属大小写不一致，判为路径错误
            if any(e.lower() == seg.lower() for e in entries):
                return False
            # 否则可能是 8.3 短名 / 路径别名，按原段继续，交给最终 exists 兜底
        cur = os.path.join(cur, seg)
    return os.path.exists(cur)


def is_local_path(ref):
    return ref.startswith(".") or ref.startswith("/")


def resolve_ref(ref, base_dir, root):
    """/ 开头按工程根解析，否则按引用文件所在目录解析，返回绝对路径。"""
    if ref.startswith("/"):
        return os.path.normpath(os.path.join(root, ref.lstrip("/")))
    return os.path.normpath(os.path.join(base_dir, ref))


def file_ref_ok(candidate, extra_exts=()):
    for c in [candidate] + [candidate + e for e in extra_exts]:
        if case_sensitive_exists(c):
            return True
    return False


def extract_call_args(text, start):
    """从 '(' 之后开始做括号配对，取出整个调用参数文本。"""
    depth = 1
    buf = []
    i = start
    while i < len(text) and depth > 0:
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if depth > 0:
            buf.append(ch)
        i += 1
    return "".join(buf)


def get_root():
    if len(sys.argv) > 1:
        return os.path.abspath(sys.argv[1])
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(here)


def collect_route_files(root, registered_pages):
    """按约定范围收集文件：已注册页面源码 + app.js + components 下 .js/.wxml。
    不扫描未注册的隐藏页源码，也不扫描 utils / node_modules。"""
    files = [os.path.join(root, "app.js")]
    for pg in registered_pages:
        base = os.path.join(root, pg.lstrip("/").replace("/", os.sep))
        for e in (".js", ".wxml"):
            files.append(base + e)
    comp_dir = os.path.join(root, "components")
    if os.path.isdir(comp_dir):
        for dirpath, dirnames, filenames in os.walk(comp_dir):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if os.path.splitext(name)[1].lower() in (".js", ".wxml"):
                    files.append(os.path.join(dirpath, name))
    seen = set()
    out = []
    for f in files:
        key = os.path.normpath(f).lower()
        if key in seen:
            continue
        seen.add(key)
        if os.path.isfile(f):
            out.append(f)
    return out


def check_routes(root, registered_pages):
    """(8) 跳转目标必须落在 app.json.pages 内。"""
    registered = set(registered_pages)
    for path in collect_route_files(root, registered_pages):
        rp = relpath(root, path)
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
                txt = fh.read()
        except OSError as e:
            report(rp, "【路由】无法读取文件：%s" % e)
            continue
        for m in NAV_CALL_RE.finditer(txt):
            args = extract_call_args(txt, m.end())
            for um in URL_QUOTED_RE.finditer(args):
                raw = um.group(2).strip()
                # 去掉 query / hash 与开头的 /
                target = raw.split("?", 1)[0].split("#", 1)[0].strip()
                if target.startswith("/"):
                    target = target[1:]
                # 模板插值 / 空值无法静态判定，跳过（不误报）
                if not target or "${" in target or "{" in target:
                    continue
                if target not in registered:
                    line = txt.count("\n", 0, m.start()) + 1
                    report(rp, "【路由】跳转到未注册页面: %s（%s:%d → 目标 %s）"
                           % (raw, rp, line, target))


def check_login_panel(root, registered_pages):
    """(9) 登录组件四件套齐备，且至少被一个已注册页面 usingComponents 引用。"""
    base = os.path.join(root, LOGIN_PANEL_REL.replace("/", os.sep))
    for e in (".js", ".json", ".wxml", ".wxss"):
        if not case_sensitive_exists(base + e):
            report(LOGIN_PANEL_REL + e, "【组件接线】登录组件缺少文件 %s" % e)

    expected = os.path.normpath(base)
    wired = False
    for pg in registered_pages:
        jf = os.path.join(root, pg.lstrip("/").replace("/", os.sep)) + ".json"
        if not os.path.isfile(jf):
            continue
        try:
            with open(jf, "r", encoding="utf-8-sig") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        uc = data.get("usingComponents") if isinstance(data, dict) else None
        if not isinstance(uc, dict):
            continue
        for ref in uc.values():
            if not isinstance(ref, str):
                continue
            if resolve_ref(ref, os.path.dirname(jf), root) == expected:
                wired = True
                break
        if wired:
            break
    if not wired:
        report(LOGIN_PANEL_REL,
               "【组件接线】登录组件未被任何已注册页面的 usingComponents 引用")


def main():
    root = get_root()
    print("工程根目录：" + root)
    if not os.path.isfile(os.path.join(root, "app.json")):
        print("错误：未在根目录找到 app.json，请确认工程根路径是否正确。")
        return 1

    registered_pages = []
    scanned = 0
    for path in iter_files(root, SOURCE_EXTS):
        scanned += 1
        rp = relpath(root, path)
        ext = os.path.splitext(path)[1].lower()
        fdir = os.path.dirname(path)
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
                txt = fh.read()
        except OSError as e:
            report(rp, "【文件读取】无法读取文件：%s" % e)
            continue

        # (1) 所有 .json 严格合法
        parsed = None
        if ext == ".json":
            try:
                parsed = json.loads(txt)
            except json.JSONDecodeError as e:
                report(rp, "【JSON合法性】不是严格合法的 JSON（第 %d 行第 %d 列：%s）"
                       % (e.lineno, e.colno, e.msg))

        # (4) 页面/组件 .json 的 usingComponents 指向真实本地文件
        if ext == ".json" and isinstance(parsed, dict):
            uc = parsed.get("usingComponents")
            if isinstance(uc, dict):
                for name, ref in uc.items():
                    if not isinstance(ref, str) or not is_local_path(ref):
                        continue  # npm 组件包由发布流程「构建 npm」生成，跳过
                    cand = resolve_ref(ref, fdir, root)
                    if not file_ref_ok(cand, (".wxml", ".js", ".json", ".wxss")):
                        report(rp, "【引用】usingComponents 的 %s -> \"%s\" "
                               "指向的本地文件不存在（或大小写不一致）" % (name, ref))

        if ext == ".wxml":
            # (5) HTML 标签
            for m in HTML_TAG_RE.finditer(txt):
                line = txt.count("\n", 0, m.start()) + 1
                report(rp, "【WXML】第 %d 行出现 HTML 标签 <%s>，小程序不支持"
                       % (line, m.group(2)))
            # (5) 插值表达式里的 ?. / ??
            for m in INTERP_RE.finditer(txt):
                expr = m.group(1)
                if "?." in expr or "??" in expr:
                    line = txt.count("\n", 0, m.start()) + 1
                    report(rp, "【WXML】第 %d 行插值表达式含 ?. 或 ?? "
                           "（WXML 不支持可选链/空值合并）" % line)
            # (4) include/import/src 的本地引用
            for tagm in TAG_RE.finditer(txt):
                tagname = tagm.group(1).lower()
                attrs = tagm.group(2)
                sm = SRC_ATTR_RE.search(attrs)
                if not sm:
                    continue
                ref = sm.group(1).strip()
                if not ref or "{{" in ref:
                    continue  # 动态绑定
                if ref.lower().startswith(REMOTE_PREFIXES):
                    continue  # 网络/运行时资源
                cand = resolve_ref(ref, fdir, root)
                extra = (".wxml",) if tagname in ("include", "import") else ()
                if not file_ref_ok(cand, extra):
                    line = txt.count("\n", 0, tagm.start()) + 1
                    report(rp, "【引用】第 %d 行 <%s src=\"%s\"> "
                           "指向的本地文件不存在（或大小写不一致）"
                           % (line, tagname, ref))

        # (4) wxss 的 @import 本地引用
        if ext in (".wxss", ".css", ".scss", ".less"):
            for m in IMPORT_RE.finditer(txt):
                ref = m.group(1).strip()
                if not ref or ref.startswith("~"):
                    continue
                if not (is_local_path(ref) or "/" in ref):
                    continue  # npm 包内样式，跳过
                cand = resolve_ref(ref, fdir, root)
                if not file_ref_ok(cand, (".wxss", ".css")):
                    line = txt.count("\n", 0, m.start()) + 1
                    report(rp, "【引用】第 %d 行 @import \"%s\" "
                           "指向的本地文件不存在（或大小写不一致）" % (line, ref))

        # (6) 禁用串
        for tok in BANNED_TOKENS:
            if tok in txt:
                lines = [str(i + 1) for i, ln in enumerate(txt.splitlines()) if tok in ln]
                report(rp, "【残留】残留旧版本地联调内容 %r（行：%s）"
                       % (tok, ",".join(lines[:6])))

        # (7) 云 SDK 初始化调用参数
        if ext in (".js", ".ts", ".jsx", ".tsx", ".wxs"):
            for m in CLOUD_CALL_RE.finditer(txt):
                args = extract_call_args(txt, m.end())
                missing = [k for k in ("endpoint", "publishableKey") if k not in args]
                if missing:
                    line = txt.count("\n", 0, m.start()) + 1
                    report(rp, "【云SDK】第 %d 行云 SDK 初始化调用缺少参数：%s"
                           % (line, "、".join(missing)))

    # (2)(3) app.json 专项：lazyCodeLoading + 声明页面四件套
    app_path = os.path.join(root, "app.json")
    try:
        with open(app_path, "r", encoding="utf-8-sig") as fh:
            app_cfg = json.load(fh)
    except Exception as e:
        report("app.json", "【app.json】无法解析：%s" % e)
        app_cfg = {}
    if isinstance(app_cfg, dict):
        if "lazyCodeLoading" not in app_cfg:
            report("app.json", "【app.json】缺少顶层 lazyCodeLoading"
                   "（应为 \"requiredComponents\"）")
        pages = app_cfg.get("pages")
        if not isinstance(pages, list):
            report("app.json", "【app.json】pages 字段缺失或不是数组")
            pages = []
        registered_pages = [p for p in pages if isinstance(p, str)]
        for pg in pages:
            if not isinstance(pg, str):
                continue
            pg_abs = os.path.join(root, pg.lstrip("/").replace("/", os.sep))
            for e in (".js", ".json", ".wxml", ".wxss"):
                if not case_sensitive_exists(pg_abs + e):
                    report(pg.lstrip("/") + e,
                           "【页面四件套】已注册页面缺少文件 %s" % e)

    # (8)(9) 路由有效性与登录组件接线
    check_routes(root, registered_pages)
    check_login_panel(root, registered_pages)

    # ---- 汇总输出 ----
    print("共扫描源码文件 %d 个。" % scanned)
    if PROBLEMS:
        print("校验未通过，共发现 %d 个问题：" % len(PROBLEMS))
        for idx, (path, msg) in enumerate(PROBLEMS, 1):
            print("  %d) [%s] %s" % (idx, path, msg))
        return 1
    print("校验通过：全部检查项均通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
