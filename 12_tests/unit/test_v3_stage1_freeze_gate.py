"""
v3.0 升级强制门禁测试（自 Stage 1 起永久生效）：
1. 校验审计产物与冻结策略 Schema 完整；
2. 校验冻结只读文件（老版入口 / 重复目录）SHA-256 哈希零篡改；
3. 校验绝对保护的安全围栏与造价纪律测试：文件存在、测试函数零删减、skip 数量零新增；
4. 校验新增 Stage 1 脚本与策略文件不包含硬编码盘符绝对路径。
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUDIT_PATH = ROOT / "12_tests" / "reports" / "v3_stage1_audit.json"
POLICY_PATH = ROOT / "00_manifests" / "v3_freeze_policy.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _inspect_test_ast(path: Path) -> tuple[set[str], int]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    tree = ast.parse(text, filename=str(path))
    funcs: set[str] = set()
    skips = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                funcs.add(node.name)
            for dec in node.decorator_list:
                dec_src = ast.unparse(dec) if hasattr(ast, "unparse") else ""
                if "skip" in dec_src.lower():
                    skips += 1
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in {"skip", "skipTest"}:
                skips += 1
    return funcs, skips


def test_stage1_artifacts_exist_and_schema_valid():
    assert AUDIT_PATH.exists(), f"Missing audit file: {AUDIT_PATH}"
    assert POLICY_PATH.exists(), f"Missing freeze policy: {POLICY_PATH}"

    audit = json.loads(AUDIT_PATH.read_text(encoding="utf-8"))
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))

    assert audit.get("schema_version") == "v3.stage1.audit.1"
    assert "entry_resolution" in audit and "kb_docs_audit" in audit and "monoliths" in audit
    assert policy.get("schema_version") == "v3.stage1.policy.1"
    assert policy.get("active_backend_entry") in {"13_backend/app_v2.py", "13_backend/app.py"}, (
        f"Unresolved backend entry: {policy.get('active_backend_entry')}"
    )
    assert len(policy.get("protected_guard_tests", [])) >= 10, "Protected guard test list unexpectedly small"


def test_frozen_readonly_files_unmodified():
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    unfrozen = set(policy.get("unfrozen_by_stage", []))
    violations = []

    for rel_path, expected_hash in policy.get("frozen_readonly_hashes", {}).items():
        if rel_path in unfrozen:
            continue
        target = ROOT / rel_path
        if not target.exists():
            violations.append(f"DELETED frozen file: {rel_path}")
            continue
        actual_hash = _sha256(target)
        if actual_hash != expected_hash:
            violations.append(f"MODIFIED frozen file: {rel_path} (expected {expected_hash[:12]}, got {actual_hash[:12]})")

    assert not violations, "Frozen file policy violated:\n" + "\n".join(violations)


def test_protected_guard_tests_intact_and_no_new_skips():
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    violations = []

    for item in policy.get("protected_guard_tests", []):
        rel_path = item["path"]
        target = ROOT / rel_path
        if not target.exists():
            violations.append(f"MISSING protected test file: {rel_path}")
            continue
        current_funcs, current_skips = _inspect_test_ast(target)
        missing_funcs = set(item["test_functions"]) - current_funcs
        if missing_funcs:
            violations.append(f"REMOVED test functions in {rel_path}: {sorted(missing_funcs)}")
        if current_skips > item["baseline_skip_count"]:
            violations.append(
                f"NEW skip added in {rel_path}: baseline={item['baseline_skip_count']}, current={current_skips}"
            )

    assert not violations, "Protected safety/cost tests tampered:\n" + "\n".join(violations)


def test_stage1_files_free_of_hardcoded_drive_paths():
    drive_pat = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\")
    checked = [
        ROOT / "12_tests" / "scripts" / "stage1_audit.py",
        ROOT / "12_tests" / "scripts" / "stage1_run_baseline.py",
        POLICY_PATH,
    ]
    hits = []
    for p in checked:
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        if drive_pat.search(text):
            hits.append(p.relative_to(ROOT).as_posix())
    assert not hits, f"Hardcoded Windows drive path detected in: {hits}"
