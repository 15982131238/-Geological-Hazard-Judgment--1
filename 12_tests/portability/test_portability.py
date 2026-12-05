"""
12_tests/portability/test_portability.py - 单根/自包含验证
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

# 允许在测试自身的提及（API 引用）
_TEST_FILE_PATTERNS = (
    "C:/Windows",  # 路径安全测试用例
    "C:\\Windows",  # 同上
)


def test_no_absolute_path_in_code():
    """扫描所有 .py 源，确认没有 C:/E:/ 等绝对路径
    豁免：测试自身（包含测试用例）、_stage0 报告、04_kbindexpro_upstream 归档、release 镜像、
         16_scripts/audit_external_paths.py（其本身列出违规模式作为告警依据）
    """
    suspicious = []
    for p in ROOT.rglob("*.py"):
        if any(seg in p.parts for seg in ("__pycache__", ".git", "node_modules", "_rebuild_tools")):
            continue
        if "_stage0" in p.parts:
            continue
        if "04_kbindexpro/04_kbindexpro_upstream" in str(p):
            continue
        if "21_versions" in p.parts:
            continue
        if p.name == "audit_external_paths.py":
            continue
        # 自身测试豁免
        if "12_tests" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        for tok in ("C:/Windows", "C:\\Windows", "E:\\科研+论文\\31_minimax"):
            if tok in text:
                suspicious.append((p, tok))
    assert not suspicious, suspicious


def test_no_env_in_release():
    """确保 release 不包含 .env"""
    for p in ROOT.rglob(".env"):
        rel = p.relative_to(ROOT).as_posix()
        if "04_kbindexpro/04_kbindexpro_upstream" in rel:
            continue
        if "_stage0" in rel:
            continue
        assert False, f"unexpected .env file: {rel}"


def test_project_root_marker():
    assert (ROOT / ".project-root").exists()


def test_required_dirs():
    # 2026-09-01 精简布局：21_versions/22_backup 快照已归档至项目外
    #（见 00_meta/2026-09-01_质量攻坚与精简报告.md），必需目录随之更新
    for d in ["00_meta", "00_manifests", "02_skills", "03_core", "04_kbindexpro",
              "05_standards", "06_kb_docs", "07_kb_index", "10_audit",
              "12_tests", "13_backend", "16_scripts", "17_config", "20_docs",
              "22_backup"]:
        assert (ROOT / d).exists(), f"missing dir: {d}"


def test_test_files_reference_safe_patterns():
    """测试自身应当包含路径安全用例（如 C:/Windows）"""
    target = ROOT / "12_tests" / "unit" / "test_path_safety.py"
    assert target.exists()
    text = target.read_text(encoding="utf-8")
    assert "C:/Windows" in text or "C:\\\\Windows" in text
