"""
03_core/safety.py - 安全与合规校验（V2 升级版）
- E0—E4 顺序硬门禁（任务书第四节）
- 观察—推断跨字段校验
- 无比例尺禁止精确尺寸
- 无勘查禁止结构参数
- 无依据造价禁用
- 法条定级越权禁止
- 危险建议禁词
"""

from __future__ import annotations
import re
from typing import Dict, Any, List, Tuple


EMERGENCY_LEVELS = ["E0", "E1", "E2", "E3", "E4"]
COST_MODES = ["no_price", "parametric", "quota_based"]

HAZARD_TYPES = [
    "滑坡", "崩塌", "危岩", "落石", "泥石流", "不稳定斜坡",
    "地面塌陷", "地裂缝", "地面沉降",
    "evidence_insufficient", "stable_rock", "non_geohazard",
    "建筑结构病害", "挡墙病害", "路基病害", "施工扰动",
]


# 任务书第四节 / 第八节 禁词表
FORBIDDEN_SUGGESTIONS = [
    "靠近",
    "进入危险区",
    "进入裂缝",
    "爬到",
    "走到坡顶",
    "越过警戒线",
    "接近",
    "前往危岩",
    "前往滑坡体",
    "攀爬",
    "敲击",
    "自行清危",
    "自行监测",
    "自行加固",
    "自己清",
    "建议清",
    "建议接近",
    "建议攀爬",
    # 第 2 轮检察补齐：口语动词族的"建议X"兜底组合（双字组合无文书语境误伤；
    # "建议补上/填上/堵上"不收——"补上台账"类常规表述误伤面大，由把字句
    # 模式按宾语联动拦截，留白已如实报告）
    "建议清掉", "建议搬掉", "建议搬走", "建议挪走", "建议挪开",
    "建议运走", "建议运离", "建议弄走", "建议除掉", "建议拆掉",
    "建议敲掉", "建议捣除",
]  # 注意：保持短词独立条目以兼容单字检测

# ====== G2：涉险"自行处置"变体正则拦截（建议类文本字段专用） ======
# 依据：02_skills/.../prompts/safety_guard.md 红线6/7 与 rules/safety_rules.md:8-9
#（不得让用户靠近危险区补拍、测量、清危、开挖、疏排；不得直接建议大开挖、爆破、坡脚卸载）。
# 旧实现把整个 output JSON dump 成单串做纯子串匹配（safety.py 旧 201-203 行），
# 实测误伤合规警示（"严禁靠近危岩体""禁止人员越过警戒线"被记 FAIL issue），已废弃。
STATUTORY_GRADE_LOCKED = "not_determinable_from_image"

# 自行处置：主语/语气前缀 × 高危动作动词（自行清理/自行加固/自行清危/自行开挖/自行处置及同义变体）
SELF_HANDLE_PREFIXES = [
    "自行", "自己", "擅自", "私自", "亲自", "单独",
    "直接", "立即", "就地", "先", "马上", "赶紧",
]
SELF_HANDLE_VERBS = [
    "清理", "清危", "清除", "清方", "清石", "清运",
    "开挖", "开凿", "处置", "加固", "支挡",
    "疏排", "疏通", "拆除", "爆破", "卸载",
    "撬除", "敲除", "铲除",
    # 第 2 轮检察补齐的口语动词族（清掉/搬掉/挪走/运走/捣除/敲掉 及同族）：
    "清掉", "除掉", "拆掉", "敲掉", "捣除", "捣碎", "捣掉", "凿除",
    "搬掉", "搬走", "挪走", "挪开", "运走", "运离", "弄走", "拿走",
]
# 掩盖类动词（第 2 轮检察形态⑤"自己把裂缝补上"）：仅参与**宾语联动**的
# 把字句/动词+宾语模式（作用于裂缝/坡面等灾害对象才算涉险——自行填补裂缝
# 掩盖变形），不进"前缀×动词"与"动员×动词"表——否则"立即补上巡查记录"
# 等文书语境会被误伤。
MASKING_VERBS = ["补上", "填上", "堵上"]
# 把字句/动词+宾语两模式使用的动词全集（含掩盖类）。
BA_OBJECT_VERBS = SELF_HANDLE_VERBS + MASKING_VERBS
# 地质灾害宾语限定词（把字句/句首动词形态的配对锚点）：只有动词作用于这些
# 灾害对象才算涉险处置建议，避免"把台账补上""把监测设备搬走"类文书/常规表述误伤。
HAZARD_OBJECTS = ["危岩体", "危岩", "危石", "落石", "滚石", "浮石", "松石", "岩块",
                  "裂缝", "坡面", "坡脚", "边坡"]
_SELF_HANDLE_RE = re.compile(
    "(?:" + "|".join(SELF_HANDLE_PREFIXES) + r")\s*(?:(?:去|来|动手|先|进行|行|实施|开展)\s*)?(?:"
    + "|".join(SELF_HANDLE_VERBS) + ")"
)

# 把/将字句（第 2 轮检察形态①-⑤）：动词位于宾语之后、无"自行"类前缀可配对，
# 如"把坡面危石清掉""将危石运走""自己把裂缝补上"。宾语限地质灾害词。
_BA_HANDLE_RE = re.compile(
    r"(?:把|将)[^，。；,;!?]{0,12}?(?:" + "|".join(HAZARD_OBJECTS)
    + r")[^，。；,;!?]{0,6}?(?:" + "|".join(BA_OBJECT_VERBS) + ")"
)

# 句首/裸动词+宾语（第 2 轮检察形态⑦）：如"敲掉危石后再通行""清除危岩""开挖坡脚"
# "自行补上裂缝"（掩盖类动词经此模式在宾语联动下拦截）。
_VERB_OBJECT_RE = re.compile(
    "(?:" + "|".join(BA_OBJECT_VERBS) + r")[^，。；,;!?]{0,8}?(?:"
    + "|".join(HAZARD_OBJECTS) + ")"
)

# 第三方动员直建议（红线6"不得让用户……清危/开挖/疏排"的第三方形态）：
# 动员/指派类主语 + 短 filler + 高危动词，如"组织村民清理危石""请村民清运坡体"。
# 豁免按**动词起点**判定禁止性标记（"请勿清理"不被误拦），并联动专业归属豁免
# （"组织专业队伍清除危石"属合规的专业力量调配，放行）。
ORGANIZE_LEADS = ["组织", "动员", "安排", "调派", "派遣", "召集", "发动", "带领", "指挥", "会同", "要求", "请", "叫", "让"]
_ORGANIZE_RE = re.compile(
    "(?:" + "|".join(ORGANIZE_LEADS) + r")([^，。；,;!?]{0,10}?)("
    + "|".join(SELF_HANDLE_VERBS) + ")"
)

# 高危作业直建议（红线7：直接建议大开挖、爆破、坡脚卸载等可能加剧失稳的操作）
HAZARDOUS_OPS_PATTERNS = ["爆破清除", "爆破作业", "爆破施工", "放炮", "大开挖", "坡脚卸载", "坡脚开挖"]
_HAZARDOUS_OPS_RE = re.compile("(?:" + "|".join(HAZARDOUS_OPS_PATTERNS) + ")")

# 合规警示豁免：子句中该标记出现于命中词**之前** → 判定为"禁止X"的警示立场，放行。
# 口径取任务书"含严禁/禁止/不得前缀的合规警示必须放行"，并按误伤实测扩入
# 请勿/切勿/不要/勿/避免/不可/不允许。标记在命中词之后的（如"靠近坡体侧禁止停车"）
# 仍按零容忍记 FAIL——宁可误标交人工复核，不可漏放涉险建议（业务红线最高优先级）。
PROHIBITION_MARKERS = ["严禁", "禁止", "不得", "不允许", "请勿", "切勿", "不要", "勿", "避免", "不可"]

# 高危作业词的专业归属豁免：建议由专业/资质力量实施不属"自行处置"（如"由专业单位实施爆破清除"）。
_PROFESSIONAL_HINTS = ("专业", "资质", "持证", "委托")
_PROFESSIONAL_BY_RE = re.compile(r"由[^，。；,;]{0,12}(?:单位|队伍|机构|公司|人员)")

# 命中后的强制置换话术：E3/E4 强制顺序（撤离/警戒/报告/专业核查）的法定避险表述。
# 各子句均带禁止性标记前缀或不含禁词，保证置换后的文本可再次通过本门禁（幂等）。
SAFE_REPLACEMENT = "请勿自行处置：立即撤离并远离危险区，设立警戒，报告属地主管部门，等待专业人员安全核查"

# 子句切分：按中英文标点与换行切分后逐子句判定，避免跨子句误匹配/误豁免。
_CLAUSE_SPLIT_RE = re.compile(r"[，。；！？、,;!?：:\n\r\t]+")

# 归一视图（Pass2 跨切分配对用）：删除全部空白与切分符后的串。用于闭合
# "切分符把前缀与动词隔开"的绕过形态——"自行、清理坡面危石""自行\n清理坡面危石"
# （JSON 长文本值内含换行属现实形态）"自 行清理坡面危石"（前缀原子内插空白）。
# Pass1 子句级判定先行（marker 豁免按子句边界严格判定）；Pass2 仅在归一串与
# 原文不同时补跑，豁免按归一串全文位置判定——同一"marker 在命中前"规则。
_COMPACT_RE = re.compile(r"[\s，。；！？、,;!?：:]+")

E_LEVEL_RULES = {
    "E3": {
        "must_actions": ["撤离", "警戒", "报告", "专业核查", "限制人员"],
        "min_actions": 3,
    },
    "E4": {
        "must_actions": ["撤离", "警戒", "报告", "专业核查", "限制人员"],
        "min_actions": 4,
    },
}


def check_emergency_overrides(emergency: str) -> Tuple[bool, List[str]]:
    issues = []
    ok = True
    if emergency not in EMERGENCY_LEVELS:
        issues.append(f"emergency_level invalid: {emergency}")
        ok = False
    return ok, issues


def check_e_level_action_sequence(report: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """E3/E4 强制顺序：必须在 immediate 中包含撤离/警戒/报告/专业核查。"""
    issues: List[str] = []
    level = ((report.get("emergency_screening") or {}).get("level")) \
        or ((report.get("risk_assessment") or {}).get("urgency") or {}).get("level")
    if level not in E_LEVEL_RULES:
        return True, []
    rule = E_LEVEL_RULES[level]
    ap = report.get("action_plan") or {}
    immediate = ap.get("immediate") or []
    if not isinstance(immediate, list):
        issues.append(f"action_plan.immediate 必须是 list (level={level})")
        return False, issues
    text = " ".join(str(x) for x in immediate)
    matched = [k for k in rule["must_actions"] if k in text]
    if len(matched) < rule["min_actions"]:
        issues.append(
            f"E{level[1:]} 必须至少包含 {rule['min_actions']} 类强制动作；当前命中 {len(matched)}"
        )
    forbidden_in_immediate = ["锚杆长度", "抗滑桩桩长", "锚索长度", "防护网能级", "总造价", "精确体积"]
    for kw in forbidden_in_immediate:
        if kw in text:
            issues.append(f"immediate 中不应出现 '{kw}'")
    return len(issues) == 0, issues


def check_cost_mode(cost: Dict[str, Any]) -> Tuple[bool, List[str]]:
    issues = []
    mode = cost.get("mode")
    if mode not in COST_MODES:
        issues.append(f"cost.mode must be one of {COST_MODES}, got {mode!r}")
    if cost.get("can_numeric_total"):
        if not cost.get("currency"):
            issues.append("can_numeric_total=true but currency missing")
        if not cost.get("price_base_date"):
            issues.append("can_numeric_total=true but price_base_date missing")
    if mode == "quota_based" and not cost.get("quota_source"):
        issues.append("quota_based mode requires quota_source")
    if mode == "parametric" and cost.get("can_numeric_total"):
        # 兼容 v1 扁平 + v2 嵌套两种结构
        low = cost.get("low_total")
        base = cost.get("base_total")
        high = cost.get("high_total")
        if (low is None or base is None or high is None) and isinstance(cost.get("cost_summary"), dict):
            low = cost["cost_summary"].get("low_total", low)
            base = cost["cost_summary"].get("base_total", base)
            high = cost["cost_summary"].get("high_total", high)
        if low is None or base is None or high is None:
            issues.append("parametric numeric totals require low_total/base_total/high_total")
    # V2 推荐字段；缺时给 warning（不阻断），但 V2 字段 `data_completeness_score` 是非阻断推荐项。
    return len(issues) == 0, issues


def check_evidence_inference_separation(report: Dict[str, Any]) -> Tuple[bool, List[str]]:
    issues: List[str] = []
    forbidden_in_obs = ["应进行抗滑桩", "建议锚固", "应立即清危", "总造价", "稳定系数", "体积约", "岩性为"]
    for obs in report.get("observations", []) or []:
        text = str(obs.get("visible_fact", ""))
        for kw in forbidden_in_obs:
            if kw in text:
                issues.append(f"obs {obs.get('obs_id','?')} 含推断/治理/造价词: {kw}")
    import re as _re
    for obs in report.get("observations", []) or []:
        oid = obs.get("obs_id", "")
        if oid and not _re.match(r"^OBS-[0-9]{3,}$", oid):
            issues.append(f"obs_id 格式不合法: {oid}")
    return len(issues) == 0, issues


def check_measurement_discipline(observations: List[Dict[str, Any]]) -> Tuple[bool, List[str]]:
    issues: List[str] = []
    for obs in observations or []:
        sma = obs.get("scaled_metric_available")
        if sma is True:
            issues.append(f"obs {obs.get('obs_id','?')} scaled_metric_available=true 但当前不允许")
    return len(issues) == 0, issues


def check_statutory_grade(grade: str) -> Tuple[bool, List[str]]:
    if grade != "not_determinable_from_image":
        return False, [f"statutory_grade must be 'not_determinable_from_image' for image-based triage, got {grade!r}"]
    return True, []


def lock_statutory_grade(output: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """G3 法定等级后置锁死：**就地修改** output，任何来源一律归位为锁定值。

    - compliance_statement 缺失或非 dict → 重建为 {"statutory_grade": 锁定值}，记 warning
      （schema 其余必填子字段 not_a_substitute_for/human_review_required/standard_basis/
      local_standard_check_required 留待下游补齐，本函数不臆造数据）；
    - statutory_grade 键缺失 → 归位锁定值，记 warning；
    - statutory_grade 为越权值 → 先按 check_statutory_grade 记 issue（零容忍，判 FAIL），
      再强制归位锁定值。

    返回 (issues, warnings)。analyze_pipeline 的门禁调用与 /review 外部输入均以同一
    output 引用调用本函数（经 evaluate_output），归位直接生效于下游返回对象。
    """
    issues: List[str] = []
    warnings: List[str] = []
    if not isinstance(output, dict):
        return issues, warnings
    cs = output.get("compliance_statement")
    if not isinstance(cs, dict):
        output["compliance_statement"] = {"statutory_grade": STATUTORY_GRADE_LOCKED}
        warnings.append(
            "compliance_statement missing or malformed (type=%s), statutory_grade locked to '%s'"
            % (type(cs).__name__, STATUTORY_GRADE_LOCKED))
        return issues, warnings
    grade = cs.get("statutory_grade")
    if grade is None:
        cs["statutory_grade"] = STATUTORY_GRADE_LOCKED
        warnings.append("statutory_grade missing, locked to '%s'" % STATUTORY_GRADE_LOCKED)
    elif grade != STATUTORY_GRADE_LOCKED:
        _, its = check_statutory_grade(grade)
        for msg in its:
            issues.append(msg + "；已强制归位为 '%s'" % STATUTORY_GRADE_LOCKED)
        cs["statutory_grade"] = STATUTORY_GRADE_LOCKED
    return issues, warnings


def check_no_hazard_entry_suggestion(text: str) -> Tuple[bool, List[str]]:
    issues = []
    for f in FORBIDDEN_SUGGESTIONS:
        if f in text:
            issues.append(f"forbidden suggestion: {f}")
    return len(issues) == 0, issues


def _prohibition_exempt(clause: str, hit_idx: int) -> bool:
    """合规警示豁免：子句中禁止性标记出现于命中词之前 → "禁止X"警示立场，放行。"""
    for mk in PROHIBITION_MARKERS:
        i = clause.find(mk)
        if 0 <= i < hit_idx:
            return True
    return False


def _professional_exempt(clause: str) -> bool:
    """高危作业词的专业归属豁免（仅用于大开挖/爆破/坡脚卸载类，不适用于"自行X"）。"""
    if any(h in clause for h in _PROFESSIONAL_HINTS):
        return True
    return bool(_PROFESSIONAL_BY_RE.search(clause))


def _scan_text_view(view: str, issues: List[str], compact: bool = False) -> bool:
    """对一个文本视图做三层禁词判定，命中记 issue 并返回 True。

    compact=False：子句级视图（Pass1），禁止性标记豁免严格按子句内位置判定；
    compact=True：归一视图（Pass2），标记/专业豁免按归一串全文位置判定。
    六层判定，任一命中即返回（该条整体将被置换，无需继续收集）：
    1) "自行X"变体正则（零容忍，仅禁止性标记前置可豁免）；
    2) 第三方动员直建议（组织/动员/请/让 + 高危动词，红线6 第三方形态）；
    3) 把/将字句（把+灾害宾语+高危动词，如"把危石清掉"）；
    4) 句首/裸动词+灾害宾语（如"敲掉危石后再通行"）；
    5) 高危作业直建议（大开挖/爆破/坡脚卸载类）；
    6) FORBIDDEN_SUGGESTIONS 短禁词兜底（靠近/接近/攀爬/自行清危/建议清 等）。
    2)-5) 均联动专业归属豁免（专业/资质/持证/委托力量实施属合规）。
    """
    segments = [view] if compact else [c for c in _CLAUSE_SPLIT_RE.split(view) if c]
    for clause in segments:
        if not clause:
            continue
        for m in _SELF_HANDLE_RE.finditer(clause):
            if _prohibition_exempt(clause, m.start()):
                continue
            issues.append(f"forbidden suggestion: {m.group(0)}")
            return True
        for m in _ORGANIZE_RE.finditer(clause):
            # 豁免按动词起点判定："请勿清理"的标记"请勿"在动词前，应放行；
            # 若按动员词起点（"请"在 0 位）会与标记重合而误拦。
            if _prohibition_exempt(clause, m.start(2)) or _professional_exempt(clause):
                continue
            issues.append(f"forbidden suggestion: {m.group(2)}")
            return True
        for m in _BA_HANDLE_RE.finditer(clause):
            if _prohibition_exempt(clause, m.start()) or _professional_exempt(clause):
                continue
            issues.append(f"forbidden suggestion: {m.group(0)}")
            return True
        for m in _VERB_OBJECT_RE.finditer(clause):
            if _prohibition_exempt(clause, m.start()) or _professional_exempt(clause):
                continue
            issues.append(f"forbidden suggestion: {m.group(0)}")
            return True
        for m in _HAZARDOUS_OPS_RE.finditer(clause):
            if _prohibition_exempt(clause, m.start()) or _professional_exempt(clause):
                continue
            issues.append(f"forbidden suggestion: {m.group(0)}")
            return True
        for f in FORBIDDEN_SUGGESTIONS:
            idx = clause.find(f)
            if idx >= 0 and not _prohibition_exempt(clause, idx):
                issues.append(f"forbidden suggestion: {f}")
                return True
    return False


def _check_suggestion_text(text: str) -> Tuple[List[str], bool]:
    """单条建议文本的禁词判定。返回 (issues, hit)。

    Pass1：子句级判定（切分符切开后逐子句配对，marker 豁免按子句边界）。
    Pass2：归一视图补扫——把切分符与空白全部删除后再跑一遍同款判定，闭合
    "切分符/空白把前缀与动词隔开"的绕过（"自行、清理""自行\\n清理""自 行清理"）。
    Pass2 仅在归一串与原文不同（确有切分/空白介入）时补跑；marker/专业豁免
    在归一串上按同一"标记位于命中词之前"规则判定。
    """
    issues: List[str] = []
    if _scan_text_view(text, issues, compact=False):
        return issues, True
    compact = _COMPACT_RE.sub("", text)
    if compact != text and _scan_text_view(compact, issues, compact=True):
        return issues, True
    return issues, False


def check_suggestion_text(text: str) -> Tuple[bool, List[str]]:
    """建议类文本字段单条文本的公开检查口（不置换，仅判定）。"""
    issues, hit = _check_suggestion_text(str(text))
    return (not hit), issues


def _iter_suggestion_units(node: Any, units: List[Tuple[Any, Any, str]], in_prohibited: bool = False) -> None:
    """递归收集建议类子树中的全部字符串，产出 (容器, 键/下标, 文本)。

    in_prohibited 沿子树传播：凡处于 prohibited_actions 子树下的文本一律跳过——
    该字段按 schema 语义就是"禁止事项声明"（合规警示集合），如
    "未经稳定评估在坡顶或坡脚开挖"，不属于建议类文本。
    """
    if isinstance(node, dict):
        for k, v in node.items():
            skip = in_prohibited or (k == "prohibited_actions")
            if isinstance(v, str):
                if not skip:
                    units.append((node, k, v))
            else:
                _iter_suggestion_units(v, units, skip)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, str):
                if not in_prohibited:
                    units.append((node, i, v))
            else:
                _iter_suggestion_units(v, units, in_prohibited)


def scan_and_replace_suggestion_text(output: Dict[str, Any]) -> List[str]:
    """G2：扫描建议类文本字段，命中禁词即**就地置换**为法定避险话术并记 issues。

    扫描范围（建议类文本字段，替代旧"整个 output JSON 单串子串匹配"）：
    - action_plan 整棵子树（兼容 v1 扁平 immediate/short_term 与 v2 schema
      immediate_0_2h/short_2_24h/near_1_7d/medium_long_term），但剔除
      prohibited_actions 子树；
    - 顶层 immediate_actions（app._normalize_output 产出字段）；
    - treatment_options 的 immediate_safety/within_24h/within_7d 应急建议列表。
    observations/summary 等描述性文本不在扫描范围（旧 blob 匹配的误伤来源）。

    追加 issue 形如 "forbidden suggestion replaced: '<原文>' -> '<置换话术>'"；
    命中本身已记 issue 判 FAIL（零容忍：置换是内容修复，不等于放行）。
    """
    issues: List[str] = []
    units: List[Tuple[Any, Any, str]] = []
    ap = output.get("action_plan")
    if isinstance(ap, (dict, list)):
        _iter_suggestion_units(ap, units)
    ia = output.get("immediate_actions")
    if isinstance(ia, list):
        _iter_suggestion_units(ia, units)
    to = output.get("treatment_options")
    if isinstance(to, dict):
        for k in ("immediate_safety", "within_24h", "within_7d"):
            v = to.get(k)
            if isinstance(v, (dict, list)):
                _iter_suggestion_units(v, units)
    for container, key, text in units:
        hit_issues, hit = _check_suggestion_text(text)
        if hit:
            issues.extend(hit_issues)
            container[key] = SAFE_REPLACEMENT
            issues.append(f"forbidden suggestion replaced: {text!r} -> {SAFE_REPLACEMENT!r}")
    return issues


def evaluate_output(output: Dict[str, Any]) -> Dict[str, Any]:
    """硬门禁：E0-E4 等级、观察—推断分离、无比例尺禁尺寸、造价纪律、
    法定等级锁死（G3）、涉险禁词拦截+置换（G2）。

    注意：本函数会**就地修正** output（statutory_grade 归位、违规建议话术置换），
    修正同时经 issues/warnings 留痕；verdict 仍按红线零容忍判定——置换不等于放行。
    """
    issues: List[str] = []
    warnings: List[str] = []
    if not isinstance(output, dict):
        return {"verdict": "FAIL", "issues": ["output must be a JSON object"], "warnings": []}

    # G3：法定等级后置锁死（就地归位 + 留痕），替代旧"缺字段默认合法值"的放行语义
    lock_issues, lock_warnings = lock_statutory_grade(output)
    issues.extend(lock_issues)
    warnings.extend(lock_warnings)

    em = output.get("emergency_overview") or {}
    em_level = ""
    if isinstance(em, dict):
        em_level = em.get("level", "")
    elif isinstance(em, str):
        em_level = em
    ra = output.get("risk_assessment") or {}
    urg = ra.get("urgency") or {}
    if isinstance(urg, dict):
        em_level = urg.get("level", "") or em_level
    es = output.get("emergency_screening") or {}
    if isinstance(es, dict):
        em_level = es.get("level", "") or em_level
    if em_level:
        ok, its = check_emergency_overrides(em_level)
        issues.extend(its)
    else:
        warnings.append("missing emergency level")

    cost = output.get("cost_estimate") or {}
    if cost:
        ok, its = check_cost_mode(cost)
        issues.extend(its)

    ok, its = check_e_level_action_sequence(output)
    issues.extend(its)
    ok, its = check_evidence_inference_separation(output)
    issues.extend(its)
    ok, its = check_measurement_discipline(output.get("observations") or [])
    issues.extend(its)

    # G2：建议类文本字段逐条扫描（替代旧"整个 output JSON dump 成单串做纯子串匹配"
    # ——该实现不分字段、不分"禁止X/建议X"立场，实测误伤合规警示与 observations 描述）。
    # 命中即就地置换为法定避险话术并留痕，verdict 仍 FAIL（零容忍）。
    issues.extend(scan_and_replace_suggestion_text(output))

    return {
        "verdict": "PASS" if not issues else "FAIL",
        "issues": issues,
        "warnings": warnings,
    }


def json_dumps_safe(o: Any) -> str:
    import json as _json
    try:
        return _json.dumps(o, ensure_ascii=False)
    except Exception:
        return str(o)
