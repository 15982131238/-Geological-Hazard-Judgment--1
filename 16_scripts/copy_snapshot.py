#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
copy_snapshot.py - 跨平台（Windows/Linux/macOS）复制源资料到项目内
- 严格按 .project-root 范围；目标路径相对
- 显式排除 .env / __pycache__ / *.pyc / 危险项目专用目录
- 落 source_imports.json + copy_log.json
"""
import os
import sys
import json
import shutil
import hashlib
import argparse
from pathlib import Path
from datetime import datetime, timezone

CHUNK = 1024 * 1024

EXCLUDE_FILE_PATTERNS = {
    ".env", ".env.example", "*.pyc", "*.pyo",
    "thumbs.db", ".ds_store",
}
EXCLUDE_DIR_NAMES = {
    "__pycache__", ".git", ".venv", "venv", "env",
    "node_modules", "dist", "build", "_rebuild_tools",
    "公司管理文件", "法律", "索引资料_kb",
    # 危险项目专用
    "公司管理文件", "法律",
}
EXCLUDE_DIR_SUFFIXES = ("_kb",)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            d = f.read(CHUNK)
            if not d:
                break
            h.update(d)
    return h.hexdigest()


def should_skip(rel: Path) -> bool:
    name = rel.name
    if name in EXCLUDE_FILE_PATTERNS:
        return True
    for pat in EXCLUDE_FILE_PATTERNS:
        if pat.startswith("*") and name.endswith(pat[1:]):
            return True
    for part in rel.parts:
        if part in EXCLUDE_DIR_NAMES:
            return True
        for suf in EXCLUDE_DIR_SUFFIXES:
            if part.endswith(suf):
                return True
    return False


def copy_one(src: Path, dst: Path, ledger: list, stats: dict):
    rel = src
    try:
        digest = sha256_file(src)
    except OSError as e:
        stats["errors"] += 1
        ledger.append({"src": str(src), "dst": str(dst), "error": str(e)})
        return False
    if dst.exists():
        try:
            cur = sha256_file(dst)
            if cur == digest:
                stats["skipped"] += 1
                ledger.append({"src": str(src), "dst": str(dst), "sha256": digest, "status": "skipped"})
                return True
        except OSError:
            pass
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    try:
        verify = sha256_file(dst)
        if verify != digest:
            stats["errors"] += 1
            ledger.append({"src": str(src), "dst": str(dst), "sha256": digest, "status": "verify_failed"})
            return False
    except OSError as e:
        stats["errors"] += 1
        ledger.append({"src": str(src), "dst": str(dst), "sha256": digest, "status": "verify_error", "error": str(e)})
        return False
    stats["copied"] += 1
    ledger.append({
        "src": str(src), "dst": str(dst),
        "sha256": digest,
        "size": src.stat().st_size,
        "status": "copied",
    })
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="源目录绝对路径（仅首次导入使用）")
    ap.add_argument("--dst", required=True, help="目标目录绝对路径（项目内）")
    ap.add_argument("--ledger", required=True, help="source_imports.json 输出路径")
    ap.add_argument("--log", required=True, help="复制日志输出路径")
    args = ap.parse_args()

    src_root = Path(args.src).resolve()
    dst_root = Path(args.dst).resolve()
    if not src_root.exists():
        print(f"ERR: src not found: {src_root}", file=sys.stderr)
        sys.exit(2)

    dst_root.mkdir(parents=True, exist_ok=True)
    ledger = []
    stats = {"copied": 0, "skipped": 0, "errors": 0, "excluded": 0, "total_files_seen": 0}

    for p in src_root.rglob("*"):
        if not p.is_file():
            continue
        stats["total_files_seen"] += 1
        rel = p.relative_to(src_root)
        if should_skip(rel):
            stats["excluded"] += 1
            ledger.append({
                "src": str(p),
                "dst": "(excluded)",
                "rel": rel.as_posix(),
                "status": "excluded",
                "reason": "match_exclude_rule",
            })
            continue
        dst = dst_root / rel
        copy_one(p, dst, ledger, stats)

    manifest = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "src_root": str(src_root),
        "dst_root": str(dst_root),
        "stats": stats,
        "rules": {
            "exclude_file_patterns": sorted(EXCLUDE_FILE_PATTERNS),
            "exclude_dir_names": sorted(EXCLUDE_DIR_NAMES),
            "exclude_dir_suffixes": list(EXCLUDE_DIR_SUFFIXES),
        },
        "records": ledger,
    }
    Path(args.ledger).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log_lines = [
        f"# copy_snapshot log {manifest['generated_at']}",
        f"src: {src_root}",
        f"dst: {dst_root}",
        f"total_seen: {stats['total_files_seen']}",
        f"copied: {stats['copied']}",
        f"skipped: {stats['skipped']}",
        f"excluded: {stats['excluded']}",
        f"errors: {stats['errors']}",
    ]
    Path(args.log).write_text("\n".join(log_lines), encoding="utf-8")
    print(f"Copied: {stats['copied']}  Skipped: {stats['skipped']}  Excluded: {stats['excluded']}  Errors: {stats['errors']}")
    if stats["errors"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
