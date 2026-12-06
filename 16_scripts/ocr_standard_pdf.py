#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将单份已授权、但内嵌中文编码异常的标准 PDF OCR 后写入知识库。

用法：
    python 16_scripts/ocr_standard_pdf.py "05_standards/GB_T 40112-2021 地质灾害危险性评估规范.pdf"

仅处理项目内 ``05_standards/`` 下的 PDF。此脚本不改变原件，只更新
对应的 ``06_kb_docs/*.md`` 和 ``*.meta.json``；运行后需重建 BM25 索引。
"""
from __future__ import annotations

import argparse
import json
import sys
from importlib import util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load(name: str, path: Path):
    spec = util.spec_from_file_location(name, path)
    module = util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ps = load("core_path_safety_ocr", ROOT / "03_core" / "path_safety.py")
extract = load("core_extract_ocr", ROOT / "03_core" / "extract_pdf.py")
metadata = load("core_metadata_ocr", ROOT / "03_core" / "metadata.py")
slicer = load("core_slice_ocr", ROOT / "03_core" / "slice_struct.py")


def ocr_pdf(rel: str, scale: float = 2.0) -> tuple[str, int]:
    try:
        import fitz
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:  # pragma: no cover - environment guard
        raise SystemExit(f"缺少 OCR 依赖：{exc}") from exc

    source = ps.resolve_relative(rel)
    if source.suffix.lower() != ".pdf" or source.parent != ps.resolve_relative("05_standards"):
        raise SystemExit("只允许处理 05_standards/ 下的单个 PDF")

    engine = RapidOCR()
    document = fitz.open(source)
    parts: list[str] = []
    try:
        for page_no, page in enumerate(document, start=1):
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            result, _ = engine(pixmap.tobytes("png"))
            lines = [item[1].strip() for item in (result or []) if item[1].strip()]
            parts.append(f"<!--PAGE:{page_no}-->\n" + "\n".join(lines))
    finally:
        document.close()
    return "\n\n".join(parts), len(parts)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", help="05_standards/ 下的相对 PDF 路径")
    parser.add_argument("--scale", type=float, default=2.0, help="渲染倍率，默认 2.0")
    args = parser.parse_args()

    rel = Path(args.source).as_posix()
    text, pages = ocr_pdf(rel, args.scale)
    source = ps.resolve_relative(rel)
    digest = extract.sha256_file(source)
    md_rel = f"06_kb_docs/{source.stem}.md"
    md_path = ps.resolve_relative(md_rel)
    header = (
        f"<!-- source_path: {rel} -->\n"
        f"<!-- sha256: {digest} -->\n"
        "<!-- engine: rapidocr_onnxruntime -->\n"
        f"<!-- page_count: {pages} -->\n\n"
    )
    md_path.write_text(header + text, encoding="utf-8")

    record = metadata.build_metadata(
        rel=rel, sha256=digest, page_count=pages, source_dir="05_standards"
    )
    structure = slicer.slice_text(rel, text)
    meta_path = ps.resolve_relative(f"06_kb_docs/{source.stem}.meta.json")
    meta_path.write_text(
        json.dumps({"metadata": record, "structure": structure}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"OCR complete: {rel}; pages={pages}; chars={len(text)}; md={md_rel}")


if __name__ == "__main__":
    main()
