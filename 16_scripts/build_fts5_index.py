#!/usr/bin/env python3
"""
Stage 5 知识库建库与空壳规范分级审计脚本（零第三方依赖）
功能：
  1. 扫描 06_kb_docs/*.md，按章节/条文切块并标注专业领域与 is_stub（空壳降权标记）；
  2. 构建 07_kb_index/kb_fts5.db（替代常驻内存 40MB bm25_index.json）；
  3. 输出 07_kb_index/kb_repair_manifest.json（将 <15KB 空壳规范按 P0/P1/P2 分级并生成 OCR 补全命令，绝不编造条文）。
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from importlib import import_module

kb_fts5 = import_module("03_core.kb_fts5")

KB_DOCS_DIR = ROOT / "06_kb_docs"
FTS5_DB_PATH = ROOT / "07_kb_index" / "kb_fts5.db"
REPAIR_MANIFEST_PATH = ROOT / "07_kb_index" / "kb_repair_manifest.json"
STUB_SIZE_THRESHOLD_BYTES = 15 * 1024

CODE_RE = re.compile(r"((?:GB|JTG|JGJ|DZ|SL|TB)[_\s/-]*T?\s*[A-Z]?\d[\d.\-—]*)", re.IGNORECASE)
HEADING_RE = re.compile(r"^(#{1,4}\s+.+|\d+(?:\.\d+){1,3}\s+.+)$")


def parse_standard_meta(filename: str) -> tuple[str, str]:
    stem = Path(filename).stem
    m = CODE_RE.search(stem)
    code = re.sub(r"\s+", " ", m.group(1)).replace("_", "/").strip() if m else stem[:24]
    title = stem
    return code, title


def slice_markdown_into_chunks(md_path: Path, max_chars: int = 850) -> List[Dict[str, Any]]:
    raw = md_path.read_text(encoding="utf-8", errors="ignore")
    size_bytes = md_path.stat().st_size
    is_stub = size_bytes < STUB_SIZE_THRESHOLD_BYTES
    std_code, std_title = parse_standard_meta(md_path.name)
    domain = kb_fts5.classify_standard_domain(std_code, std_title)
    doc_id = md_path.stem

    chunks: List[Dict[str, Any]] = []
    current_clause = "总则/概述"
    buf: List[str] = []
    buf_len = 0

    def flush() -> None:
        nonlocal buf, buf_len
        text = "\n".join(buf).strip()
        if len(text) >= 20:
            idx = len(chunks) + 1
            rel = f"06_kb_docs/{md_path.name}#chunk={idx}"
            chunks.append({
                "chunk_id": f"{doc_id}::c{idx:04d}",
                "doc_id": doc_id,
                "rel": rel,
                "standard_code": std_code,
                "standard_title": std_title,
                "clause_no": current_clause[:80],
                "domain": domain,
                "is_stub": is_stub,
                "raw_text": text,
            })
        buf = []
        buf_len = 0

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if HEADING_RE.match(stripped) and buf_len >= 120:
            flush()
            current_clause = stripped.lstrip("# ").strip()
        elif HEADING_RE.match(stripped) and buf_len == 0:
            current_clause = stripped.lstrip("# ").strip()
        buf.append(stripped)
        buf_len += len(stripped)
        if buf_len >= max_chars:
            flush()
    flush()
    return chunks


def classify_repair_priority(domain: str, filename: str) -> str:
    if domain in {"geohazard", "highway_subgrade", "highway_cost"} or re.search(r"(3370\.1|F90|3660)", filename):
        return "P0_地灾与路基核心必补"
    if domain == "highway_tunnel" or re.search(r"(B01|D60|D63|E40|E60|F80)", filename):
        return "P1_公路勘测桥隧常用"
    return "P2_低频辅助规范"


def main() -> None:
    t0 = time.perf_counter()
    md_files = sorted(KB_DOCS_DIR.glob("*.md"))
    all_chunks: List[Dict[str, Any]] = []
    repair_items: List[Dict[str, Any]] = []
    domain_counts: Dict[str, int] = {}

    for md in md_files:
        size_bytes = md.stat().st_size
        std_code, std_title = parse_standard_meta(md.name)
        domain = kb_fts5.classify_standard_domain(std_code, std_title)
        domain_counts[domain] = domain_counts.get(domain, 0) + 1

        file_chunks = slice_markdown_into_chunks(md)
        all_chunks.extend(file_chunks)

        if size_bytes < STUB_SIZE_THRESHOLD_BYTES:
            repair_items.append({
                "priority": classify_repair_priority(domain, md.name),
                "file": md.name,
                "standard_code": std_code,
                "domain": domain,
                "size_kb": round(size_bytes / 1024, 2),
                "chunk_count": len(file_chunks),
                "suggested_command": f'python 16_scripts/ocr_standard_pdf.py --input "05_standards/{md.stem}.pdf" --output "06_kb_docs/{md.name}"',
            })

    store = kb_fts5.FTS5KnowledgeStore(FTS5_DB_PATH)
    total_chunks = store.rebuild_from_chunks(
        all_chunks,
        meta={
            "built_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_md_count": str(len(md_files)),
            "stub_md_count": str(len(repair_items)),
        },
    )
    elapsed = round(time.perf_counter() - t0, 2)

    repair_items.sort(key=lambda x: (x["priority"], x["file"]))
    manifest = {
        "schema_version": "v3.stage5.kb_repair.1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "fts5_db_path": FTS5_DB_PATH.relative_to(ROOT).as_posix(),
        "fts5_db_size_mb": round(FTS5_DB_PATH.stat().st_size / (1024 * 1024), 2),
        "total_md_files": len(md_files),
        "total_chunks": total_chunks,
        "domain_doc_distribution": domain_counts,
        "stub_threshold_kb": STUB_SIZE_THRESHOLD_BYTES // 1024,
        "stub_total": len(repair_items),
        "p0_count": sum(1 for x in repair_items if x["priority"].startswith("P0")),
        "p1_count": sum(1 for x in repair_items if x["priority"].startswith("P1")),
        "p2_count": sum(1 for x in repair_items if x["priority"].startswith("P2")),
        "missing_recommended_standards": [
            "JTG/T 3334-2018 公路滑坡防治设计规范",
            "DZ/T 0219-2006 滑坡防治工程设计与施工技术规范",
            "DZ/T 0220-2006 泥石流灾害防治工程勘查规范",
        ],
        "repair_queue": repair_items,
    }
    REPAIR_MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[PASS] FTS5 DB built: {FTS5_DB_PATH.relative_to(ROOT).as_posix()} "
        f"({manifest['fts5_db_size_mb']} MB, {total_chunks} chunks from {len(md_files)} docs in {elapsed}s)"
    )
    print(
        f"[INFO] Repair manifest: {manifest['stub_total']} stubs "
        f"(P0={manifest['p0_count']}, P1={manifest['p1_count']}, P2={manifest['p2_count']})"
    )


if __name__ == "__main__":
    main()
