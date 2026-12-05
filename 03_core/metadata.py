"""
metadata.py - 文档 metadata 生成
- 仅基于文件名/标题的本地推断，不联网
- 解析：标准编号、年份、标题；按前缀归一化到 domain

支持的常见形态：
  'GB 50010-2010 混凝土结构设计规范'
  'GB_T 15314-2024 工程测量规范'         （下划线）
  'JTG T 3332-2026 公路土工合成...'
  'JTGT 3832—2018公路工程预算定额（上）'
  'JGJ 79-2012 建筑地基处理技术规范'
  'JTG5120-2021 公路桥涵养护规范'         （prefix 与 num 无空格）
  'JTG 3370.1-2018 公路隧道...'
  'JTGT3821-2018公路工程估算指标'         （prefix 与 num 无分隔）
  '《城镇化地区公路工程技术标准》（JTG 2112—2021）'
"""
from __future__ import annotations
import re
from typing import Dict, Any, Optional, Tuple


# 已知前缀；按长度倒序匹配
# 家族库 + 可选 T 后缀。支持 JTG/JTG-T/JTG_T/JTGT/JTG-T/JTG/T/GB/GB-T/GB/T/DZ/DZ-T/DZ/T
_FAMILIES = ("GB", "JTG", "JGJ", "JTJ", "JT", "DZ", "SL", "CJJ", "JB", "CH", "CECS")
_FAMILY_RE = re.compile(
    r"^(?P<family>" + "|".join(_FAMILIES) + r")"
    r"(?P<slash>[ _\-/]?T)?",
    re.IGNORECASE,
)


def parse_standard_name(filename: str) -> Dict[str, Optional[str]]:
    base = filename.replace(".pdf", "").replace(".md", "").strip()

    # 形态 A: 《书名号》（（编号））
    m = re.match(r"^《(?P<title>[^》]+)》[（(]\s*(?P<code_inside>[^）)]+?)\s*[)）]\s*$", base)
    if m:
        code, year = _split_code_year(m.group("code_inside").strip())
        return {"code": code or "(unknown)", "year": year, "title": m.group("title").strip()}

    # 通用：先识别家族（family 可选 T），然后 num + 年份 + 标题
    fm = _FAMILY_RE.match(base)
    if fm:
        family = fm.group("family").upper()
        slash = fm.group("slash")  # None / ' T' / '-T' / '_T' / '/T'
        # 把 slash 归一为 "/T"
        if slash:
            slash_kind = "/T"
        else:
            slash_kind = ""
        tail = base[fm.end():]

        # 归一化剩余
        norm = re.sub(r"[_\-]", " ", tail)
        norm = re.sub(r"\s+", " ", norm).strip()

        # num 允许:
        #   - 纯数字，可含 .数字段，可连后续 -数字 / /数字 段（如 2231-01）
        #   - 字母开头的形式：? 这种如 D70、H21
        # 关键改进：捕获 num 时排除“年份 4 位”段；并允许 `-NN` 多个分册后缀
        NUM_RE = (
            r"(?:"
            r"[A-Z]?\d+(?:\.\d+)?(?:[\-_/\-]\d+(?:\.\d+)?)*"
            r")"
        )

        # 形态: NUM [ \-—_/]? YEAR [TITLE]
        # 取最后一个 4 位作为年份，避免编号中的 4 位（如 2231、3365）误当年份
        yr_matches = list(re.finditer(r"(\d{4})", tail))
        last_yr = yr_matches[-1] if yr_matches else None
        if last_yr:
            head_end = last_yr.start(1)
            head_segment = tail[:head_end]
            after_yr = tail[last_yr.end(1):]
            # head_segment 中是否含 NUM（按 NUM_RE）
            mm_num = re.match(r"^\s*(?P<num>" + NUM_RE + r")\s*[\-—/]?\s*$", head_segment, re.IGNORECASE)
            if mm_num:
                num = mm_num.group("num")
                year = last_yr.group(1)
                title = _strip_parens(after_yr.strip())
                code = _build_code(family, slash_kind, num)
                return {"code": code, "year": year, "title": title}

        # 形态: 没有匹配的 NUM-YEAR 形式 → 仅 num + title
        mm2 = re.match(
            r"^\s*(?P<num>" + NUM_RE + r")\s*[\-—/]?\s*(?P<title>.*)$",
            norm,
            re.IGNORECASE,
        )
        if mm2:
            num = mm2.group("num")
            title = _strip_parens(mm2.group("title").strip())
            # 取 tail 中最后一个 4 位作为年份（如果有）
            yr2 = list(re.finditer(r"(\d{4})", tail))
            year = yr2[-1].group(1) if yr2 else ""
            code = _build_code(family, slash_kind, num)
            return {"code": code, "year": year, "title": title}

        # 形态: 仅 4 位年份（含尾部）
        yr3 = list(re.finditer(r"(\d{4})", tail))
        if yr3:
            last = yr3[-1]
            year = last.group(1)
            after = tail[last.end(1):].strip(" -—_　\t")
            title = _strip_parens(after)
            code = _build_code(family, slash_kind, "")
            return {"code": code, "year": year, "title": title}

        # 兜底：整段当 title
        code = _build_code(family, slash_kind, "")
        return {"code": code, "year": "", "title": _strip_parens(tail)}

    # 形态 D: 《书名号》不带括号
    m3 = re.match(r"^《(?P<title>[^》]+)》\s*$", base)
    if m3:
        return {"code": "(unknown)", "year": "", "title": m3.group("title").strip()}

    return {"code": "(unknown)", "year": "", "title": base}


def _build_code(family: str, slash_kind: str, num: str) -> str:
    """组合成规范 code：家族 + '/'T（可选） + ' ' + num。"""
    fam = (family or "").upper().strip()
    if not fam:
        return ""
    num = (num or "").strip()
    base = f"{fam}{slash_kind}".strip()
    if num:
        return f"{base} {num}".strip()
    return base


def _split_code_year(raw: str) -> Tuple[str, str]:
    """解析形态 A 末尾括号中的标准代码。
    例如 'JTG 2112—2021' / 'JTG D80-2006'。"""
    raw = raw.strip()
    # 年份取最后一个 4 位数字（避免编号中也含 4 位的情况）
    yr_matches = list(re.finditer(r"(\d{4})", raw))
    if not yr_matches:
        return (_normalize_code_simple(raw), "")
    ym = yr_matches[-1]
    year = ym.group(1)
    head = (raw[: ym.start(1)] + " " + raw[ym.end(1):]).strip(" -—_　")
    fm = _FAMILY_RE.match(head)
    if fm:
        family = fm.group("family").upper()
        slash = fm.group("slash")
        slash_kind = "/T" if slash else ""
        tail = head[fm.end():]
        tail = re.sub(r"[_\-]", " ", tail).strip()
        NUM_RE = r"([A-Z]?\d+(?:\.\d+)?(?:[\-_/\-]\d+(?:\.\d+)?)*)"
        mnum = re.match(r"^" + NUM_RE + r"\s*$", tail, re.IGNORECASE)
        if mnum:
            return (_build_code(family, slash_kind, mnum.group(1)), year)
    return (_normalize_code_simple(head), year)


def _normalize_code_simple(prefix_raw: str) -> str:
    if not prefix_raw:
        return ""
    s = re.sub(r"[_\-]+", " ", prefix_raw)
    s = re.sub(r"\s+", " ", s).strip().upper()
    s = re.sub(r"^(JTG) T$", r"\1/T", s)
    s = re.sub(r"^(GB) T$", r"\1/T", s)
    s = re.sub(r"^(DZ) T$", r"\1/T", s)
    s = re.sub(r"^(JTGT)$", r"JTG/T", s)
    return s


def _normalize_code(prefix: str, num: str) -> str:
    pfx = (prefix or "").strip().upper()
    n = (num or "").strip()
    if not pfx:
        return ""
    pfx = re.sub(r"[_\-]+", " ", pfx)
    pfx = re.sub(r"\s+", " ", pfx).strip()
    pfx = re.sub(r"^(JTG) T$", r"\1/T", pfx)
    pfx = re.sub(r"^(GB) T$", r"\1/T", pfx)
    pfx = re.sub(r"^(DZ) T$", r"\1/T", pfx)
    if n:
        return f"{pfx} {n}".strip()
    return pfx


def _strip_parens(s: str) -> str:
    s = s.strip()
    return re.sub(r"^[（(]([^）)]+)[）)]\s*$", r"\1", s).strip()


# ---------------- 域分类 ----------------
DOMAIN_RULES = (
    ("JTG/T", "highway"),
    ("JTG", "highway"),
    ("JTJ", "highway"),
    ("JT", "transport"),
    ("CJJ", "municipal"),
    ("JGJ", "construction"),
    ("GB/T", "national"),
    ("GB", "national"),
    ("GBJ", "national"),
    ("DZ/T", "geology"),
    ("DZ", "geology"),
    ("SL", "water"),
)


def classify_domain(code: str) -> str:
    if not code or code == "(unknown)":
        return "other"
    c = code.upper()
    for prefix, dom in sorted(DOMAIN_RULES, key=lambda x: -len(x[0])):
        if c.startswith(prefix.upper()):
            return dom
    return "other"


def doc_kind(rel: str) -> str:
    n = rel.lower()
    if n.endswith(".pdf"):
        return "pdf"
    if n.endswith(".md"):
        return "markdown"
    if n.endswith(".txt"):
        return "text"
    if n.endswith(".docx"):
        return "docx"
    if n.endswith((".png", ".jpg", ".jpeg", ".gif")):
        return "image"
    return "unknown"


def build_metadata(
    rel: str,
    sha256: str,
    page_count: int = 0,
    source_dir: str = "05_standards",
) -> Dict[str, Any]:
    filename = rel.split("/")[-1]
    parsed = parse_standard_name(filename)
    return {
        "rel": rel,
        "filename": filename,
        "sha256": sha256,
        "page_count": page_count,
        "kind": doc_kind(rel),
        "source_dir": source_dir,
        "code": parsed["code"],
        "year": parsed["year"],
        "title": parsed["title"],
        "domain": classify_domain(parsed["code"]),
        "status": "unknown",  # 规范状态留待人工核验
    }
