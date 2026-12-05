"""
slice_struct.py - 章节结构切片
- 不依赖联网包
- 基于行内"标题模式"识别（中文/章节编号/全大写英文简称）
- 输出树形结构（id, structure, title, level, summary, page_start, page_end, children）
"""
from __future__ import annotations
import re
from typing import Dict, Any, List, Optional, Tuple

# 中文序数（仅截取 1-99）
CN_NUM = "一二三四五六七八九十"
# 章节编号：1 / 1.1 / 1.1.1 / 一 / （一）
RE_H1 = re.compile(r"^\s*第?([0-9]{1,2})\s*[\.、]?\s*[\u4e00-\u9fa5A-Z0-9].*$")
RE_H2 = re.compile(r"^\s*([0-9]{1,2})\s*[\.、]\s*([0-9]{1,2})\s+.*$")
RE_H3 = re.compile(r"^\s*([0-9]{1,2})\s*[\.、]\s*([0-9]{1,2})\s*[\.、]\s*([0-9]{1,2})\s+.*$")
RE_CN = re.compile(r"^\s*第?([一二三四五六七八九十]+)\s*[、章部分]?\s+.*$")
RE_PAGE = re.compile(r"<!--PAGE:(\d+)-->")


def _detect_level(line: str) -> Optional[Tuple[int, str, str]]:
    if RE_H3.match(line):
        m = RE_H3.match(line)
        return 3, f"{m.group(1)}.{m.group(2)}.{m.group(3)}", line.strip()
    if RE_H2.match(line):
        m = RE_H2.match(line)
        return 2, f"{m.group(1)}.{m.group(2)}", line.strip()
    if RE_H1.match(line):
        m = RE_H1.match(line)
        return 1, m.group(1), line.strip()
    if RE_CN.match(line):
        m = RE_CN.match(line)
        return 1, m.group(1), line.strip()
    return None


def _truncate_summary(text: str, max_len: int = 60) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_len:
        return text
    return text[:max_len - 1] + "…"


def slice_text(rel: str, text: str, max_summary_len: int = 60) -> Dict[str, Any]:
    """切分文本为章节结构。
    返回 {rel, sections: [nodes], stats: {...}}
    """
    if not text:
        return {
            "rel": rel,
            "sections": [],
            "stats": {"page_count": 0, "node_count": 0, "depth": 0},
        }
    lines = text.splitlines()
    nodes: List[Dict[str, Any]] = []
    current_page = 1
    page_count = 0
    for line in lines:
        m_page = RE_PAGE.match(line)
        if m_page:
            current_page = int(m_page.group(1))
            page_count = max(page_count, current_page)
            continue
        det = _detect_level(line)
        if det is None:
            continue
        level, structure, title = det
        nodes.append({
            "id": structure,
            "structure": structure,
            "title": title,
            "level": level,
            "summary": _truncate_summary(title, max_summary_len),
            "page_start": current_page,
            "page_end": current_page,
            "children": [],
        })
    # 合并嵌套
    by_level: Dict[int, List[Dict[str, Any]]] = {}
    for n in nodes:
        by_level.setdefault(n["level"], []).append(n)
    if not nodes:
        depth = 0
    else:
        depth = max(n["level"] for n in nodes)
    # 简化：只填当前级 children 引用
    parent_idx = {0: None}
    for lv in range(1, depth + 1):
        children = by_level.get(lv, [])
        parents = by_level.get(lv - 1, [])
        for child in children:
            # 找最近的父
            for parent in reversed(parents):
                if parent["page_start"] <= child["page_start"]:
                    parent["children"].append(child["id"])
                    break
    # 统计页码
    for i, n in enumerate(nodes):
        # 下一个同级节点之前都是本页结束
        same_lv = [x for x in nodes if x["level"] == n["level"] and x["page_start"] >= n["page_start"]]
        idx_in = same_lv.index(n)
        if idx_in + 1 < len(same_lv):
            n["page_end"] = same_lv[idx_in + 1]["page_start"] - 1
        else:
            n["page_end"] = page_count or n["page_start"]
    return {
        "rel": rel,
        "sections": nodes,
        "stats": {
            "page_count": page_count,
            "node_count": len(nodes),
            "depth": depth,
        },
    }
