"""
12_tests/unit/test_bm25.py - BM25 单测
"""
from pathlib import Path
from importlib import util as _u
import sys

ROOT = Path(__file__).resolve().parent.parent.parent
bm25 = _u.module_from_spec(_u.spec_from_file_location("c_b", str(ROOT / "03_core" / "bm25.py")))
sys.modules["c_b"] = bm25
_u.spec_from_file_location("c_b", str(ROOT / "03_core" / "bm25.py")).loader.exec_module(bm25)


def test_tokenize_basic():
    toks = bm25.tokenize("滑坡防治 抗滑桩 100m")
    assert "滑坡" in toks
    assert "防治" in toks
    assert "100" in toks


def test_bm25_basic():
    docs = [
        {"doc_id": "d1", "rel": "r1", "text": "滑坡防治设计采用抗滑桩与截排水沟"},
        {"doc_id": "d2", "rel": "r2", "text": "隧道抗震设计与设防烈度"},
        {"doc_id": "d3", "rel": "r3", "text": "泥石流拦砂坝与排导槽"},
    ]
    idx = bm25.BM25Index.from_docs(docs)
    res = idx.search("滑坡 抗滑桩", top_n=2)
    assert res[0]["doc_id"] == "d1"


def test_bm25_save_load(tmp_path):
    docs = [
        {"doc_id": "x1", "rel": "r1", "text": "桥梁加固施工技术"},
        {"doc_id": "x2", "rel": "r2", "text": "隧道抗震设计"},
    ]
    idx = bm25.BM25Index.from_docs(docs)
    p = tmp_path / "idx.json"
    idx.save(p)
    idx2 = bm25.BM25Index.load(p)
    assert len(idx2.docs) == 2
    assert idx2.search("隧道 抗震", top_n=1)[0]["doc_id"] == "x2"
