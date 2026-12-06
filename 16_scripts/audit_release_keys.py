#!/usr/bin/env python3
"""扫描 release 看是否含密钥"""
import re
import pathlib
import sys

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "21_versions/v1.0.0/release")
KEY_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-]{10,}|api[_-]?key\s*[:=]\s*[\"']?[A-Za-z0-9_\-]{16,}", re.IGNORECASE)
suspicious = []
for f in ROOT.rglob("*"):
    if not f.is_file():
        continue
    if f.suffix not in (".py", ".json", ".yaml", ".yml", ".md", ".txt", ".env"):
        continue
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except Exception:
        continue
    for m in KEY_PATTERN.finditer(text):
        suspicious.append((str(f), m.group(0)[:60]))
print(f"Suspicious key patterns: {len(suspicious)}")
for s in suspicious[:20]:
    print(" ", s[0][:80], "|", s[1])
