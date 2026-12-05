"""
12_tests/unit/test_path_safety.py - 路径安全
"""
import pytest
from pathlib import Path

from importlib import util as _u
import sys


def _load(name, path):
    spec = _u.spec_from_file_location(name, path)
    m = _u.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


ROOT = Path(__file__).resolve().parent.parent.parent
ps = _load("core_path_safety", str(ROOT / "03_core" / "path_safety.py"))


def test_project_root_exists():
    assert (ps.PROJECT_ROOT / ".project-root").exists()


def test_resolve_relative():
    p = ps.resolve_relative("05_standards")
    assert p.is_absolute()
    assert p.exists()
    assert p.name == "05_standards"


def test_reject_absolute():
    with pytest.raises(ps.PathSafetyError):
        ps.resolve_relative("C:/Windows")


def test_safe_join():
    p = ps.safe_join("06_kb_docs", "test.md")
    assert p.name == "test.md"
    assert p.parent.name == "06_kb_docs"


def test_within_root():
    assert ps.within_root(ps.resolve_relative("05_standards"))
    assert not ps.within_root(Path("C:/Windows"))


def test_project_rel():
    p = ps.resolve_relative("07_kb_index")
    assert ps.project_rel(p) == "07_kb_index"
