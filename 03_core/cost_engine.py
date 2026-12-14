"""
03_core/cost_engine.py - 造价三模式 + V2 字段

V2 必须返回字段（任务书第十二节）：
- mode / can_numeric_total / currency / price_base_date / region
- quota_source / price_source / quantity_basis
- cost_items[]
- cost_summary { low_total, base_total, high_total }
- exclusions[] / key_cost_drivers[] / value_engineering[]
- accuracy_note / human_review_status / data_completeness_score
"""

from __future__ import annotations
import sys
from pathlib import Path
from importlib import util as _u
from typing import Dict, Any, List, Optional


def _load_safety():
    here = Path(__file__).parent
    spec = _u.spec_from_file_location("core_safety_inline", str(here / "safety.py"))
    m = _u.module_from_spec(spec)
    sys.modules["core_safety_inline"] = m
    spec.loader.exec_module(m)
    return m


_SAFETY = _load_safety()
COST_MODES = _SAFETY.COST_MODES


class CostEngineError(Exception):
    pass


def _check_mode(mode: str):
    if mode not in COST_MODES:
        raise CostEngineError(f"invalid mode: {mode}, must be one of {COST_MODES}")


def parametric_estimate(items: List[Dict[str, Any]]) -> Dict[str, float]:
    if not items:
        return {"low_total": 0.0, "base_total": 0.0, "high_total": 0.0}
    low = base = high = 0.0
    for it in items:
        up = it.get("unit_price") or {}
        ql = it.get("quantity_low") or 0.0
        qb = it.get("quantity_base") or 0.0
        qh = it.get("quantity_high") or 0.0
        low += ql * float(up.get("low") or 0)
        base += qb * float(up.get("base") or 0)
        high += qh * float(up.get("high") or 0)
    return {
        "low_total": round(low, 2),
        "base_total": round(base, 2),
        "high_total": round(high, 2),
    }


def compute_data_completeness_score(
    has_region: bool,
    has_price_base_date: bool,
    has_quantity_basis: bool,
    has_quota_source: bool,
    item_count: int,
) -> float:
    parts = [has_region, has_price_base_date, has_quantity_basis, has_quota_source]
    base = sum(1.0 for p in parts if p) / len(parts)
    if item_count > 0:
        base = min(1.0, base + 0.1)
    return round(base, 3)


def build_cost_estimate(
    mode: str = "no_price",
    items: Optional[List[Dict[str, Any]]] = None,
    can_numeric_total: bool = False,
    currency: Optional[str] = "CNY",
    price_base_date: Optional[str] = None,
    region: Optional[str] = None,
    quota_source: Optional[str] = None,
    price_source: Optional[str] = None,
    quantity_basis: Optional[str] = None,
    sensitive_factors: Optional[List[str]] = None,
    excluded_items: Optional[List[str]] = None,
    precision_note: Optional[str] = None,
    accuracy_note: Optional[str] = None,
    human_review_status: str = "pending",
) -> Dict[str, Any]:
    """V2: 完整字段构造。"""
    _check_mode(mode)
    items = items or []
    dcs = compute_data_completeness_score(
        has_region=bool(region),
        has_price_base_date=bool(price_base_date),
        has_quantity_basis=bool(quantity_basis),
        has_quota_source=bool(quota_source),
        item_count=len(items),
    )
    low = base = high = None
    if mode != "no_price" and can_numeric_total and items:
        totals = parametric_estimate(items)
        low, base, high = totals["low_total"], totals["base_total"], totals["high_total"]

    exclusions = list(excluded_items or [])
    if mode == "no_price":
        exclusions = exclusions + [
            "无比例尺 → 无尺寸相关工程量",
            "无项目地点 → 不引用地区单价",
            "无价格基期 → 不输出精确总价",
        ]
    if not can_numeric_total:
        exclusions = exclusions + [
            "运输距离", "雨季施工", "弃渣处置", "临时工程",
            "监测", "征地", "搬迁", "管线迁改", "环保水保",
        ]

    drivers = []
    if mode == "no_price":
        drivers = ["缺乏勘查工程量", "无价格基期", "无地点"]
    elif mode == "parametric":
        drivers = ["主体尺寸精度", "运输距离", "现场交通组织", "施工季节"]
    else:
        drivers = ["定额选用版本", "取费规则", "地区调价系数", "主材价格波动"]

    ve = []
    if mode == "no_price":
        ve = ["先补齐勘查/监测，再做估值", "根据初勘做 parametric 升级", "完善地区单价后再做 quota_based"]
    elif mode == "parametric":
        ve = ["把价格基期统一到施工年度", "对运输/雨季/弃渣单独留项"]
    else:
        ve = ["按造价敏感性表做 ±10% 检查", "复核措施费、安全文明施工费"]

    return {
        "mode": mode,
        "can_numeric_total": bool(can_numeric_total),
        "currency": currency if can_numeric_total else None,
        "price_base_date": price_base_date if can_numeric_total else None,
        "region": region,
        "quota_source": quota_source if mode == "quota_based" else None,
        "price_source": price_source,
        "quantity_basis": quantity_basis,
        "cost_items": items,
        "cost_summary": {
            "low_total": low,
            "base_total": base,
            "high_total": high,
        },
        # V1 兼容：扁平别名（仍在构造，仅用于旧测试/老调用）
        "low_total": low,
        "base_total": base,
        "high_total": high,
        "exclusions": exclusions,
        "key_cost_drivers": drivers,
        "value_engineering": ve,
        "sensitive_factors": sensitive_factors or [],
        "accuracy_note": accuracy_note or precision_note or ("图片单独输入，不出总价" if mode == "no_price" else ""),
        "human_review_status": human_review_status,
        "data_completeness_score": dcs,
    }


def force_no_price(reason: str = "图片单独输入") -> Dict[str, Any]:
    """CASE-ROCKFALL-001 / 图片无元数据 → 强制 no_price。"""
    return build_cost_estimate(
        mode="no_price",
        can_numeric_total=False,
        quantity_basis=reason,
        accuracy_note=reason,
    )


# ==================== L0 固定计算模式（确定性概念暂估引擎） ====================
# 目的：消除模型自由发挥造成的"描述与造价不匹配/前后矛盾/算术错误"。
# 固定计算规则（全链路唯一计算源）：
#   1) 几何参数唯一：坡长/坡高从地质描述中提取一次，坡面面积=坡长×坡高，贯穿全部公式；
#   2) 治理区面积=坡面面积×1/4~1/3（垮塌/变形集中段）；
#   3) 工程量=几何参数×固定系数（下/上界分别代入低/高系数）；
#   4) 单价仅取 _PRICE_LIB 区间（与 prompt_builder《公路地灾治理工程综合单价参考库》
#      同一价格体系，2023~2026 市场经验价）；
#   5) 方案造价基准=Σ(分项工程量中值×单价中值)×(1+措施费率中值7.75%)，区间=基准±30%；
#   6) 综合暂估=三方案全跨度（最低取应急A下限、最高取加强C上限，包住全部分方案区间）。
# 金额单位：万元。

import re as _re
from math import log10 as _log10, floor as _floor

_PRICE_LIB = {
    # key: (名称, 单位, 单价低, 单价高)（元）
    "clear":       ("坡面清危与外运", "m3", 110, 240),
    "clear_silt":  ("沟道清淤与外运", "m3", 60, 140),
    "net_gps2":    ("主动防护网GPS2加强型", "m2", 120, 200),
    "net_gar":     ("主动防护网GAR型（临时遮蔽）", "m2", 80, 140),
    "ditch_tmp":   ("临时截排水沟", "m", 150, 250),
    "ditch_mor":   ("截排水沟（浆砌）", "m", 350, 600),
    "ditch_con":   ("截排水沟（砼）", "m", 450, 800),
    "rock_wall":   ("拦石墙（浆砌）", "m3", 400, 700),
    "ret_wall":    ("浆砌片石挡墙", "m3", 350, 550),
    "bolt_frame":  ("浅层锚杆框架梁", "m2", 60, 120),
    "cable_frame": ("锚索框架梁（含锚索）", "m2", 100, 200),
    "pile":        ("抗滑桩", "根", 80000, 200000),
    "check_dam":   ("浆砌拦挡坝", "m3", 350, 550),
    "flume":       ("排导槽/急流槽", "m", 500, 900),
    "seal":        ("裂缝封填", "m", 40, 80),
    "mon_simple":  ("简易裂缝/雨量监测点", "点", 1000, 3000),
    "mon_gnss":    ("GNSS位移监测点", "点", 30000, 80000),
    "mon_inc":     ("深部测斜孔", "孔", 25000, 60000),
    "warn":        ("临时警示与防护设施", "处", 2000, 5000),
    "mob_a":       ("临时设施与进出场（应急）", "项", 10000, 20000),
    "mob_b":       ("临时设施与进出场（常规）", "项", 30000, 80000),
    "mob_c":       ("临时设施与进出场（加强）", "项", 50000, 120000),
}
_RATE_MID = 0.0775   # 勘查设计3.5%~6% + 雨季施工安全文明2%~4%，取中值
_BAND = 0.30         # 工程量与单价综合不确定性带宽（基准±30%）

# 一级：特异坡长关键词（模型常见"延伸长度/纵向长度"等措辞一并覆盖）
_LEN_KEYS = r"(?:坡长|坡体长|坡面长|边坡长|斜坡长|沟长|沟道长|滑体长|变形体长|延伸长度|纵向长度|轴向长度|走向长度|总体长度|全长|路线长|段长)"
# 二级兜底：泛词"长度"（易误提取"裂缝长度/单层厚度"等，须做前缀黑名单+量级过滤）
_LEN_FALLBACK_KEY = r"长度"
_LEN_PREFIX_BLACKLIST = ("裂缝", "单层", "桩长", "沟长", "缝长", "路缘", "边沟", "侧沟", " crack")
# 二级：滑坡/垮塌正文常见"纵向延伸约30~40m""崩滑体延伸约…"等措辞（一级关键词逐字
# 匹配不到时的补充）——极易撞上"裂缝纵向延伸约5~8m"，故与泛词兜底同级处理：
# 前缀黑名单 + 50~5000m 量级过滤双保险。
_LEN_KEYS2 = r"(?:纵向延伸|纵向延展|顺坡向延伸|沿坡向延伸|坡向延伸|崩滑体延伸|垮塌体延伸|滑体延伸" \
    r"|滑坡延伸|变形体延伸|坍塌体延伸|坍滑体延伸|滑移体延伸|崩塌体延伸|滑坡体长|垮塌体长|塌滑体长|影响范围长)"
_LEN2_PREFIX_BLACKLIST = ("裂缝", "拉张裂", "缝", "滑面", "错台", "凹槽", "节理", "断层", "暗穴", "探槽")
_HGT_KEYS = r"(?:坡高|高差|坡高差|相对高差|边坡高度|坡体高度|垂向高度|坡高差|高度)"
_NUM = r"(\d+(?:\.\d+)?)"


def _find_range(text: str, keys: str):
    """从文本提取"关键词+数值(区间或单值)+m/米"参数，返回 (lo, hi) 或 None。"""
    if not text:
        return None
    unit = r"\s*(?:m|米)(?![a-zA-Z0-9])"
    pats = [
        keys + r"[约为]{0,2}\s*" + _NUM + r"\s*(?:～|~|—|–|-|至)\s*" + _NUM + unit,
        keys + r"[约为]{0,2}\s*" + _NUM + unit,
    ]
    for pat in pats:
        m = _re.search(pat, text)
        if m:
            lo = float(m.group(1))
            hi = float(m.group(2)) if (m.lastindex or 0) >= 2 and m.group(2) else lo
            if lo > hi:
                lo, hi = hi, lo
            if lo > 0:
                return (lo, hi)
    return None


def _find_slope_len(text: str):
    """坡长提取：优先特异关键词；次用"纵向延伸/崩滑体延伸"等二级措辞（前缀黑名单+
    量级过滤防误取裂缝延伸）；都没有时用泛词'长度'兜底，
    兜底结果要求 50~5000m 量级且匹配位置前文不含黑名单词（防误取裂缝长度等）。"""
    unit = r"\s*(?:m|米)(?![a-zA-Z0-9])"
    r = _find_range(text, _LEN_KEYS)
    if r:
        return r
    # 二级：纵向延伸/崩滑体延伸等措辞——须带前缀黑名单与量级过滤（防"裂缝纵向延伸约5~8m"）
    for pat in (_LEN_KEYS2 + r"[约为]{0,2}\s*" + _NUM + r"\s*(?:～|~|—|–|-|至)\s*" + _NUM + unit,
                _LEN_KEYS2 + r"[约为]{0,2}\s*" + _NUM + unit):
        for m in _re.finditer(pat, text):
            before = text[max(0, m.start() - 4):m.start()]
            if any(b in before for b in _LEN2_PREFIX_BLACKLIST):
                continue
            lo = float(m.group(1))
            hi = float(m.group(2)) if (m.lastindex or 0) >= 2 and m.group(2) else lo
            if lo > hi:
                lo, hi = hi, lo
            if 30 <= lo and hi <= 5000:   # 真实坡长可短至30m级；<30m 视为裂缝/错台类细节
                return (lo, hi)
    if not text:
        return None
    unit = r"\s*(?:m|米)(?![a-zA-Z0-9])"
    for pat in (_LEN_FALLBACK_KEY + r"[约为左右左右]{0,4}\s*" + _NUM + r"\s*(?:～|~|—|–|-|至)\s*" + _NUM + unit,
                _LEN_FALLBACK_KEY + r"[约为左右]{0,4}\s*" + _NUM + unit):
        for m in _re.finditer(pat, text):
            before = text[max(0, m.start() - 4):m.start()]
            if any(b in before for b in _LEN_PREFIX_BLACKLIST):
                continue
            lo = float(m.group(1))
            hi = float(m.group(2)) if (m.lastindex or 0) >= 2 and m.group(2) else lo
            if lo > hi:
                lo, hi = hi, lo
            if 50 <= lo and hi <= 5000:  # 坡长合理量级
                return (lo, hi)
    return None


def _extract_cost_geometry(whole: Dict[str, Any]):
    """从输出各文本字段提取坡长/坡高（一次提取，参数唯一）。"""
    texts = []
    for k in ("geological_narrative", "observations_summary", "summary"):
        v = whole.get(k)
        if isinstance(v, str) and v.strip():
            texts.append(v)
    md = whole.get("metadata")
    if isinstance(md, dict):
        for k in ("description", "user_question"):
            v = md.get(k)
            if isinstance(v, str) and v.strip():
                texts.append(v)
    for it in whole.get("geological_conditions") or []:
        if isinstance(it, dict):
            for k in ("observation", "interpretation"):
                v = it.get(k)
                if isinstance(v, str) and v.strip():
                    texts.append(v)
    L = H = None
    for t in texts:
        if L is None:
            L = _find_slope_len(t)
        if H is None:
            H = _find_range(t, _HGT_KEYS)
        if L and H:
            break
    if not (L and H):
        return None
    S = (L[0] * H[0], L[1] * H[1])
    if S[1] < S[0] or S[0] < 30 or S[1] > 2_000_000:
        return None
    return {"L": L, "H": H, "S": S}


def _hazard_kind(whole: Dict[str, Any]) -> str:
    ht = whole.get("hazard_type")
    pri = ""
    if isinstance(ht, dict):
        pri = str(ht.get("primary") or "").strip()
    # 主灾种优先：primary 明确时以它为准，不受备选/摘要中其他灾种字样干扰
    if any(k in pri for k in ("泥石流", "水石流", "泥流")):
        return "debris"
    if "滑坡" in pri or "滑移" in pri or "不稳定斜坡" in pri:
        return "landslide"
    if any(k in pri for k in ("崩塌", "危岩", "落石", "垮塌")):
        return "collapse"
    # primary 缺失/无法判断时，回退全文推断（原文逻辑）
    blob = []
    if isinstance(ht, dict):
        alts = ht.get("alternatives")
        if isinstance(alts, list):
            blob.extend(str(a) for a in alts)
    if isinstance(whole.get("summary"), str):
        blob.append(whole["summary"])
    s = " ".join(blob)
    if any(k in s for k in ("泥石流", "水石流", "泥流")):
        return "debris"
    if any(k in s for k in ("滑坡", "滑移", "不稳定斜坡")) and not any(
            k in s for k in ("崩塌", "危岩", "落石", "垮塌")):
        return "landslide"
    return "collapse"


def _round_sig(v: float, sig: int = 3) -> float:
    if v is None or v == 0:
        return 0.0
    d = -int(_floor(_log10(abs(v)))) + (sig - 1)
    return float(round(v, d))


def _fmt_qty(lo: float, hi: float) -> str:
    lo, hi = _round_sig(min(lo, hi)), _round_sig(max(lo, hi))
    def _s(v: float) -> str:
        return str(int(v)) if float(v).is_integer() else ("%g" % v)
    return _s(lo) if lo == hi else (_s(lo) + "~" + _s(hi))


def _fmt_wan(v: float) -> str:
    if v >= 10:
        return str(int(round(v)))
    return ("%.1f" % v).rstrip("0").rstrip(".")


def _mk_item(key: str, qty_lo: float, qty_hi: float, coef: str = "", label: str = "") -> Dict[str, Any]:
    name, unit, p_lo, p_hi = _PRICE_LIB[key]
    return {"key": key, "label": label or name, "unit": unit,
            "qty": (float(qty_lo), float(qty_hi)),
            "price": (float(p_lo), float(p_hi)), "coef": coef}


def _clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, v))


def _mon_items(level: str, s_mid: float):
    """监测分项随规模自适应（小型坡以简易监测为主，避免小坡配大监测）。"""
    if level == "A":
        return [_mk_item("mon_simple", 2, 4)]
    items = []
    if s_mid < 1000:
        if level == "B":
            return [_mk_item("mon_simple", 4, 6)]
        return [_mk_item("mon_gnss", 2, 2),
                _mk_item("mon_simple", 6, 10)]
    if level == "B":
        items.append(_mk_item("mon_gnss", 2, 3) if s_mid < 2000
                     else _mk_item("mon_gnss", 3, 4))
        if s_mid >= 1500:
            items.append(_mk_item("mon_inc", 1, 2))
        items.append(_mk_item("mon_simple", 4, 6))
    else:
        items.append(_mk_item("mon_gnss", 3, 5) if s_mid < 2000
                     else _mk_item("mon_gnss", 4, 6))
        if s_mid < 1500:
            items.append(_mk_item("mon_inc", 1, 1))
        else:
            items.append(_mk_item("mon_inc", 2, 3))
        items.append(_mk_item("mon_simple", 6, 10))
    return items


def _pile_counts(L) -> tuple:
    n_lo = _clamp(int(round(L[0] * 0.25 / 6)), 3, 25)
    n_hi = _clamp(int(round(L[1] * 0.33 / 5)), n_lo, 25)
    return n_lo, n_hi


def _build_items(kind: str, L, S_t, s_mid: float):
    """按灾种返回 {A/B/C: [分项]}（工程量=几何参数×固定系数）。"""
    def rq(c_lo, c_hi, base=S_t):
        return (base[0] * c_lo, base[1] * c_hi)

    def rl(c_lo, c_hi):
        return (L[0] * c_lo, L[1] * c_hi)

    opts = {"A": [], "B": [], "C": []}
    if kind == "debris":
        opts["A"] = [
            _mk_item("clear_silt", rl(0.3, 0.5)[0] * 2, rl(0.3, 0.5)[1] * 4,
                     "沿沟清淤段长≈坡长×0.3~0.5、平均断面2~4m2"),
            _mk_item("ditch_tmp", *rl(0.2, 0.4), "坡长×0.2~0.4"),
            _mk_item("mon_simple", 2, 4),
            _mk_item("warn", 1, 2),
            _mk_item("mob_a", 1, 1),
        ]
        opts["B"] = [
            _mk_item("check_dam", 120, 560, "拦挡坝1~2座、单坝坝体约120~280m3"),
            _mk_item("flume", *rl(0.4, 0.6), "坡长×0.4~0.6"),
            _mk_item("mon_gnss", 2, 3),
            _mk_item("mon_simple", 2, 4),
            _mk_item("mob_b", 1, 1),
        ]
        opts["C"] = [
            _mk_item("check_dam", 240, 1120, "拦挡坝2~4座、单坝坝体约120~280m3"),
            _mk_item("flume", *rl(0.6, 0.8), "坡长×0.6~0.8"),
            _mk_item("ret_wall", rl(0.1, 0.2)[0] * 3, rl(0.1, 0.2)[1] * 5,
                     "停淤场围挡长度≈坡长×0.1~0.2、断面3~5m3/m"),
            _mk_item("mon_gnss", 3, 5),
            _mk_item("mon_inc", 1, 2),
            _mk_item("mon_simple", 6, 10),
            _mk_item("mob_c", 1, 1),
        ]
        return opts
    if kind == "landslide":
        opts["A"] = [
            _mk_item("seal", *rl(0.2, 0.4), "坡长×0.2~0.4（裂缝封填段长）"),
            _mk_item("ditch_tmp", *rl(0.4, 0.6), "坡长×0.4~0.6"),
            _mk_item("mon_simple", 2, 4),
            _mk_item("warn", 1, 2),
            _mk_item("mob_a", 1, 1),
        ]
        opts["B"] = [
            _mk_item("clear", *rq(0.2, 0.4), "治理区面积×清基厚度0.2~0.4m"),
            _mk_item("ditch_mor", *rl(0.8, 1.2), "坡长×0.8~1.2"),
            _mk_item("ret_wall", rl(0.3, 0.5)[0] * 3, rl(0.3, 0.5)[1] * 5,
                     "坡脚支挡长度≈坡长×0.3~0.5、断面3~5m3/m"),
            _mk_item("bolt_frame", *rq(0.15, 0.25), "治理区面积×0.15~0.25"),
        ] + _mon_items("B", s_mid) + [_mk_item("mob_b", 1, 1)]
        opts["C"] = [
            _mk_item("clear", *rq(0.2, 0.4), "治理区面积×清基厚度0.2~0.4m"),
            _mk_item("pile", *_pile_counts(L), "沿治理段布桩、桩距按5~6m计"),
            _mk_item("cable_frame", *rq(0.30, 0.50), "治理区面积×0.30~0.50"),
            _mk_item("ditch_con", *rl(1.0, 1.2), "坡长×1.0~1.2"),
        ] + _mon_items("C", s_mid) + [_mk_item("mob_c", 1, 1)]
        return opts
    # collapse / 通用斜坡
    opts["A"] = [
        _mk_item("net_gar", *rq(0.10, 0.15), "治理区面积×0.10~0.15（局部遮蔽覆盖）"),
        _mk_item("ditch_tmp", *rl(0.4, 0.6), "坡长×0.4~0.6"),
        _mk_item("seal", *rl(0.1, 0.2), "坡长×0.1~0.2（裂缝封填段长）"),
        _mk_item("mon_simple", 2, 4),
        _mk_item("warn", 1, 2),
        _mk_item("mob_a", 1, 1),
    ]
    opts["B"] = [
        _mk_item("clear", *rq(0.3, 0.7), "治理区面积×平均清危厚度0.3~0.7m"),
        _mk_item("net_gps2", *rq(0.6, 0.8), "治理区面积×0.6~0.8（扣除锚固框架区）"),
        _mk_item("bolt_frame", *rq(0.30, 0.45), "治理区面积×0.30~0.45"),
        _mk_item("ditch_mor", *rl(0.8, 1.0), "坡长×0.8~1.0"),
        _mk_item("rock_wall", rl(0.3, 0.5)[0] * 1.5, rl(0.3, 0.5)[1] * 2.5,
                 "坡脚拦挡长度≈坡长×0.3~0.5、断面1.5~2.5m3/m"),
    ] + _mon_items("B", s_mid) + [_mk_item("mob_b", 1, 1)]
    opts["C"] = [
        _mk_item("clear", *rq(0.3, 0.7), "治理区面积×平均清危厚度0.3~0.7m"),
        _mk_item("pile", *_pile_counts(L), "沿治理段布桩、桩距按5~6m计"),
        _mk_item("cable_frame", *rq(0.35, 0.50), "治理区面积×0.35~0.50"),
        _mk_item("ditch_con", *rl(1.0, 1.2), "坡长×1.0~1.2"),
    ] + _mon_items("C", s_mid) + [_mk_item("mob_c", 1, 1)]
    return opts


_ZONE_NAME = {"collapse": "垮塌集中段", "landslide": "变形集中段", "debris": "沟道治理段"}


def _item_formula(opt_key: str, it: Dict[str, Any]) -> str:
    qty = _fmt_qty(*it["qty"])
    if it["key"] == "mon_all":
        return (f"方案{opt_key}｜{it['label']}≈{it['coef']}≈{qty}{it['unit']}"
                f"（合计≈{_fmt_wan(it['sub_mid'])}万）")
    p = it["price"]
    if it["coef"]:
        return (f"方案{opt_key}｜{it['label']}≈{it['coef']}≈{qty}{it['unit']}"
                f"（参考单价{p[0]:g}~{p[1]:g}元/{it['unit']}）")
    return (f"方案{opt_key}｜{it['label']}{qty}{it['unit']}"
            f"（参考单价{p[0]:g}~{p[1]:g}元/{it['unit']}）")


def _opt_chain(opt_key: str, items) -> str:
    parts = []
    for it in items:
        if it["key"] == "mon_all":
            parts.append(f"{it['label']}{_fmt_qty(*it['qty'])}{it['unit']}"
                         f"（{it['price_desc']}）≈{_fmt_wan(it['sub_mid'])}万")
            continue
        qm = sum(it["qty"]) / 2.0
        pm = sum(it["price"]) / 2.0
        sub = qm * pm / 10000.0
        parts.append(f"{it['label']}{_fmt_qty(*it['qty'])}{it['unit']}"
                     f"（单价{it['price'][0]:g}~{it['price'][1]:g}元/{it['unit']}）"
                     f"≈{_fmt_wan(sub)}万")
    return "＋".join(parts)


def _merge_monitors(items):
    """展示用：把多个监测分项合并为一条"安全监测"（费用仍按分项独立计算，
    合并条目携带 sub_mid 供展示链引用，避免出现"单价0"类展示错误）。"""
    mons = [it for it in items if it["key"].startswith("mon_")]
    rest = [it for it in items if not it["key"].startswith("mon_")]
    if len(mons) <= 1:
        return rest + mons
    lo = sum(it["qty"][0] for it in mons)
    hi = sum(it["qty"][1] for it in mons)
    sub_mid = sum((it["qty"][0] + it["qty"][1]) / 2.0 * (it["price"][0] + it["price"][1]) / 2.0
                  for it in mons) / 10000.0
    merged = {"key": "mon_all", "label": "安全监测（GNSS+测斜+简易）", "unit": "点",
              "qty": (lo, hi), "price": (0.0, 0.0),
              "coef": "各监测点数合计", "sub_mid": sub_mid,
              "price_desc": "GNSS 3~8万元/点、测斜孔2.5~6万元/孔、简易0.1~0.3万元/点"}
    return rest + [merged]


def deterministic_l0_estimate(whole: Dict[str, Any]):
    """L0 固定计算模式：由几何参数确定性推导分方案造价。
    返回 None 表示几何参数不足（不创造数据，保留模型原输出）。"""
    try:
        geom = _extract_cost_geometry(whole)
        if not geom:
            return None
        L, H, S = geom["L"], geom["H"], geom["S"]
        kind = _hazard_kind(whole)
        s_mid = (S[0] + S[1]) / 2.0
        S_t = (S[0] * 0.25, S[1] / 3.0)
        items_by_opt = _build_items(kind, L, S_t, s_mid)

        per_option, chain_txt = [], {}
        for k in ("A", "B", "C"):
            items = items_by_opt[k]
            base = sum((it["qty"][0] + it["qty"][1]) / 2.0 * (it["price"][0] + it["price"][1]) / 2.0
                       for it in items) / 10000.0
            mid = base * (1 + _RATE_MID)
            lo, hi = mid * (1 - _BAND), mid * (1 + _BAND)
            label = {"A": "应急", "B": "常规", "C": "加强"}[k]
            per_option.append({"key": k, "label": label,
                               "low": float(_fmt_wan(lo)) if lo < 10 else float(round(lo)),
                               "high": float(_fmt_wan(hi)) if hi < 10 else float(round(hi))})
            chain_txt[k] = _opt_chain(k, _merge_monitors(items))

        # 综合暂估 = 三方案全跨度（包络全部分方案区间：最低~最高），
        # 与 prompt_builder 约定一致："综合暂估low≤min(各方案low)，high≥max(各方案high)"
        span_lo = min(o["low"] for o in per_option)
        span_hi = max(o["high"] for o in per_option)
        zone = _ZONE_NAME.get(kind, "垮塌集中段")

        formulas = [
            f"坡面总面积≈坡长{_fmt_qty(*L)}m×坡高{_fmt_qty(*H)}m≈{_fmt_qty(*S)}m2",
            f"治理区面积（{zone}）≈总面积×1/4~1/3≈{_fmt_qty(*S_t)}m2",
        ]
        for k in ("A", "B", "C"):
            for it in _merge_monitors(items_by_opt[k]):
                formulas.append(_item_formula(k, it))

        components = []
        for k in ("A", "B", "C"):
            for it in _merge_monitors(items_by_opt[k]):
                if it["key"].startswith("mob_"):
                    continue
                components.append(f"{it['label']}（约{_fmt_qty(*it['qty'])}{it['unit']}，方案{k}）")
        components.append("勘查设计与雨季施工安全文明措施费（约占总造价5.5%~10%，公共费用）")

        scale = ("小型" if s_mid < 500 else "中型" if s_mid < 3000
                 else "大型" if s_mid < 10000 else "特大型")
        drivers = [f"{zone}治理范围与清危/清基厚度",
                   "坡脚道路等承灾体保护要求与施工交通组织",
                   "降雨强度与施工季节（雨季措施投入）",
                   "弃渣外运距离与材料运输",
                   "监测项目与周期"]
        if kind == "collapse":
            drivers.insert(1, "危岩/垮塌体分布与防护网覆盖率")
        elif kind == "debris":
            drivers.insert(1, "拦挡坝坝址条件与坝体方量")
        complexity = (f"规模{scale}（坡长约{_fmt_qty(*L)}m、坡高约{_fmt_qty(*H)}m，"
                      f"坡面面积约{_fmt_qty(*S)}m2）；{zone}治理范围沿坡面分布，"
                      f"清危/清基厚度与接触面形态为工程量主要不确定项；"
                      f"本估算为L0概念性暂估，建议尽快补充勘查进入L2施工图预算。")

        chains = []
        for k in ("A", "B", "C"):
            o = next(x for x in per_option if x["key"] == k)
            mid_val = (o["low"] + o["high"]) / 2.0
            chains.append(f"方案{k}（{o['label']}）：{chain_txt[k]}"
                          f"→基准≈{_fmt_wan(mid_val)}万，区间按基准±30%（含措施费率约7.8%）"
                          f"→约{o['low']:g}~{o['high']:g}万")
        basis = (
            "【固定计算模式·概念性暂估】\n"
            f"几何基准：坡长{_fmt_qty(*L)}m、坡高{_fmt_qty(*H)}m→坡面总面积≈{_fmt_qty(*S)}m2；"
            f"治理区面积（{zone}）≈总面积×1/4~1/3≈{_fmt_qty(*S_t)}m2。\n"
            "计价：采用公路地灾治理综合单价经验库（2023~2026市场价，正式引用需地区调差）："
            "主动网GPS2 120~200元/m2、主动网GAR 80~140元/m2、锚杆框架梁60~120元/m2、"
            "锚索框架梁（含锚索）100~200元/m2、清危外运110~240元/m3、浆砌截排水沟350~600元/m、"
            "砼截排水沟450~800元/m、拦石墙400~700元/m3、浆砌挡墙350~550元/m3、"
            "抗滑桩8~20万元/根（硬下限8万）、临时截排水沟150~250元/m、裂缝封填40~80元/m、"
            "GNSS监测3~8万元/点、测斜孔2.5~6万元/孔、简易监测0.1~0.3万元/点。\n"
            + "；\n".join(chains) + "。\n"
            "综合暂估为三方案全跨度（下限取应急方案A最低、上限取加强方案C最高，"
            "包住全部分方案区间；应急A/常规B/加强C各自区间单列对照）；"
            "单价为经验参考价、非预算价，"
            "本估算为概念性暂估、不得作为正式预算，建议补充勘查后进入L2施工图预算。"
        )
        return {
            "low": span_lo,
            "high": span_hi,
            "per_option": per_option,
            "components": components,
            "formulas": formulas,
            "drivers": drivers,
            "complexity": complexity,
            "basis": basis,
        }
    except Exception:
        return None


def report_geometry(whole: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """返回报告造价实际采用的坡长、坡高与灾种类别，供重算面板带出真实预设值。

    此前面板预设值写死为坡高 12m、坡长 30m，而报告写的是坡高 20~30m、坡长约
    100m（20261213 审查发现），用户一打开就看到与报告不一致的数字。这里直接
    复用造价算法的提取结果，保证面板和报告读到的是同一组值。
    提取不到时返回 None，面板留空让用户自己填。
    """
    geom = _extract_cost_geometry(whole)
    if not geom:
        return None
    return {
        "slope_length_m": (geom["L"][0] + geom["L"][1]) / 2.0,
        "slope_height_m": (geom["H"][0] + geom["H"][1]) / 2.0,
        "length_range_m": list(geom["L"]),
        "height_range_m": list(geom["H"]),
        "hazard_kind": _hazard_kind(whole),
    }


def recalc_with_field_params(slope_length_m, slope_height_m, hazard_primary: str = ""):
    """按现场复核的坡长、坡高重算三档造价——与页面造价走同一个函数。

    存在的理由（20261213 审查发现）：此前的重算接口用另一套「单位面积指标」
    公式，同一条记录面板给出 A 约 57~101 万元，而页面显示 A 3.6~6.7 万元，
    相差十倍以上，且点击后会把面板结果写回记录。本入口只做一件事：把显式
    几何参数拼成 deterministic_l0_estimate 能读取的输入，其余完全复用，
    因此面板与页面不会出现两套算法。

    参数不足或超出算法适用范围时返回 None（不编造数字）。
    """
    try:
        L = float(slope_length_m)
        H = float(slope_height_m)
    except (TypeError, ValueError):
        return None
    if not (L > 0 and H > 0):
        return None
    whole = {
        "summary": f"坡长约{L:g}米，坡高约{H:g}米",
        "hazard_type": {"primary": str(hazard_primary or "")},
    }
    return deterministic_l0_estimate(whole)
