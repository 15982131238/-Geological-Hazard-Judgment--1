#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scan_source.py - 项目内的通用扫描器（无外部依赖）
默认扫描 05_standards/ + 06_kb_docs/
"""
import os
import sys
import json
import hashlib
import argparse
from pathlib import Path
from datetime import datetime, timezone

CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            d = f.read(CHUNK)
            if not d:
                break
            h.update(d)
    return h.hexdigest()


def scan(root: Path) -> dict:
    files = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        rel = p.relative_to(root).as_posix()
        files.append({"rel": rel, "size": st.st_size, "mtime": st.st_mtime})
    total = len(files)
    size_total = sum(f["size"] for f in files)
    return {
        "root": str(root),
        "file_count": total,
        "size_total": size_total,
        "files": files,
    }


def hash_pass(root: Path, out_path: Path):
    records = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        try:
            digest = sha256_file(p)
        except OSError as e:
            digest = f"ERROR:{e}"
        records.append({"rel": rel, "sha256": digest, "size": p.stat().st_size if p.exists() else 0})
    out_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return records


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--hash", action="store_true")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    if not root.exists():
        print(f"ERR: {root} not found", file=sys.stderr)
        sys.exit(2)
    if args.hash:
        records = hash_pass(root, Path(args.out))
        print(f"Hashed {len(records)} files -> {args.out}")
    else:
        info = scan(root)
        Path(args.out).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Scanned {info['file_count']} files (@{root}) -> {args.out}")


if __name__ == "__main__":
    main()
