"""
Stage 3 工程工作台骨架、KPI 驾驶舱与复核抽屉强制门禁测试：
1. 校验 Stage 2 遗留视觉死角已彻底清零（theme-color 不再是旧绿 #11544d，BEM 按钮/顶栏/侧栏已覆盖）；
2. 校验 v3_layout.css 与 v3_workspace.js 存在、语法合法、挂载顺序正确且与 SW 逐字同步；
3. 校验 index.html 保留全部既有核心容器 ID，并正确挂载 KPI 驾驶舱、右侧复核抽屉与移动端底栏；
4. 若本机存在 Node.js，真实执行 v3_workspace.js 纯函数测试（KPI 聚合、风险归一化、五态映射、XSS 防护）。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = ROOT / "14_miniapp" / "static"
INDEX_HTML = STATIC_DIR / "index.html"
MANIFEST_JSON = STATIC_DIR / "manifest.json"
SW_JS = STATIC_DIR / "geohazard-sw.js"
THEME_CSS = STATIC_DIR / "css" / "v3_theme.css"
LAYOUT_CSS = STATIC_DIR / "css" / "v3_layout.css"
WORKSPACE_JS = STATIC_DIR / "js" / "v3_workspace.js"

PRESERVED_CORE_IDS = {
    "userBar",
    "landingHint",
    "quickGuide",
    "authPage",
    "loginForm",
    "regForm",
    "layout",
    "sideNav",
    "content",
    "mainWrap",
    "main",
    "adminPage",
    "historyPage",
    "toast",
}

REQUIRED_STAGE3_IDS = {
    "v3ProjectKpiBar",
    "v3DrawerBackdrop",
    "v3ReviewDrawer",
    "v3MobileNav",
}


class _DOMInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.theme_color: str = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = {k.lower(): (v or "") for k, v in attrs}
        if amap.get("id"):
            self.ids.add(amap["id"])
        t = tag.lower()
        if t == "link" and "stylesheet" in amap.get("rel", "").lower() and amap.get("href"):
            self.stylesheets.append(amap["href"])
        elif t == "script" and amap.get("src"):
            self.scripts.append(amap["src"])
        elif t == "meta" and amap.get("name", "").lower() == "theme-color":
            self.theme_color = amap.get("content", "").strip()


def test_stage2_residual_teal_cleaned_and_bem_selectors_covered():
    inspector = _DOMInspector()
    inspector.feed(INDEX_HTML.read_text(encoding="utf-8"))

    assert inspector.theme_color.lower() == "#0f294a", (
        f'index.html meta[name="theme-color"] must be #0F294A, got: {inspector.theme_color!r}'
    )

    manifest = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
    assert str(manifest.get("theme_color", "")).lower() == "#0f294a", (
        f"manifest.json theme_color must be #0F294A, got: {manifest.get('theme_color')!r}"
    )

    theme_text = THEME_CSS.read_text(encoding="utf-8")
    for sel in (".btn--primary", ".topbar__title", ".auth-card", ".sidenav"):
        assert sel in theme_text, f"v3_theme.css missing real BEM selector override: {sel}"


def test_stage3_files_mounted_in_order_and_sw_synced():
    for path in (LAYOUT_CSS, WORKSPACE_JS):
        assert path.exists() and path.stat().st_size > 500, f"Missing or empty Stage 3 asset: {path}"

    cleaned_css = re.sub(r"/\*.*?\*/", "", LAYOUT_CSS.read_text(encoding="utf-8"), flags=re.S)
    assert cleaned_css.count("{") == cleaned_css.count("}"), "Unbalanced braces in v3_layout.css"

    inspector = _DOMInspector()
    inspector.feed(INDEX_HTML.read_text(encoding="utf-8"))

    css_bases = [h.split("?")[0] for h in inspector.stylesheets]
    assert "/static/css/v3_layout.css" in css_bases, "v3_layout.css not linked in index.html"
    assert css_bases.index("/static/css/v3_theme.css") < css_bases.index("/static/css/v3_layout.css"), (
        "v3_layout.css must load after v3_theme.css"
    )

    js_bases = [s.split("?")[0] for s in inspector.scripts]
    assert "/static/js/v3_workspace.js" in js_bases, "v3_workspace.js not loaded in index.html"

    # SW 逐字同步校验 + 禁止稀疏数组空洞
    sw_text = SW_JS.read_text(encoding="utf-8")
    assert not re.search(r",\s*,", sw_text), "Sparse array elision detected in geohazard-sw.js"
    for ref in inspector.stylesheets + inspector.scripts:
        if ref.startswith("/static/") and "?v=" in ref:
            assert ref in sw_text, f"geohazard-sw.js missing versioned asset: {ref}"


def test_index_html_preserves_legacy_ids_and_mounts_stage3_containers():
    inspector = _DOMInspector()
    inspector.feed(INDEX_HTML.read_text(encoding="utf-8"))

    missing_legacy = PRESERVED_CORE_IDS - inspector.ids
    assert not missing_legacy, f"Broken legacy DOM IDs: {sorted(missing_legacy)}"

    missing_stage3 = REQUIRED_STAGE3_IDS - inspector.ids
    assert not missing_stage3, f"Missing Stage 3 workspace containers: {sorted(missing_stage3)}"


def test_workspace_js_pure_logic_via_node():
    node_bin = shutil.which("node")
    if not node_bin:
        return  # 极简环境无 Node 时由静态校验兜底

    script = f"""
    const ws = require({json.dumps(str(WORKSPACE_JS))});
    const stats = ws.computeKpiStats(
      [{{id: 'p1'}}, {{id: 'p2'}}, {{id: 'p3'}}],
      [
        {{risk_level: 'E4', status: 'ai_initial', recommended_cost_wan: 120.5}},
        {{risk_level: '高', is_locked: true, recommended_cost_wan: 80}},
        {{risk_level: 'E1', reviewed_by: '张工', recommended_cost_yuan: 150000}},
        {{risk_level: '中', status: 'draft', recommended_cost_wan: 0}}
      ]
    );
    if (stats.pointCount !== 3 || stats.recordCount !== 4) throw new Error('count mismatch: ' + JSON.stringify(stats));
    if (stats.highRiskCount !== 2) throw new Error('highRisk mismatch: ' + stats.highRiskCount);
    if (stats.pendingReviewCount !== 2) throw new Error('pending mismatch: ' + stats.pendingReviewCount);
    if (stats.totalCostWan !== 215.5) throw new Error('cost mismatch: ' + stats.totalCostWan);

    const html = ws.renderLifecycleHtml('reviewed');
    if (!html.includes('is-current') || !html.includes('工程师复核')) throw new Error('lifecycle html wrong');
    const safe = ws.escapeHtml('<img src=x onerror=1>');
    if (safe.includes('<img')) throw new Error('xss escape failed');
    console.log('NODE_STAGE3_OK');
    """
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "NODE_STAGE3_OK" in proc.stdout, (
        f"Node verification failed: stdout={proc.stdout!r}, stderr={proc.stderr!r}"
    )
