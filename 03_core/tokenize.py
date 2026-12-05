"""
tokenize.py - 中英混合分词（无外部依赖）
- 英文：按 \w+ 切，最小 2 字符
- 中文：单字符 + 2-gram 复合
- 数字：单独保留
"""
from __future__ import annotations
import re
from typing import List


EN_RE = re.compile(r"[A-Za-z]+(?:[-_/][A-Za-z0-9]+)*")
NUM_RE = re.compile(r"\d+")
CJK_RE = re.compile(r"[\u4e00-\u9fa5]")


def tokenize(text: str) -> List[str]:
    if not text:
        return []
    text = text.lower()
    out: List[str] = []
    # 英文短语
    for m in EN_RE.finditer(text):
        t = m.group(0)
        if len(t) >= 2:
            out.append(t)
    # 数字
    for m in NUM_RE.finditer(text):
        out.append(m.group(0))
    # 中文单字 + 2-gram
    cjk_chars = CJK_RE.findall(text)
    for c in cjk_chars:
        out.append(c)
    for i in range(len(cjk_chars) - 1):
        out.append(cjk_chars[i] + cjk_chars[i + 1])
    return out
