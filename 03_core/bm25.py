"""
bm25.py - 纯 Python 实现 BM25（无外部依赖）
- 经典 BM25Okapi（k1=1.5, b=0.75）
- 支持构建 / 序列化 / 检索 / Top-N
"""
from __future__ import annotations
import json
import math
import re
from collections import defaultdict, Counter
from pathlib import Path
from typing import Dict, List, Any, Iterable, Tuple


_EN_RE = re.compile(r"[A-Za-z]+(?:[-_/][A-Za-z0-9]+)*")
_NUM_RE = re.compile(r"\d+")
_CJK_RE = re.compile(r"[\u4e00-\u9fa5]")


def tokenize(text: str) -> List[str]:
    """内联 tokenize，避免相对导入"""
    if not text:
        return []
    text = text.lower()
    out: List[str] = []
    for m in _EN_RE.finditer(text):
        t = m.group(0)
        if len(t) >= 2:
            out.append(t)
    for m in _NUM_RE.finditer(text):
        out.append(m.group(0))
    cjk_chars = _CJK_RE.findall(text)
    for c in cjk_chars:
        out.append(c)
    for i in range(len(cjk_chars) - 1):
        out.append(cjk_chars[i] + cjk_chars[i + 1])
    return out


class BM25Index:
    def __init__(self, k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.docs: List[Dict[str, Any]] = []      # 每条: {doc_id, text, tokens, token_freq, length, meta}
        self.doc_lens: List[int] = []
        self.avgdl: float = 0.0
        self.df: Dict[str, int] = defaultdict(int)  # df[t]
        self.tf: List[Dict[str, int]] = []
        self.idf: Dict[str, float] = {}

    @classmethod
    def from_docs(cls, docs: Iterable[Dict[str, Any]], k1: float = 1.5, b: float = 0.75) -> "BM25Index":
        idx = cls(k1=k1, b=b)
        for d in docs:
            idx.add(d)
        idx.finalize()
        return idx

    def add(self, doc: Dict[str, Any]):
        text = doc.get("text", "")
        tokens = tokenize(text)
        freq = Counter(tokens)
        self.docs.append({
            "doc_id": doc.get("doc_id") or doc.get("rel") or str(len(self.docs)),
            "rel": doc.get("rel", ""),
            "text": text,
            "tokens": tokens,
            "token_freq": freq,
            "length": len(tokens),
            "meta": doc.get("meta", {}),
        })
        self.tf.append(dict(freq))
        self.doc_lens.append(len(tokens))
        for t in freq:
            self.df[t] += 1

    def finalize(self):
        n = len(self.docs)
        self.avgdl = (sum(self.doc_lens) / n) if n else 0.0
        self.idf = {}
        for t, df in self.df.items():
            # BM25+ IDF
            self.idf[t] = math.log((n - df + 0.5) / (df + 0.5) + 1.0)

    def search(self, query: str, top_n: int = 10) -> List[Dict[str, Any]]:
        if not self.docs:
            return []
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        scores = []
        for i, freq in enumerate(self.tf):
            s = 0.0
            dl = self.doc_lens[i] or 1
            for t in q_tokens:
                if t not in freq:
                    continue
                f = freq[t]
                idf = self.idf.get(t, 0.0)
                denom = f + self.k1 * (1 - self.b + self.b * dl / max(self.avgdl, 1.0))
                s += idf * (f * (self.k1 + 1)) / denom
            scores.append((s, i))
        scores.sort(key=lambda x: -x[0])
        out = []
        for s, i in scores[:top_n]:
            d = self.docs[i]
            out.append({
                "doc_id": d["doc_id"],
                "rel": d["rel"],
                "score": float(s),
                "snippet": _snippet(d["text"], q_tokens),
                "meta": d["meta"],
            })
        return out

    def save(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "k1": self.k1,
            "b": self.b,
            "avgdl": self.avgdl,
            "docs": [
                {
                    "doc_id": d["doc_id"],
                    "rel": d["rel"],
                    "text": d["text"],
                    "meta": d["meta"],
                }
                for d in self.docs
            ],
            "tf": self.tf,
            "df": dict(self.df),
            "idf": self.idf,
        }
        path.write_text(json.dumps(data, ensure_ascii=False, indent=None), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "BM25Index":
        path = Path(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        idx = cls(k1=data["k1"], b=data["b"])
        for d in data["docs"]:
            tokens = tokenize(d["text"])
            freq = Counter(tokens)
            idx.docs.append({
                "doc_id": d["doc_id"],
                "rel": d["rel"],
                "text": d["text"],
                "tokens": tokens,
                "token_freq": freq,
                "length": len(tokens),
                "meta": d.get("meta", {}),
            })
            idx.tf.append(dict(freq))
            idx.doc_lens.append(len(tokens))
        idx.df = defaultdict(int, data["df"])
        idx.idf = data["idf"]
        idx.avgdl = data["avgdl"]
        return idx


def _snippet(text: str, q_tokens: List[str], context: int = 60, max_len: int = 240) -> str:
    if not text:
        return ""
    lower = text.lower()
    for t in q_tokens:
        idx = lower.find(t.lower())
        if idx >= 0:
            start = max(0, idx - context)
            end = min(len(text), idx + context + len(t))
            snippet = text[start:end].replace("\n", " ")
            if len(snippet) > max_len:
                snippet = snippet[:max_len] + "..."
            return snippet
    return text[:max_len].replace("\n", " ") + ("..." if len(text) > max_len else "")
