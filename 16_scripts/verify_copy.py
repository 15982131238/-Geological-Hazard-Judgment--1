#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_copy.py - 校验复制结果
读取 source_imports.json，逐文件重算目标 SHA256，比对源 SHA256
"""
import json
import hashlib
import argparse
import sys
from pathlib import Path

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    manifest = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
    records = manifest.get("records", [])
    mismatches = []
    missing = []
    excluded = 0
    copied = 0
    skipped = 0
    errors = 0
    for r in records:
        status = r.get("status")
        if status == "excluded":
            excluded += 1
            continue
        dst = r.get("dst")
        src_sha = r.get("sha256")
        if not dst or dst == "(excluded)":
            continue
        if not Path(dst).exists():
            missing.append({"src": r.get("src"), "dst": dst, "src_sha": src_sha})
            errors += 1
            continue
        try:
            cur = sha256_file(Path(dst))
        except OSError as e:
            errors += 1
            mismatches.append({"src": r.get("src"), "dst": dst, "error": str(e)})
            continue
        if status == "copied":
            copied += 1
        elif status == "skipped":
            skipped += 1
        if cur != src_sha:
            errors += 1
            mismatches.append({"src": r.get("src"), "dst": dst, "src_sha": src_sha, "dst_sha": cur})
    out = {
        "copied": copied,
        "skipped": skipped,
        "excluded": excluded,
        "errors": errors,
        "missing": missing,
        "mismatches": mismatches,
        "verdict": "PASS" if errors == 0 else "FAIL",
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Copied={copied}  Skipped={skipped}  Excluded={excluded}  Errors={errors}  Verdict={out['verdict']}")
    if out["verdict"] != "PASS":
        sys.exit(1)


if __name__ == "__main__":
    main()
