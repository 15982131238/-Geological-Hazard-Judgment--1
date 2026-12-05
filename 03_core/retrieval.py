"""
retrieval.py - 检索服务接口
- 加载 BM25 索引
- 提供 search(query, top_n) → List[Hit]
- 提供 vector_status 标记未启用向量搜索
- 查询扩展：加载 hazard_vocab.json 的别名/口语词与工程扩展词，
  口语描述（如"山头掉石头"）自动追加规范词（如"崩塌 落石"）再检索
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from typing import Dict, Any, List, Optional
from importlib import util as _u


def _load_bm25():
    here = Path(__file__).parent
    spec = _u.spec_from_file_location("core_bm25_inline", str(here / "bm25.py"))
    m = _u.module_from_spec(spec)
    sys.modules["core_bm25_inline"] = m
    spec.loader.exec_module(m)
    return m.BM25Index


def _load_path_safety():
    here = Path(__file__).parent
    spec = _u.spec_from_file_location("core_path_safety_inline", str(here / "path_safety.py"))
    m = _u.module_from_spec(spec)
    sys.modules["core_path_safety_inline"] = m
    spec.loader.exec_module(m)
    return m


_BM25 = _load_bm25()
_PS = _load_path_safety()


class RetrievalService:
    def __init__(self, index_dir: str = "07_kb_index"):
        self.index_dir = Path(_PS.resolve_relative(index_dir))
        self.bm25: Optional[_BM25] = None
        self.bm25_path: Optional[Path] = None
        self.vector_status = "not_enabled"
        self.doc_store: Dict[str, str] = {}
        self._alias_to_canon: Dict[str, str] = {}  # 别名/口语词 → 规范名
        self._canon_expand: Dict[str, List[str]] = {}  # 规范名 → 工程扩展词
        self._load()
        self._load_vocab()

    def _load_vocab(self):
        """加载术语词表用于查询扩展；文件缺失则静默跳过（不影响原生检索）。"""
        try:
            vp = Path(_PS.resolve_relative(
                "02_skills/geohazard_image_investigator_cn_v1/dictionaries/hazard_vocab.json"))
            if not vp.exists():
                return
            vocab = json.loads(vp.read_text(encoding="utf-8"))
            for canon, aliases in (vocab.get("aliases") or {}).items():
                for a in (aliases or []):
                    a = str(a).strip()
                    if a and a not in self._alias_to_canon:
                        self._alias_to_canon[a] = canon
            for canon, words in (vocab.get("bm25_query_expand") or {}).items():
                self._canon_expand[canon] = [str(w) for w in (words or []) if str(w).strip()]
        except Exception:
            pass

    def expand_query(self, query: str) -> str:
        """口语/别名扩展：命中别名追加规范名+工程扩展词；无命中原样返回。"""
        q = query or ""
        if not q or not self._alias_to_canon:
            return q
        hit_canons: List[str] = []
        for alias, canon in self._alias_to_canon.items():
            if alias in q and canon not in hit_canons:
                hit_canons.append(canon)
        if not hit_canons:
            return q
        extra: List[str] = []
        for canon in hit_canons:
            extra.append(canon)
            extra.extend(self._canon_expand.get(canon, []))
        seen, dedup = set(q.split()), []
        for w in extra:
            if w not in seen:
                seen.add(w)
                dedup.append(w)
        return (q + " " + " ".join(dedup)).strip()

    def _load(self):
        cand = self.index_dir / "bm25_index.json"
        if cand.exists():
            try:
                self.bm25 = _BM25.load(cand)
                self.bm25_path = cand
                for d in self.bm25.docs:
                    self.doc_store[d["doc_id"]] = d["rel"]
            except Exception:
                self.bm25 = None

    def search(self, query: str, top_n: int = 10) -> List[Dict[str, Any]]:
        if self.bm25 is None:
            return []
        return self.bm25.search(self.expand_query(query), top_n=top_n)

    def status(self) -> Dict[str, Any]:
        return {
            "vector_status": self.vector_status,
            "bm25_loaded": self.bm25 is not None,
            "bm25_path": str(self.bm25_path) if self.bm25_path else None,
            "doc_count": len(self.doc_store),
        }
