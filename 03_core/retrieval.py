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
try:
    from .kb_fts5 import FTS5KnowledgeStore as _FTS5KS
except Exception:
    _FTS5KS = None
_PS = _load_path_safety()


class RetrievalService:
    def __init__(self, index_dir: str = "07_kb_index", use_fts5: bool = True):
        self.index_dir = Path(_PS.resolve_relative(index_dir))
        self.bm25: Optional[_BM25] = None
        self.bm25_path: Optional[Path] = None
        self.vector_status = "not_enabled"
        self.doc_store: Dict[str, str] = {}
        self._alias_to_canon: Dict[str, str] = {}  # 别名/口语词 → 规范名
        self._canon_expand: Dict[str, List[str]] = {}  # 规范名 → 工程扩展词
        # Stage 5：FTS5 优先（不加载 40MB JSON 进内存）；.db 缺失或显式关用时回退老 BM25
        self.fts5 = None
        if use_fts5:
            try:
                from .kb_fts5 import FTS5KnowledgeStore as _FKS
                fts_db = self.index_dir / "kb_fts5.db"
                if fts_db.exists():
                    self.fts5 = _FKS(fts_db)
            except Exception:
                self.fts5 = None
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
        # Stage 5：FTS5 已就绪时不再把 40MB bm25_index.json 读进进程内存
        # （常驻内存降 >85%）；JSON 仍保留在磁盘作为 .db 缺失时的回退。
        if self.fts5 is not None:
            self.doc_store = {}
            return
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
        expanded = self.expand_query(query)
        # Stage 5：SQLite FTS5 优先路径（内存 <10MB、检索毫秒级、领域加权+空壳降权）
        if self.fts5 is not None:
            try:
                hits = self.fts5.search(expanded, top_k=top_n)
                out: List[Dict[str, Any]] = []
                for h in hits:
                    # 字段适配为老 BM25 调用方期望格式（meta.code/title、rel、snippet），
                    # 并新增 chunk_id/domain/is_stub 供 Stage 6 原文抽屉与降权审计。
                    out.append({
                        "doc_id": h["doc_id"],
                        "rel": h.get("rel") or f"06_kb_docs/{h['doc_id']}.md",
                        "score": h["score"],
                        "snippet": (h.get("text") or "")[:200],
                        "text": h.get("text") or "",
                        "meta": {
                            "code": h.get("standard_code", ""),
                            "title": h.get("standard_title", ""),
                            "filename": h.get("doc_id", ""),
                        },
                        "chunk_id": h["chunk_id"],
                        "domain": h.get("domain", ""),
                        "is_stub": bool(h.get("is_stub")),
                    })
                return out
            except Exception:
                pass   # FTS5 异常平滑回退老 BM25
        if self.bm25 is None:
            return []
        return self.bm25.search(expanded, top_n=top_n)

    def get_standard_clause(self, chunk_id: str) -> Optional[Dict[str, Any]]:
        """Stage 5：按 chunk_id 精确溯源规范原文（供后端条文 API / Stage 6 原文抽屉）。"""
        if self.fts5 is None:
            return None
        return self.fts5.get_chunk_by_id(chunk_id)

    def status(self) -> Dict[str, Any]:
        # bm25_loaded 在 FTS5 模式下语义为「检索就绪」（health 端点字段向后兼容）
        fts5_ready = self.fts5 is not None
        return {
            "vector_status": self.vector_status,
            "bm25_loaded": fts5_ready or self.bm25 is not None,
            "bm25_path": str(self.bm25_path) if self.bm25_path else None,
            "doc_count": len(self.doc_store) if not fts5_ready else self._fts5_chunk_count(),
            "fts5_loaded": fts5_ready,
        }

    def _fts5_chunk_count(self) -> int:
        try:
            import sqlite3
            conn = sqlite3.connect(str(self.index_dir / "kb_fts5.db"))
            row = conn.execute("SELECT value FROM kb_meta WHERE key='chunk_count'").fetchone()
            conn.close()
            return int(row[0]) if row else 0
        except Exception:
            return 0



# Stage 5/6：默认 FTS5 库路径与条文溯源封装（供 v3_stage6_routes 与 Stage 6 前端抽屉）
DEFAULT_FTS5_DB = _PS.resolve_relative("07_kb_index/kb_fts5.db")


def get_standard_clause(chunk_id: str):
    """按 chunk_id 精确溯源规范原文（模块级封装，路由直接调用）。"""
    try:
        return _FTS5KS(DEFAULT_FTS5_DB).get_chunk_by_id(chunk_id)
    except Exception:
        return None


def get_default_fts5_db():
    return DEFAULT_FTS5_DB
