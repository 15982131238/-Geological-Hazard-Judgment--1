#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
16_scripts/build_update_zip.py - 构建云端 update-only 部署包 dist/ghz_upd.zip

部署面与 deploy_update_101.sh 四目标一致：13_backend/、03_core/、
14_miniapp/static/、requirements.txt。
排除：__pycache__/.pytest_cache/*.pyc/.pyo/一切 .env（安全预检硬断言：
包内不得出现 users.db/.env/11_runtime/17_运行数据/token_secret）。
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZIP = ROOT / "dist" / "ghz_upd.zip"
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
TARGETS = ["13_backend", "03_core", "14_miniapp/static"]


def add_tree(zf: zipfile.ZipFile, base: Path) -> int:
    n = 0
    for p in sorted(base.rglob("*")):
        if p.is_dir():
            continue
        if any(d in p.parts for d in SKIP_DIRS):
            continue
        if p.suffix in (".pyc", ".pyo"):
            continue
        if p.name == ".env" or p.name.endswith(".env"):
            continue
        zf.write(p, p.relative_to(ROOT).as_posix())
        n += 1
    return n


def main() -> int:
    ZIP.parent.mkdir(exist_ok=True)
    if ZIP.exists():
        ZIP.unlink()
    count = 0
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for t in TARGETS:
            base = ROOT / t
            if not base.is_dir():
                print(f"缺少部署目标目录：{t}", file=sys.stderr)
                return 1
            count += add_tree(zf, base)
        req = ROOT / "requirements.txt"
        if not req.is_file():
            print("缺少 requirements.txt", file=sys.stderr)
            return 1
        zf.write(req, "requirements.txt")
        count += 1

    # 安全预检（硬断言，失败即退出 1——不得把敏感文件送上线）
    with zipfile.ZipFile(ZIP) as zf:
        names = zf.namelist()
        bad = [n for n in names
               if "users.db" in n or n.endswith(".env") or "11_runtime" in n
               or "17_运行数据" in n or "token_secret" in n]
        must = ["13_backend/run_server.py", "03_core/cost_engine.py",
                "14_miniapp/static/index.html", "requirements.txt"]
        missing = [m for m in must if m not in names]
    if bad:
        print(f"安全预检失败，包内含敏感文件：{bad[:5]}", file=sys.stderr)
        return 1
    if missing:
        print(f"完整性预检失败，缺必需文件：{missing}", file=sys.stderr)
        return 1

    print(f"zip built: {ZIP} files={count} size={ZIP.stat().st_size / 1024:.0f}KB "
          f"安全预检=PASS 完整性=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
