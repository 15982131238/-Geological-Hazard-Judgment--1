"""
extract_pdf.py - PDF 文本提取
- 优先使用 PyMuPDF（已确认 1.27.2.3）
- 不可用时降级为标记 unavailable
- 输出每页 `<!--PAGE:N-->` 标记
- 路径：调用方传入 resolve 函数（默认 = path_safety.resolve_relative）
"""
from __future__ import annotations
import hashlib
from pathlib import Path
from typing import Dict, Any, Callable

CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            data = f.read(CHUNK)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


def discover_pymupdf():
    try:
        import fitz  # type: ignore
        return fitz
    except Exception:
        return None


def extract_pdf(rel: str, resolve: Callable[[str], Path] = None) -> Dict[str, Any]:
    """提取 PDF 文本。
    返回结构：
    {
      "rel": str,
      "abs": str,
      "sha256": str,
      "engine": "pymupdf" | "unavailable",
      "page_count": int,
      "text": str,
      "pages": [{"n": int, "text": str, "len": int}],
      "errors": [],
    }
    """
    if resolve is None:
        # 延迟加载 path_safety
        from importlib import util as _u
        import sys as _sys
        here = Path(__file__).parent
        spec = _u.spec_from_file_location("core_path_safety", str(here / "path_safety.py"))
        m = _u.module_from_spec(spec)
        _sys.modules["core_path_safety"] = m
        spec.loader.exec_module(m)
        resolve = m.resolve_relative
    abs_path = resolve(rel)
    if not abs_path.exists():
        return {"rel": rel, "errors": [f"file not found: {rel}"], "engine": "unavailable"}
    try:
        digest = sha256_file(abs_path)
    except OSError as e:
        return {"rel": rel, "errors": [f"hash error: {e}"], "engine": "unavailable"}
    fitz = discover_pymupdf()
    if fitz is None:
        return {
            "rel": rel,
            "abs": str(abs_path),
            "sha256": digest,
            "engine": "unavailable",
            "page_count": 0,
            "text": "",
            "pages": [],
            "errors": ["pymupdf not installed"],
        }
    pages = []
    full_text_parts = []
    try:
        doc = fitz.open(str(abs_path))
    except Exception as e:
        return {
            "rel": rel,
            "abs": str(abs_path),
            "sha256": digest,
            "engine": "pymupdf_error",
            "page_count": 0,
            "text": "",
            "pages": [],
            "errors": [f"open: {e}"],
        }
    errors = []
    for i, page in enumerate(doc, start=1):
        try:
            txt = page.get_text("text") or ""
        except Exception as e:
            txt = ""
            errors.append(f"page {i}: {e}")
        pages.append({"n": i, "text": txt, "len": len(txt)})
        full_text_parts.append(f"<!--PAGE:{i}-->\n" + txt)
    try:
        doc.close()
    except Exception:
        pass
    return {
        "rel": rel,
        "abs": str(abs_path),
        "sha256": digest,
        "engine": "pymupdf",
        "page_count": len(pages),
        "text": "\n\n".join(full_text_parts),
        "pages": pages,
        "errors": errors,
    }


def render_pages_joined(pages, start: int = 1, end: int = None) -> str:
    if end is None:
        end = len(pages)
    out = []
    for p in pages:
        n = p["n"]
        if n < start or n > end:
            continue
        out.append(f"<!--PAGE:{n}-->\n{p['text']}")
    return "\n\n".join(out)
