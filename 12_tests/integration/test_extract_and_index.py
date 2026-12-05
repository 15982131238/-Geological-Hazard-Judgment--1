"""
12_tests/integration/test_extract_and_index.py - 提取 + 索引
"""
from pathlib import Path
from importlib import util as _u
import sys
import json

ROOT = Path(__file__).resolve().parent.parent.parent
ps = _u.module_from_spec(_u.spec_from_file_location("c_ps", str(ROOT / "03_core" / "path_safety.py")))
sys.modules["c_ps"] = ps
_u.spec_from_file_location("c_ps", str(ROOT / "03_core" / "path_safety.py")).loader.exec_module(ps)


def test_extract_summary_exists():
    summary = ps.resolve_relative("07_kb_index/extract_summary.json")
    assert summary.exists()
    data = json.loads(summary.read_text(encoding="utf-8"))
    assert data["count"] >= 58
    assert data["errors"] == 0


def test_bm25_index_exists():
    idx = ps.resolve_relative("07_kb_index/bm25_index.json")
    assert idx.exists()
    size = idx.stat().st_size
    assert size > 1_000_000  # > 1MB


def test_index_manifest_fields():
    m = ps.resolve_relative("07_kb_index/index_manifest.json")
    assert m.exists()
    data = json.loads(m.read_text(encoding="utf-8"))
    assert "bm25" in data
    assert data["vector_status"] == "not_enabled"
    assert data["model_status"] == "not_configured"
    assert data["bm25"]["doc_count"] > 0
