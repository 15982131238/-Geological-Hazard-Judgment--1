#!/usr/bin/env python3
"""
Stage 1 严格资产、入口耦合与冻结策略生成脚本（只读扫描业务代码，零第三方依赖）
产物：
  1) 12_tests/reports/v3_stage1_audit.json
  2) 00_manifests/v3_freeze_policy.json
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Set

ROOT = Path(__file__).resolve().parents[2]
AUDIT_JSON_PATH = ROOT / "12_tests" / "reports" / "v3_stage1_audit.json"
POLICY_JSON_PATH = ROOT / "00_manifests" / "v3_freeze_policy.json"

MONOLITH_TARGETS = [
    "07_kb_index/bm25_index.json",
    "14_miniapp/static/styles.css",
    "14_miniapp/static/app.js",
    "14_miniapp/static/v2_map.js",
    "14_miniapp/static/v2_export.js",
    "14_miniapp/static/v2_capture.js",
    "14_miniapp/static/v2_result.js",
    "14_miniapp/static/v2_edit.js",
    "13_backend/run_server.py",
    "13_backend/app.py",
    "13_backend/app_v2.py",
    "13_backend/project_auth.py",
    "13_backend/record_routes.py",
    "13_backend/auth_module.py",
    "13_backend/analyze_pipeline.py",
    "03_core/prompt_builder.py",
    "03_core/cost_engine.py",
    "03_core/safety.py",
]

# 绝对保护的安全围栏、防编造、造价纪律与防退化测试清单
PROTECTED_GUARD_TEST_FILES = [
    "12_tests/safety/test_expert_reject_case_01.py",
    "12_tests/safety/test_forbidden_variant_lock.py",
    "12_tests/safety/test_red_team.py",
    "12_tests/cost/test_cost_discipline.py",
    "12_tests/unit/test_safety.py",
    "12_tests/unit/test_statutory_grade_lock.py",
    "12_tests/unit/test_cost_engine.py",
    "12_tests/unit/test_cost_field_chain.py",
    "12_tests/unit/test_cost_fixed_mode.py",
    "12_tests/professional/test_never_degrade.py",
    "12_tests/professional/test_polish_no_fabrication.py",
    "12_tests/professional/test_robust_parse_no_degrade.py",
    "12_tests/portability/test_portability.py",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def file_stat(rel_path: str) -> Dict[str, Any]:
    path = ROOT / rel_path
    if not path.exists():
        return {"path": rel_path, "exists": False}
    size_bytes = path.stat().st_size
    lines = None
    if path.suffix in {".py", ".js", ".css", ".html", ".md", ".json", ".yaml", ".yml"}:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            lines = sum(1 for _ in f)
    return {
        "path": rel_path,
        "exists": True,
        "size_bytes": size_bytes,
        "size_kb": round(size_bytes / 1024, 2),
        "lines": lines,
        "sha256": sha256_file(path),
    }


def analyze_python_ast(rel_path: str) -> Dict[str, Any]:
    path = ROOT / rel_path
    if not path.exists():
        return {"path": rel_path, "exists": False}
    text = path.read_text(encoding="utf-8", errors="ignore")
    tree = ast.parse(text, filename=rel_path)

    imports: Set[str] = set()
    uvicorn_targets: List[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [a.name for a in node.names]
            imports.add(f"{mod}:{','.join(names)}" if mod else f".:{','.join(names)}")
        elif isinstance(node, ast.Call):
            func_name = ""
            if isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            elif isinstance(node.func, ast.Name):
                func_name = node.func.id
            if func_name == "run":
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        uvicorn_targets.append(arg.value)
                    elif isinstance(arg, ast.Name):
                        uvicorn_targets.append(f"<var:{arg.id}>")
                for kw in node.keywords:
                    if kw.arg == "app":
                        if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            uvicorn_targets.append(kw.value.value)
                        elif isinstance(kw.value, ast.Name):
                            uvicorn_targets.append(f"<var:{kw.value.id}>")

    return {
        "path": rel_path,
        "exists": True,
        "imports": sorted(imports),
        "uvicorn_run_targets": uvicorn_targets,
        "mentions_app_v2": bool(re.search(r"\bapp_v2\b", text)),
        "mentions_app_v1": bool(re.search(r"['\"](?:13_backend\.)?app:app['\"]|from\s+(?:13_backend\.)?app\s+import|import\s+(?:13_backend\.)?app\b", text))
            or bool(re.search(r"spec_from_file_location\(\s*[\"'](?:13_backend\.)?app[\"']\s*,", text)),
    }


class HTMLAssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: List[str] = []
        self.stylesheets: List[str] = []
        self.manifests: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag.lower() == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        elif tag.lower() == "link":
            rel = attr_map.get("rel", "").lower()
            href = attr_map.get("href", "")
            if not href:
                return
            if "stylesheet" in rel:
                self.stylesheets.append(href)
            elif "manifest" in rel:
                self.manifests.append(href)


def analyze_index_html(rel_path: str = "14_miniapp/static/index.html") -> Dict[str, Any]:
    path = ROOT / rel_path
    if not path.exists():
        return {"path": rel_path, "exists": False}
    parser = HTMLAssetParser()
    parser.feed(path.read_text(encoding="utf-8", errors="ignore"))
    loads_v1_app_js = any(
        s.split("?")[0].rstrip("/").endswith("/app.js") or s.split("?")[0] == "app.js"
        for s in parser.scripts
    )
    loads_v2_js = [s for s in parser.scripts if "v2_" in s]
    return {
        "path": rel_path,
        "exists": True,
        "stylesheets": parser.stylesheets,
        "scripts": parser.scripts,
        "manifests": parser.manifests,
        "loads_v1_app_js": loads_v1_app_js,
        "v2_scripts_count": len(loads_v2_js),
    }


def inspect_protected_test_file(rel_path: str) -> Dict[str, Any]:
    path = ROOT / rel_path
    if not path.exists():
        return {"path": rel_path, "exists": False}
    text = path.read_text(encoding="utf-8", errors="ignore")
    tree = ast.parse(text, filename=rel_path)

    test_funcs: List[str] = []
    skip_count = 0

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                test_funcs.append(node.name)
            for dec in node.decorator_list:
                dec_src = ast.unparse(dec) if hasattr(ast, "unparse") else ""
                if "skip" in dec_src.lower():
                    skip_count += 1
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in {"skip", "skipTest"}:
                skip_count += 1

    return {
        "path": rel_path,
        "exists": True,
        "sha256": sha256_file(path),
        "test_functions": sorted(set(test_funcs)),
        "test_count": len(set(test_funcs)),
        "baseline_skip_count": skip_count,
    }


def scan_kb_docs(threshold_kb: float = 15.0) -> Dict[str, Any]:
    kb_dir = ROOT / "06_kb_docs"
    truncated, healthy = [], []
    if kb_dir.exists():
        for md in sorted(kb_dir.glob("*.md")):
            kb = round(md.stat().st_size / 1024, 2)
            entry = {"file": md.name, "size_kb": kb}
            if kb < threshold_kb:
                truncated.append(entry)
            else:
                healthy.append(entry)
    return {
        "threshold_kb": threshold_kb,
        "total_md_files": len(truncated) + len(healthy),
        "truncated_count": len(truncated),
        "healthy_count": len(healthy),
        "truncated_files": truncated,
        "largest_10_files": sorted(healthy, key=lambda x: x["size_kb"], reverse=True)[:10],
    }


def scan_bg_images() -> Dict[str, Any]:
    assets_dir = ROOT / "14_miniapp" / "static" / "assets"
    items = []
    if assets_dir.exists():
        for img in sorted(assets_dir.glob("bg-*")):
            items.append({
                "path": img.relative_to(ROOT).as_posix(),
                "size_kb": round(img.stat().st_size / 1024, 2),
            })
    return {
        "count": len(items),
        "total_kb": round(sum(x["size_kb"] for x in items), 2),
        "files": items,
    }


def scan_test_coupling() -> Dict[str, Any]:
    """精确扫描 12_tests/ 中对 app.py / app_v2.py / minipapp / static/app.js 的耦合文件"""
    tests_dir = ROOT / "12_tests"
    buckets: Dict[str, List[str]] = {
        "refs_backend_app_v1": [],
        "refs_backend_app_v2": [],
        "refs_frontend_v1_app_js": [],
        "refs_minipapp_dir": [],
    }
    p_v1 = re.compile(r"(?:from\s+(?:13_backend\.)?app\s+import|import\s+(?:13_backend\.)?app\b|13_backend[/\\]app\.py)")
    p_v2 = re.compile(r"\bapp_v2\b")
    p_appjs = re.compile(r"static[/\\]app\.js|['\"]app\.js['\"]")
    p_minipapp = re.compile(r"\bminipapp\b")

    for py in sorted(tests_dir.rglob("*.py")):
        if "scripts" in py.parts or py.name == "test_v3_stage1_freeze_gate.py":
            continue
        rel = py.relative_to(ROOT).as_posix()
        text = py.read_text(encoding="utf-8", errors="ignore")
        if p_v1.search(text):
            buckets["refs_backend_app_v1"].append(rel)
        if p_v2.search(text):
            buckets["refs_backend_app_v2"].append(rel)
        if p_appjs.search(text):
            buckets["refs_frontend_v1_app_js"].append(rel)
        if p_minipapp.search(text):
            buckets["refs_minipapp_dir"].append(rel)

    return {k: {"count": len(v), "files": v} for k, v in buckets.items()}


def collect_minipapp_hashes() -> Dict[str, str]:
    base = ROOT / "minipapp"
    hashes: Dict[str, str] = {}
    if not base.exists():
        return hashes
    for p in sorted(base.rglob("*")):
        if p.is_file() and p.suffix in {".js", ".json", ".wxml", ".wxss"}:
            hashes[p.relative_to(ROOT).as_posix()] = sha256_file(p)
    return hashes


def main() -> None:
    run_server_ast = analyze_python_ast("13_backend/run_server.py")
    app_v1_ast = analyze_python_ast("13_backend/app.py")
    app_v2_ast = analyze_python_ast("13_backend/app_v2.py")
    index_html_info = analyze_index_html("14_miniapp/static/index.html")
    test_coupling = scan_test_coupling()

    # 基于真实 AST 决定后端主入口与冻结边界
    app_v2_imports_app_v1 = any(
        imp.startswith("app:") or imp == "app" or imp.startswith("13_backend.app")
        for imp in app_v2_ast.get("imports", [])
    )
    if run_server_ast.get("mentions_app_v2"):
        active_backend_entry = "13_backend/app_v2.py"
        freeze_app_v1 = True
    elif run_server_ast.get("mentions_app_v1"):
        active_backend_entry = "13_backend/app.py"
        freeze_app_v1 = False
    else:
        active_backend_entry = "UNKNOWN_REQUIRES_MANUAL_CHECK"
        freeze_app_v1 = False

    # 基于真实 HTML 解析决定前端 app.js 是否冻结
    freeze_v1_app_js = bool(index_html_info.get("exists") and not index_html_info.get("loads_v1_app_js"))

    # 生成冻结文件 SHA-256 哈希锁
    frozen_readonly_hashes: Dict[str, str] = {}
    if freeze_app_v1 and (ROOT / "13_backend/app.py").exists():
        frozen_readonly_hashes["13_backend/app.py"] = sha256_file(ROOT / "13_backend/app.py")
    if freeze_v1_app_js and (ROOT / "14_miniapp/static/app.js").exists():
        frozen_readonly_hashes["14_miniapp/static/app.js"] = sha256_file(ROOT / "14_miniapp/static/app.js")
    frozen_readonly_hashes.update(collect_minipapp_hashes())

    # 采集受保护安全/造价测试基线
    protected_guards = [inspect_protected_test_file(p) for p in PROTECTED_GUARD_TEST_FILES]

    now_utc = datetime.now(timezone.utc).isoformat()

    audit_report = {
        "schema_version": "v3.stage1.audit.1",
        "generated_at_utc": now_utc,
        "entry_resolution": {
            "active_backend_entry": active_backend_entry,
            "app_v2_imports_app_v1": app_v2_imports_app_v1,
            "freeze_backend_app_v1": freeze_app_v1,
            "freeze_frontend_v1_app_js": freeze_v1_app_js,
            "run_server_ast": run_server_ast,
            "app_v1_imports_count": len(app_v1_ast.get("imports", [])),
            "app_v2_imports_count": len(app_v2_ast.get("imports", [])),
            "index_html": index_html_info,
        },
        "monoliths": [file_stat(p) for p in MONOLITH_TARGETS],
        "background_images": scan_bg_images(),
        "kb_docs_audit": scan_kb_docs(threshold_kb=15.0),
        "test_coupling": test_coupling,
        "frontend_directories": {
            "14_miniapp": (ROOT / "14_miniapp").exists(),
            "miniapp_webview": (ROOT / "miniapp_webview").exists(),
            "minipapp": (ROOT / "minipapp").exists(),
        },
    }

    freeze_policy = {
        "schema_version": "v3.stage1.policy.1",
        "generated_at_utc": now_utc,
        "active_write_whitelist": [
            "14_miniapp/static/",
            "13_backend/",
            "03_core/",
            "06_kb_docs/",
            "07_kb_index/",
            "09_model/",
            "12_tests/",
            "00_manifests/",
        ],
        "active_backend_entry": active_backend_entry,
        "active_frontend_entry": "14_miniapp/static/index.html",
        "app_v2_imports_app_v1": app_v2_imports_app_v1,
        "unfrozen_by_stage": [],
        "frozen_readonly_hashes": frozen_readonly_hashes,
        "protected_guard_tests": [g for g in protected_guards if g.get("exists")],
        "missing_guard_tests": [g["path"] for g in protected_guards if not g.get("exists")],
    }

    AUDIT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    POLICY_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    AUDIT_JSON_PATH.write_text(json.dumps(audit_report, ensure_ascii=False, indent=2), encoding="utf-8")
    POLICY_JSON_PATH.write_text(json.dumps(freeze_policy, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[PASS] Audit report saved : {AUDIT_JSON_PATH.relative_to(ROOT).as_posix()}")
    print(f"[PASS] Freeze policy saved: {POLICY_JSON_PATH.relative_to(ROOT).as_posix()}")
    print(f"       Active Backend     : {active_backend_entry} (app_v2 imports app_v1 = {app_v2_imports_app_v1})")
    print(f"       Freeze app.py      : {freeze_app_v1} | Freeze static/app.js: {freeze_v1_app_js}")
    print(f"       Frozen File Count  : {len(frozen_readonly_hashes)}")
    print(f"       Protected Guards   : {len(freeze_policy['protected_guard_tests'])} present, {len(freeze_policy['missing_guard_tests'])} missing")
    print(f"       KB Truncated(<15KB): {audit_report['kb_docs_audit']['truncated_count']}/{audit_report['kb_docs_audit']['total_md_files']}")
    print(f"       BG Images Total    : {audit_report['background_images']['total_kb']} KB ({audit_report['background_images']['count']} files)")


if __name__ == "__main__":
    main()
