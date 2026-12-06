#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_release.py - 生成 release manifest + checksums
- 包含 阶段报告 + 全部正式文件 SHA256
- 排除 .env / .pyc / __pycache__ / 04_kbindexpro_04_kbindexpro_upstream 归档（量大且非运行依赖）
- 不复制 secret
"""
from __future__ import annotations
import json
import hashlib
import os
import sys
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent
VERSION = "1.0.0"
RELEASE_DIR = ROOT / "21_versions" / f"v{VERSION}"

CHUNK = 1024 * 1024

EXCLUDE_PATH_PATTERNS = (
    ".env",
    "__pycache__",
    ".pyc",
    ".pyo",
    ".git",
    "node_modules",
    "_rebuild_tools",
    # 04_kbindexpro_upstream 上游归档（量大，非运行依赖）
    "04_kbindexpro/04_kbindexpro_upstream",
    # 阶段扫描原始输出（信息密度低）
    "_stage0",
    # 临时扫描报告
    "11_runtime/cache",
    "11_runtime/logs",
    "10_audit/audit.sqlite",
    "10_audit/traces",
)


def is_included(rel: str) -> bool:
    for pat in EXCLUDE_PATH_PATTERNS:
        if pat in rel:
            return False
    return True


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                d = f.read(CHUNK)
                if not d:
                    break
                h.update(d)
    except OSError:
        return ""
    return h.hexdigest()


def main():
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    release_root = RELEASE_DIR / "release"
    if release_root.exists():
        # 清空旧 release
        import shutil
        shutil.rmtree(release_root)
    release_root.mkdir(parents=True, exist_ok=True)

    files = []
    total_size = 0
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT).as_posix()
        if not is_included(rel):
            continue
        sha = sha256_file(p)
        size = p.stat().st_size
        files.append({"rel": rel, "sha256": sha, "size": size})
        total_size += size

    # 写 manifest
    manifest = {
        "version": VERSION,
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "project": "geohazard_image_investigator",
        "total_files": len(files),
        "total_size_bytes": total_size,
        "exclude_patterns": list(EXCLUDE_PATH_PATTERNS),
        "files": files,
    }
    (RELEASE_DIR / "release_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 写 checksums
    lines = [f"{f['sha256']}  {f['rel']}" for f in files]
    (RELEASE_DIR / "checksums.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 复制 release_root 镜像（精简版）
    import shutil
    for f in files:
        src = ROOT / f["rel"]
        dst = release_root / f["rel"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    print(f"Release built: {len(files)} files, {total_size} bytes")
    print(f"Release dir: {RELEASE_DIR}")
    print(f"Manifest: {RELEASE_DIR / 'release_manifest.json'}")
    print(f"Checksums: {RELEASE_DIR / 'checksums.txt'}")


if __name__ == "__main__":
    main()
