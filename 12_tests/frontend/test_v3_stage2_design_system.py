"""
Stage 2 蓝白精密工程设计系统与 SW 资源同步强制门禁测试：
1. 校验 css/tokens.css 与 css/v3_theme.css 存在、非空且 CSS 花括号配平；
2. 校验核心工程蓝白与国标四级风险令牌全部定义；
3. 校验 index.html 启用 data-theme="v3-engineering" 且样式表加载顺序严格正确；
4. 校验 geohazard-sw.js ASSETS 与 index.html 所有版本化 CSS/JS 逐字同步且含有效缓存版本；
5. 校验静态资源（HTML/CSS/JS）中已彻底清除 bg-1/2/4/5/6.jpg 运行时背景图引用。
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = ROOT / "14_miniapp" / "static"
INDEX_HTML = STATIC_DIR / "index.html"
SW_JS = STATIC_DIR / "geohazard-sw.js"
STYLES_CSS = STATIC_DIR / "styles.css"
TOKENS_CSS = STATIC_DIR / "css" / "tokens.css"
THEME_CSS = STATIC_DIR / "css" / "v3_theme.css"

REQUIRED_TOKENS = [
    "--v3-brand-900",
    "--v3-brand-600",
    "--v3-bg-canvas",
    "--v3-bg-surface",
    "--v3-text-primary",
    "--v3-risk-critical-fg",
    "--v3-risk-high-fg",
    "--v3-risk-medium-fg",
    "--v3-risk-low-fg",
    "--v3-font-mono",
]


class _IndexParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.body_attrs: dict[str, str] = {}
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "body":
            self.body_attrs = amap
        elif t == "link" and "stylesheet" in amap.get("rel", "").lower() and amap.get("href"):
            self.stylesheets.append(amap["href"])
        elif t == "script" and amap.get("src"):
            self.scripts.append(amap["src"])


def _strip_css_comments(css_text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)


def test_stage2_css_files_exist_balanced_and_have_tokens():
    for css_file in (TOKENS_CSS, THEME_CSS, STYLES_CSS):
        assert css_file.exists(), f"Missing stylesheet: {css_file}"
        cleaned = _strip_css_comments(css_file.read_text(encoding="utf-8"))
        assert cleaned.count("{") == cleaned.count("}"), f"Unbalanced braces in {css_file.name}"
        assert cleaned.count("{") > 0, f"Empty stylesheet: {css_file.name}"

    tokens_text = TOKENS_CSS.read_text(encoding="utf-8")
    missing = [tok for tok in REQUIRED_TOKENS if tok not in tokens_text]
    assert not missing, f"Missing required design tokens in tokens.css: {missing}"

    theme_text = THEME_CSS.read_text(encoding="utf-8")
    assert "background-image: none" in theme_text, "v3_theme.css must enforce clean no-bg-image canvas"
    assert "tabular-nums" in theme_text, "v3_theme.css must enforce tabular-nums for engineering numbers"


def test_index_html_theme_attribute_and_css_load_order():
    parser = _IndexParser()
    parser.feed(INDEX_HTML.read_text(encoding="utf-8"))

    assert parser.body_attrs.get("data-theme") == "v3-engineering", (
        f'<body> must carry data-theme="v3-engineering", got: {parser.body_attrs}'
    )

    css_bases = [href.split("?")[0] for href in parser.stylesheets]
    required_order = [
        "/static/assets/leaflet/leaflet.css",
        "/static/styles.css",
        "/static/css/tokens.css",
        "/static/css/v3_theme.css",
    ]
    for item in required_order:
        assert item in css_bases, f"Missing required stylesheet in index.html: {item}"

    positions = [css_bases.index(item) for item in required_order]
    assert positions == sorted(positions), (
        f"Stylesheet load order wrong. Expected {required_order}, got {css_bases}"
    )


def test_service_worker_assets_sync_with_index_html():
    parser = _IndexParser()
    parser.feed(INDEX_HTML.read_text(encoding="utf-8"))
    sw_text = SW_JS.read_text(encoding="utf-8")

    assert re.search(r"geohazard-v\d+", sw_text), "geohazard-sw.js must declare geohazard-v<N> cache version"

    versioned_refs = [
        ref for ref in (parser.stylesheets + parser.scripts)
        if ref.startswith("/static/") and "?v=" in ref
    ]
    missing_in_sw = [ref for ref in versioned_refs if ref not in sw_text]
    assert not missing_in_sw, (
        "geohazard-sw.js ASSETS is out of sync with index.html versioned references:\n"
        + "\n".join(missing_in_sw)
    )


def test_zero_runtime_background_jpg_references():
    """四景背景契约（20261209 用户裁决 v2）：
      bg-login.jpg     登录/注册（.auth-page）
      bg-workspace.jpg 项目业务工作区（.layout 默认兜底，未归类页面绝无裸背景）
      bg-admin.jpg     用户管理/使用统计/注册审批（data-route-group="admin"）
      bg-profile.jpg   个人信息/邀请通知/历史记录（data-route-group="profile"）
    旧 bg-1/2/4/5/6.jpg 一律退役禁用；SW 必须预缓存全部 4 张（离线首帧兜底）。
    """
    bg_pat = re.compile(r"bg-([a-z]+\d*)\.jpg", re.IGNORECASE)
    ALLOWED = {"bg-login", "bg-workspace", "bg-admin", "bg-profile"}
    checked_files = [
        INDEX_HTML,
        SW_JS,
        STYLES_CSS,
        TOKENS_CSS,
        THEME_CSS,
        *sorted(STATIC_DIR.glob("*.js")),
    ]
    offenders = []
    seen = set()
    for path in checked_files:
        if not path or not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        # 剔除单行与多行注释后再检查是否存在运行时引用
        no_block = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        no_line = re.sub(r"//.*", "", no_block)
        for m in bg_pat.finditer(no_line):
            stem = "bg-" + m.group(1)
            if stem in ALLOWED:
                seen.add(stem)
            else:
                offenders.append(
                    f"{path.relative_to(ROOT).as_posix()}: {stem}.jpg（退役旧图，四景白名单外）")

    assert not offenders, f"退役背景 JPG 仍在运行时引用: {offenders}"
    missing_refs = ALLOWED - seen
    assert not missing_refs, f"四景背景有图未被 CSS 引用: {sorted(missing_refs)}"
    sw_text = SW_JS.read_text(encoding="utf-8")
    not_cached = [f"{x}.jpg" for x in sorted(ALLOWED) if f"{x}.jpg" not in sw_text]
    assert not not_cached, f"SW ASSETS 应预缓存全部四景背景，缺: {not_cached}"
