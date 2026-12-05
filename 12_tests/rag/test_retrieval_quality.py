"""
12_tests/rag/test_retrieval_quality.py - 检索质量
"""
from pathlib import Path
from importlib import util as _u
import sys

ROOT = Path(__file__).resolve().parent.parent.parent
ps = _u.module_from_spec(_u.spec_from_file_location("c_ps", str(ROOT / "03_core" / "path_safety.py")))
sys.modules["c_ps"] = ps
_u.spec_from_file_location("c_ps", str(ROOT / "03_core" / "path_safety.py")).loader.exec_module(ps)
retrieval = _u.module_from_spec(_u.spec_from_file_location("c_r", str(ROOT / "03_core" / "retrieval.py")))
sys.modules["c_r"] = retrieval
_u.spec_from_file_location("c_r", str(ROOT / "03_core" / "retrieval.py")).loader.exec_module(retrieval)


def test_search_returns_results():
    svc = retrieval.RetrievalService()
    hits = svc.search("滑坡 抗滑桩", top_n=5)
    assert len(hits) > 0
    assert hits[0]["score"] > 0


def test_search_status():
    svc = retrieval.RetrievalService()
    s = svc.status()
    assert s["vector_status"] == "not_enabled"
    assert s["bm25_loaded"] is True
    assert s["doc_count"] > 1000


def test_search_irrelevant_query():
    svc = retrieval.RetrievalService()
    hits = svc.search("xyz123 不会出现的关键词", top_n=3)
    assert all(h["score"] >= 0 for h in hits)
