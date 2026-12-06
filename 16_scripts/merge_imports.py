#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并各次源导入清单为 source_imports.json（含来源标记与状态）"""
import json
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(".")
out = ROOT / "00_manifests" / "source_imports.json"
files = [
    ROOT / "00_manifests" / "source_imports_kbindexpro.json",
    ROOT / "00_manifests" / "source_imports_standards.json",
    ROOT / "00_manifests" / "source_imports_v2baseline.json",
]
merged = {
    "generated_at": datetime.now(tz=timezone.utc).isoformat(),
    "note": "仅首次导入记录，不属于运行依赖",
    "imports": [],
}
for f in files:
    if not f.exists():
        continue
    m = json.loads(f.read_text(encoding="utf-8"))
    merged["imports"].append({
        "kind": f.stem.replace("source_imports_", ""),
        "src_root": m["src_root"],
        "dst_root": m["dst_root"],
        "stats": m["stats"],
        "rules": m["rules"],
        "generated_at": m["generated_at"],
    })
out.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Wrote {out}")
print(f"Total imports: {len(merged['imports'])}")
