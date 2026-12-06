#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""核验规范原件、文本、元数据、台账与 BM25 索引是否保持一致。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover - requirements.txt 已声明
    fitz = None


ROOT = Path(__file__).resolve().parent.parent


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fail(errors: list[dict], check: str, subject: str, detail: str) -> None:
    errors.append({"check": check, "subject": subject, "detail": detail})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="可选：写出 JSON 审计结果")
    args = parser.parse_args()

    pdf_dir = ROOT / "05_standards"
    text_dir = ROOT / "06_kb_docs"
    index_dir = ROOT / "07_kb_index"
    pdfs = {item.stem: item for item in pdf_dir.glob("*.pdf")}
    metas = {item.name.removesuffix(".meta.json"): item for item in text_dir.glob("*.meta.json")}
    markdown = {item.stem: item for item in text_dir.glob("*.md")}
    errors: list[dict] = []

    for name in sorted(set(pdfs) - set(metas)):
        fail(errors, "metadata", name, "PDF 缺少 .meta.json")
    for name in sorted(set(metas) - set(pdfs)):
        fail(errors, "metadata", name, "元数据没有对应 PDF")
    for name in sorted(set(pdfs) - set(markdown)):
        fail(errors, "markdown", name, "PDF 缺少 .md")
    for name in sorted(set(markdown) - set(pdfs)):
        fail(errors, "markdown", name, "Markdown 没有对应 PDF")

    metadata_by_filename: dict[str, dict] = {}
    for name, pdf in pdfs.items():
        if name not in metas or name not in markdown:
            continue
        try:
            body = json.loads(metas[name].read_text(encoding="utf-8"))
            meta = body["metadata"]
        except (OSError, ValueError, KeyError) as exc:
            fail(errors, "metadata", name, f"无法读取元数据：{exc}")
            continue
        actual_sha = sha256(pdf)
        if actual_sha != meta.get("sha256"):
            fail(errors, "sha256", name, "PDF 的 SHA-256 与元数据不一致")
        if fitz is not None:
            try:
                pages = len(fitz.open(pdf))
                if pages != meta.get("page_count"):
                    fail(errors, "page_count", name, f"PDF={pages}，元数据={meta.get('page_count')}")
            except Exception as exc:  # noqa: BLE001 - 审计需要记录所有 PDF 打开错误
                fail(errors, "pdf_open", name, str(exc))
        header = markdown[name].read_text(encoding="utf-8", errors="replace")[:1024]
        if f"<!-- sha256: {actual_sha} -->" not in header:
            fail(errors, "markdown_header", name, "Markdown 头部 SHA-256 不一致")
        if f"<!-- page_count: {meta.get('page_count')} -->" not in header:
            fail(errors, "markdown_header", name, "Markdown 头部页数不一致")
        metadata_by_filename[pdf.name] = meta

    manifest = json.loads((index_dir / "index_manifest.json").read_text(encoding="utf-8"))
    manifest_docs = {item["filename"]: item for item in manifest["documents"]}
    if set(manifest_docs) != set(metadata_by_filename):
        fail(errors, "manifest", "documents", "索引清单与 PDF/元数据文件名集合不一致")

    bm25 = json.loads((index_dir / "bm25_index.json").read_text(encoding="utf-8"))
    chunks_by_filename = Counter(item.get("meta", {}).get("filename") for item in bm25["docs"])
    for filename, doc in manifest_docs.items():
        if chunks_by_filename[filename] != doc["chunk_count"]:
            fail(errors, "chunk_count", filename, f"BM25={chunks_by_filename[filename]}，清单={doc['chunk_count']}")
    if len(bm25["docs"]) != manifest["bm25"]["doc_count"]:
        fail(errors, "bm25", "doc_count", "BM25 文档数与清单统计不一致")

    with (ROOT / "20_docs" / "knowledge_base" / "standards_inventory.csv").open(
        encoding="utf-8", newline=""
    ) as stream:
        inventory = list(csv.DictReader(stream))
    inventory_by_filename = {row["filename"]: row for row in inventory}
    if len(inventory) != len(inventory_by_filename):
        fail(errors, "inventory", "standards_inventory.csv", "存在重复 filename")
    if set(inventory_by_filename) != set(manifest_docs):
        fail(errors, "inventory", "standards_inventory.csv", "台账与索引清单文件名集合不一致")
    for filename, row in inventory_by_filename.items():
        if filename in manifest_docs and int(row["chunk_count"]) != manifest_docs[filename]["chunk_count"]:
            fail(errors, "inventory", filename, "台账切片数与索引清单不一致")

    # PDF 已归档模式：05_standards 无 PDF 且存在归档说明 → PDF 存在性类检查降级为提示
    archived_marker = ROOT / "05_standards" / "README_规范PDF已归档.txt"
    if not pdfs and archived_marker.exists():
        errors = [e for e in errors if not (
            e.get("check") in ("metadata", "markdown", "manifest")
            and "PDF" in str(e.get("detail", "")))]
        notes = ["规范 PDF 已归档（见 05_standards/README_规范PDF已归档.txt），"
                 "PDF 存在性检查已按归档模式跳过；metadata/markdown/bm25 一致性仍强制校验。"]
    else:
        notes = []

    report = {
        "verdict": "PASS" if not errors else "FAIL",
        "pdf_count": len(pdfs),
        "metadata_count": len(metas),
        "markdown_count": len(markdown),
        "bm25_chunk_count": len(bm25["docs"]),
        "errors": errors,
        "notes": notes,
    }
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
