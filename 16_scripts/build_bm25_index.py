#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_bm25_index.py - 基于 06_kb_docs/ 构建 BM25 索引
- 加载每个 .md 的元数据 + 文本
- 输出 07_kb_index/bm25_index.json
- 输出 07_kb_index/index_manifest.json
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from importlib import util as _u

def load(name, path):
    spec = _u.spec_from_file_location(name, path)
    m = _u.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m

ps = load("core_path_safety", str(ROOT / "03_core" / "path_safety.py"))
tok = load("core_tokenize", str(ROOT / "03_core" / "tokenize.py"))
bm25 = load("core_bm25", str(ROOT / "03_core" / "bm25.py"))


def chunk_text(text: str, chunk_size: int = 800, overlap: int = 80):
    """中文友好：按段落 → 字符切片"""
    if not text:
        return []
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks = []
    cur = ""
    for p in paragraphs:
        if len(cur) + len(p) + 2 <= chunk_size:
            cur = (cur + "\n\n" + p).strip()
        else:
            if cur:
                chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    # 简化重叠：相邻 chunk 共享最后 overlap 字符
    if overlap > 0 and len(chunks) >= 2:
        out = []
        for i, c in enumerate(chunks):
            if i > 0 and overlap > 0:
                tail = chunks[i - 1][-overlap:]
                c = tail + " ... " + c
            out.append(c)
        return out
    return chunks


def main():
    cfg_path = ROOT / "17_config" / "config.yaml"
    # 极简读取 chunk_size
    chunk_size = 800
    overlap = 80
    if cfg_path.exists():
        for line in cfg_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("chunk_size:"):
                try:
                    chunk_size = int(line.split(":", 1)[1].strip())
                except Exception:
                    pass
            if line.startswith("chunk_overlap:"):
                try:
                    overlap = int(line.split(":", 1)[1].strip())
                except Exception:
                    pass

    docs_dir = ps.resolve_relative("06_kb_docs")
    out_dir = ps.resolve_relative("07_kb_index")
    out_dir.mkdir(parents=True, exist_ok=True)

    docs = []
    metas = []
    md_files = sorted([p for p in docs_dir.iterdir() if p.suffix.lower() == ".md"])
    for md_path in md_files:
        meta_path = md_path.with_suffix(".meta.json")
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        text = md_path.read_text(encoding="utf-8")
        # 去掉头部注释
        lines = text.splitlines()
        body_lines = []
        in_header = True
        for ln in lines:
            if in_header and ln.lstrip().startswith("<!--"):
                continue
            in_header = False
            body_lines.append(ln)
        body = "\n".join(body_lines).strip()
        chunks = chunk_text(body, chunk_size=chunk_size, overlap=overlap)
        rel = meta["metadata"]["rel"]
        for i, chunk in enumerate(chunks):
            docs.append({
                "doc_id": f"{Path(rel).stem}::chunk:{i}",
                "rel": f"{rel}#chunk={i}",
                "text": chunk,
                "meta": {
                    "filename": meta["metadata"]["filename"],
                    "code": meta["metadata"]["code"],
                    "year": meta["metadata"]["year"],
                    "title": meta["metadata"]["title"],
                    "domain": meta["metadata"]["domain"],
                    "source_rel": rel,
                    "chunk_index": i,
                },
            })
        metas.append({
            "rel": rel,
            "filename": meta["metadata"]["filename"],
            "code": meta["metadata"]["code"],
            "year": meta["metadata"]["year"],
            "title": meta["metadata"]["title"],
            "domain": meta["metadata"]["domain"],
            "chunk_count": len(chunks),
        })

    idx = bm25.BM25Index.from_docs(docs)
    idx_path = out_dir / "bm25_index.json"
    idx.save(str(idx_path))

    # manifest
    manifest = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "index_dir": "07_kb_index",
        "bm25": {
            "path": "07_kb_index/bm25_index.json",
            "doc_count": len(idx.docs),
            "vocab_size": len(idx.df),
            "avgdl": idx.avgdl,
            "k1": idx.k1,
            "b": idx.b,
            "chunk_size": chunk_size,
            "chunk_overlap": overlap,
        },
        "vector_status": "not_enabled",
        "model_status": "not_configured",
        "documents": metas,
    }
    (out_dir / "index_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Built BM25 index: {len(idx.docs)} chunks, vocab={len(idx.df)}")
    print(f"Index: {idx_path}")
    print(f"Manifest: {out_dir / 'index_manifest.json'}")


if __name__ == "__main__":
    main()
