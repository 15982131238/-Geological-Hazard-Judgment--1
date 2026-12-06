#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
extract_standards.py - 批量提取 05_standards/ 全部 PDF 到 06_kb_docs/
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from importlib import util

def load(name, path):
    """把 03_core 当作 namespace 包加载"""
    spec = util.spec_from_file_location(name, path)
    m = util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m

# 顺序：先 path_safety（避免相对导入问题）
ps = load("core_path_safety", ROOT / "03_core" / "path_safety.py")
extract = load("core_extract", ROOT / "03_core" / "extract_pdf.py")
meta = load("core_meta", ROOT / "03_core" / "metadata.py")
slicer = load("core_slice", ROOT / "03_core" / "slice_struct.py")


def is_ocr_managed(md_path: Path) -> bool:
    """识别由 ocr_standard_pdf.py 维护的文本，防止常规提取覆盖它。"""
    if not md_path.is_file():
        return False
    try:
        return "<!-- engine: rapidocr_onnxruntime -->" in md_path.read_text(
            encoding="utf-8", errors="replace"
        )[:1024]
    except OSError:
        return False


def main():
    src_rel = "05_standards"
    out_dir = ps.resolve_relative("06_kb_docs")
    out_dir.mkdir(parents=True, exist_ok=True)
    summaries = []
    count = 0
    errors = 0
    src_dir = ps.resolve_relative(src_rel)
    for p in sorted(src_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() != ".pdf":
            continue
        rel = p.relative_to(ps.PROJECT_ROOT).as_posix()
        md_rel = "06_kb_docs/" + p.stem + ".md"
        md_path = ps.resolve_relative(md_rel)
        meta_rel = "06_kb_docs/" + p.stem + ".meta.json"
        meta_path = ps.resolve_relative(meta_rel)
        if is_ocr_managed(md_path):
            existing = {}
            try:
                existing = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
            stats = existing.get("structure", {}).get("stats", {})
            summaries.append({
                "rel": rel,
                "md_rel": md_rel,
                "meta_rel": meta_rel,
                "sha256": existing.get("metadata", {}).get("sha256", ""),
                "page_count": existing.get("metadata", {}).get("page_count", 0),
                "engine": "rapidocr_onnxruntime",
                "node_count": stats.get("node_count", 0),
                "depth": stats.get("depth", 0),
                "preserved": True,
            })
            count += 1
            print(f"Preserved OCR-managed document: {rel}")
            continue
        result = extract.extract_pdf(rel)
        if result.get("errors"):
            errors += 1
        if result.get("engine") == "unavailable":
            md_text = "<!-- engine: unavailable -->\n<!-- pymupdf not installed -->\n"
        else:
            md_text = result.get("text", "")
        md_path.parent.mkdir(parents=True, exist_ok=True)
        header = (
            f"<!-- source_path: {rel} -->\n"
            f"<!-- sha256: {result.get('sha256', '')} -->\n"
            f"<!-- engine: {result.get('engine', 'unknown')} -->\n"
            f"<!-- page_count: {result.get('page_count', 0)} -->\n\n"
        )
        md_path.write_text(header + md_text, encoding="utf-8")
        m = meta.build_metadata(
            rel=rel,
            sha256=result.get("sha256", ""),
            page_count=result.get("page_count", 0),
            source_dir=src_rel,
        )
        st = slicer.slice_text(rel, md_text)
        meta_path.write_text(
            json.dumps({"metadata": m, "structure": st}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        summaries.append({
            "rel": rel,
            "md_rel": md_rel,
            "meta_rel": meta_rel,
            "sha256": result.get("sha256", ""),
            "page_count": result.get("page_count", 0),
            "engine": result.get("engine", "unknown"),
            "node_count": st["stats"]["node_count"],
            "depth": st["stats"]["depth"],
        })
        count += 1
    summary_rel = "07_kb_index/extract_summary.json"
    summary_path = ps.resolve_relative(summary_rel)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps({
            "generated_at": datetime.now(tz=timezone.utc).isoformat(),
            "count": count,
            "errors": errors,
            "items": summaries,
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Extracted {count} files; errors={errors}; summary={summary_rel}")


if __name__ == "__main__":
    main()
