"""
03_core/prompt_builder.py - 为视觉模型调用组装 prompt + response_schema

职责：
- 读取 02_skills/.../prompts/ 下的 system_prompt.md + evidence_extraction.md，
  拼成一次 vision 调用的完整 prompt；
- 读取 02_skills/.../prompts/hazard_narrative_templates.md（专业描述段落写作
  规范与金标准范例），注入 geological_narrative 字段说明处（就近原则）；
- 读取 02_skills/.../schemas/output.schema.json 作为结构化输出约束；
- 把图片 base64 列表 + 用户元数据封装成 ModelCallRequest。

为什么不放在 09_model 里：
- prompt 与 schema 属于"领域知识"，与项目结构（02_skills）强绑定；
- 09_model 保持纯传输层（只关心 HTTP/重试/降级），不耦合 Skill 文件。
"""

from __future__ import annotations
import base64
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from importlib import util as _u
import sys as _sys

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_ROOT) not in _sys.path:
    _sys.path.insert(0, str(_ROOT))

# 复用 09_model 的 ModelCallRequest
_spec = _u.spec_from_file_location("_mc_req", str(_ROOT / "09_model" / "base_provider.py"))
_mod = _u.module_from_spec(_spec); _sys.modules["_mc_req"] = _mod; _spec.loader.exec_module(_mod)
ModelCallRequest = _mod.ModelCallRequest


SKILL_DIR = _ROOT / "02_skills" / "geohazard_image_investigator_cn_v1"
PROMPTS_DIR = SKILL_DIR / "prompts"
SCHEMAS_DIR = SKILL_DIR / "schemas"

OUTPUT_SCHEMA_PATH = SCHEMAS_DIR / "output.schema.json"
# 视觉提取精简 schema：只要求模型输出它能从图片看到的内容
VISION_EXTRACTION_SCHEMA_PATH = SCHEMAS_DIR / "vision_extraction.schema.json"
# 专业描述段落（geological_narrative）写作规范与金标准范例（单一事实源，总工可直接修订）
NARRATIVE_TEMPLATES_PATH = PROMPTS_DIR / "hazard_narrative_templates.md"

# 灾种模板锚点（测试与断言共用，防止字符串在多处漂移）
HAZARD_TEMPLATE_ANCHORS = [
    "崩塌/落石/危岩类", "滑坡类", "泥石流类",
    "水毁/冲刷类", "路基沉降/塌陷类", "地裂缝类", "其他/无法归类",
]


def load_output_schema() -> Optional[Dict[str, Any]]:
    """加载完整 output.schema.json；不存在返回 None。"""
    if not OUTPUT_SCHEMA_PATH.exists():
        return None
    try:
        return json.loads(OUTPUT_SCHEMA_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def load_vision_extraction_schema() -> Optional[Dict[str, Any]]:
    """加载视觉提取精简 schema（模型只需输出可见部分，其余由后端装配）。"""
    if not VISION_EXTRACTION_SCHEMA_PATH.exists():
        return None
    try:
        return json.loads(VISION_EXTRACTION_SCHEMA_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def load_output_structure() -> str:
    """读取输出字段结构（单一事实源 output_structure.md）。缺失返回空串不抛错。"""
    p = PROMPTS_DIR / "output_structure.md"
    try:
        if p.exists():
            return p.read_text(encoding="utf-8-sig").strip()
    except Exception:
        pass
    return ""


def load_narrative_templates() -> str:
    """读取专业描述段落写作规范与金标准范例。

    缺失/编码异常返回空串（不抛错）：保证 MockProvider、e2e 等链路
    在模板文件意外缺失时仍可运行，仅丢失范例注入。
    """
    try:
        if NARRATIVE_TEMPLATES_PATH.exists():
            return NARRATIVE_TEMPLATES_PATH.read_text(encoding="utf-8-sig").strip()
    except Exception:
        pass
    return ""


def build_system_prompt() -> str:
    """拼接 system_prompt.md + evidence_extraction.md 作为一次调用的指令。"""
    parts: List[str] = []
    for name in ("system_prompt.md", "evidence_extraction.md", "safety_guard.md"):
        p = PROMPTS_DIR / name
        if p.exists():
            parts.append(p.read_text(encoding="utf-8").strip())
    return "\n\n---\n\n".join(parts)


def _format_metadata(metadata: Optional[Dict[str, Any]]) -> str:
    """把用户元数据格式化为 prompt 中可读的文本块。"""
    if not metadata:
        return "（无附加元数据）"
    lines = []
    for k, v in metadata.items():
        if v in (None, "", []):
            continue
        val = "、".join(str(x) for x in v) if isinstance(v, list) else str(v)
        lines.append(f"- {k}: {val}")
    return "\n".join(lines) if lines else "（无附加元数据）"


def encode_image_file(path: Path) -> Optional[str]:
    """把图片文件读为 base64 字符串。失败返回 None。
    仅接受常见图片扩展名；超大文件（>20MB）返回 None 以避免撑爆上下文。
    """
    if not path.exists() or not path.is_file():
        return None
    if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        return None
    try:
        if path.stat().st_size > 20 * 1024 * 1024:
            return None
        return base64.b64encode(path.read_bytes()).decode("ascii")
    except Exception:
        return None


def build_vision_request(
    image_paths: List[str],
    metadata: Optional[Dict[str, Any]] = None,
    image_base64_list: Optional[List[str]] = None,
    kb_snippets: Optional[List[Dict[str, Any]]] = None,
) -> ModelCallRequest:
    """构造一次视觉模型调用请求。

    参数：
    - image_paths：项目内相对路径或绝对路径列表（用于回退读取文件）；
    - metadata：用户元数据；
    - image_base64_list：如果调用方已自行编码好 base64，可直接传入，跳过文件读取。
      支持 [{image_id, b64}] 结构（多图证据追溯）。
    - kb_snippets：知识库检索片段 [{doc_id, rel, snippet, meta}]，注入 prompt 供模型参考。

    返回 ModelCallRequest(model_role="vision", ...)。
    """
    if image_base64_list is None:
        image_base64_list = []
        for rel in image_paths:
            # 兼容绝对路径与相对项目根的路径
            p = Path(rel)
            if not p.is_absolute():
                # 尝试相对项目根解析（不引入 path_safety 的强约束，避免循环导入）
                cand = _ROOT / rel
                if cand.exists():
                    p = cand
            b64 = encode_image_file(p)
            if b64:
                image_base64_list.append(b64)

    # 支持两种结构：[str] 或 [{image_id, b64}]；统一提取 b64 并生成编号说明
    image_ids: List[str] = []
    b64_only: List[str] = []
    for i, item in enumerate(image_base64_list):
        if isinstance(item, dict):
            iid = str(item.get("image_id") or f"IMG-{i+1:03d}")
            b64_only.append(str(item.get("b64") or ""))
            image_ids.append(iid)
        else:
            b64_only.append(str(item))
            image_ids.append(f"IMG-{i+1:03d}")
    image_base64_list = b64_only

    # 用精简的视觉提取 schema（模型只需输出可见部分，降低失败率）
    schema = load_vision_extraction_schema() or load_output_schema()
    system = build_system_prompt()

    # 金标准范例与写作规范（就近注入 narrative 字段说明处）
    narrative_tpl = load_narrative_templates()
    # 输出字段结构（单一事实源 output_structure.md）
    output_structure_content = load_output_structure()

    # 图片编号清单（多图证据追溯）
    img_list_text = "、".join(image_ids) if image_ids else "（无）"

    # 知识库检索片段注入（供模型交叉参考；公路规范仅作参考）
    kb_text = ""
    if kb_snippets:
        kb_lines = []
        for i, h in enumerate(kb_snippets[:4], 1):
            meta = h.get("meta") or {}
            code = meta.get("code") or ""
            title = meta.get("title") or meta.get("filename") or ""
            snip = (h.get("snippet") or "").replace("\n", " ")[:200]
            kb_lines.append(f"[{i}] {code}《{title}》：{snip}")
        if kb_lines:
            kb_text = (
                "## 可参考的规范条文（系统知识库检索命中）\n"
                "【引用义务】下列条文若与本次判读的灾种/环节相关（如危岩崩塌、滑坡防治、泥石流、"
                "边坡防护、危险性评估类），你**必须**在 normative_references 中引用其中最相关的 1~3 条，"
                "每条给出：standard_number、standard_name、source_relative_path、chunk_id、页码 page_number、"
                "以及不超过 80 字的 excerpt 摘录（只允许摘录上文给出的条文原文，禁止改写或杜撰页码）；\n"
                "仅当命中条文确实与本次灾种全部无关时，才允许 normative_references 为空；\n"
                "不得引用上文清单之外的规范（防止伪造）；unknown 规范不得描述为现行依据；公路规范仅作交叉参考。\n"
                + "\n".join(kb_lines) + "\n\n"
            )

    # 判断用户描述是否充分：描述过短或为空时，强化图片识别要求
    _user_desc = ""
    if metadata:
        _user_desc = " ".join(str(v) for v in [
            metadata.get("description"), metadata.get("user_question"), metadata.get("location")
        ] if v)
    _desc_sparse = len(_user_desc.strip()) < 15  # 用户描述不足 15 字 → 视为简略

    user_brief = (
        "## 本次任务\n"
        f"图片数量：{len(image_base64_list)}，编号：{img_list_text}\n"
        "（每条证据/观察/地质条件/成因的 source_ids 必须标注对应的图片编号，如 IMG-001）\n"
        + (
            "\n【重点要求】用户描述较为简略或未提供。请**主要通过图片多模态识别**进行详细分析：\n"
            "- 仔细识别图片中的岩性、岩体结构、层理/节理/裂隙发育程度与倾向；\n"
            "- 估计坡高、坡度、坡体形态（定性或宽区间，标注为推断）；\n"
            "- 识别风化程度、地下水渗出、植被异常、堆积物块径与成分；\n"
            "- 识别人工活动痕迹（切坡、堆载、弃渣、排水改变）与承灾体（道路/房屋/管线）；\n"
            "- 把图片可见的变形迹象（裂缝、错台、鼓胀、沉陷、滚石、冲沟）逐条记录；\n"
            "- 基于图片证据推断主灾种与成因链，并按对应灾种模板逐要素组织描述，"
            "不要因用户描述简略就放弃分析。\n\n"
            if _desc_sparse else "\n"
        )
        + "## 用户提供的元数据\n"
        f"{_format_metadata(metadata)}\n\n"
        + kb_text +
        "## 输出要求（严格按结构，供专业复核；字段名用英文，值用中文）\n"
        "请输出一个 JSON 对象，字段类型/必填性/填法/字段间引用关系/好坏范例/输出前自检清单如下：\n"
        + output_structure_content + "\n"
        "  【风险等级硬要求】暴露度与综合风险**必须给出具体等级**（low/medium/high/extreme），不得 unknown。"
        "暴露度基于坡脚可见的承灾体（道路/房屋/人员/设施/植被）判断，未见则给 low 并说明；"
        "综合风险结合危险性与暴露度给出，无承灾体证据时上限 medium，但必须是具体等级。\n"
        "  【地质描述模板】按公路地灾调查实务要求，根据图片识别的灾害类型，按对应模板逐要素描述地质条件。\n"
        "  **关键要求：\n"
        "  ① 必须保留用户给出的所有具体数值、地层名称、岩性、密实度（如『坡度50~60°』『第四系全新统坡残积层』『松散~稍密』），不得改写成模糊描述；\n"
        "  ② **坡高、坡度、块径等几何参数，即使图片中无法精确测量，也必须基于视觉比例给出区间估计**"
        "（如『坡度约60~80°』『坡高约20~40m』『块径一般20~50cm』），禁止写『坡面整体较陡』『估算坡度较大』『近垂直~陡倾』等无数值的模糊话；"
        "参照物换算基准：行车道宽3.5~3.75m、波形护栏高约1.0~1.2m、电杆高8~10m、普通行人身高1.6~1.7m；\n"
        "  ③ **基岩是否裸露必须明确写『基岩裸露』或『基岩未裸露』**，禁止只写『坡面出露岩体』『坡面可见岩石』；\n"
        "  ④ 禁止出现『按视觉相对比例』『估计在』等主观话术；\n"
        "  ⑤ 禁止出现『图片可见』『用户描述』『AI推断』等信息来源标注，直接写事实，像人工撰写；\n"
        "  ⑥ 确实无法判断的标 cannot_determine 并说明原因；照片原理上不可测的量"
        "（汇水面积精确值、流量m3/s、主沟长精确值、爆发年代等）仅当用户或资料给出时引用，"
        "否则标 cannot_determine 或给量级推断并标注，禁止编造；\n"
        "  ⑦ 补全仅限用户未提及的要素（从图片合理推断），不得覆盖或改写用户已给出的具体信息。**\n"
        "  **崩塌/落石/危岩类**（高陡边坡，必须覆盖以下要素，缺任何一项即视为不合格）：\n"
        "    ① 位置关系与边坡成因：公路从危岩体坡脚/坡麓/半坡以何种形式（路堑/半填半挖/桥梁）通过；"
        "路基内侧挖方边坡/自然斜坡/临河（沟）陡崖；能判则判顺向坡/逆向坡/斜交坡；\n"
        "    ② 坡高(m)与坡度(°)：**必须给出具体区间数值**（如坡高25~30m、坡度70~80°），"
        "禁止写『坡面整体较陡』『估算坡度较大』『近垂直~陡倾』等模糊话；确实无法判断的标 cannot_determine 并说明原因；\n"
        "    ③ 基岩是否裸露：**必须明确写『基岩裸露』或『基岩未裸露』**；基岩未裸露时写覆盖层土名+状态+含碎石情况；\n"
        "    ④ 岩性：具体岩石名+层厚（薄层/中厚层/厚层状）+互层与软硬组合（如『中厚层状泥岩、泥质粉砂岩互层，下软上硬』）；\n"
        "    ⑤ 岩体完整性：完整/较完整/较破碎/破碎；结构类型：块状/层状/层状碎裂/碎裂；土质坡写密实状态；\n"
        "    ⑥ 裂隙发育：组数、倾向倾角区间、间距（如『一组顺坡向陡倾卸荷裂隙，倾角75~85°，间距3~5m』）、"
        "张开度与充填物、与临空面组合关系（是否构成不利切割）；\n"
        "    ⑦ 风化与差异风化：各岩层强/弱风化；软硬互层凹腔（深m）与悬挑（长m）；表层风化破碎厚度（如『表层2~3m风化破碎』）；\n"
        "    ⑧ 变形迹象：坡顶/坡面拉裂缝（长m、宽cm）、凹腔、悬挑、新鲜崩落面、掉块痕迹、根部树木歪斜；\n"
        "    ⑨ 危岩体与堆积体规模：危岩体长×宽×厚或体积区间(m3)；堆积体成分与块径：一般XX~XXcm，"
        "最大X.X×X.X×X.Xm（用×，不用*；小块径可用cm）；堆积体方量(m3)；\n"
        "    ⑩ 诱发条件按主次：降雨入渗/差异风化/冻融/车辆振动与爆破/坡脚掏蚀（风振仅高陡薄板状危岩时尾注）；\n"
        "    ⑪ 历史崩塌与既有防护（若可知）：发生时间、方量、后果（断道/砸车/伤人）；拦石墙、被动网、主动网现状；\n"
        "    ⑫ 对承灾体影响与综合定性：坡脚至行车道相对位置（紧邻/有缓坡缓冲）、威胁对象（车辆/行人/房屋/管线）；"
        "并以『综上所述』句收尾：规模等级（落石掉块/小型/中型/大型）+危岩发育程度（发育/较发育/发育差）"
        "+危害程度+失稳模式（坠落式/倾倒式/滑移式，可写『以XX式为主、局部XX式』）。\n"
        "    强风化剥落/土质崩塌分支：基岩未裸露或呈全~强风化时，④⑤⑥按土体与风化残积层描述；"
        "块径按实际（一般5~15cm），不得虚构大块径；失稳模式写『坠落式（剥落掉块）为主、局部滑移式（浅层）』。\n"
        "  **滑坡类**（斜坡失稳，必须按以下顺序覆盖全部要素，缺任何一项即视为不合格）：\n"
        "    ① 位置关系：道路（或桥涵、隧道、房屋）从滑坡体前部/中部/后部通过，或位于滑坡前缘正前方/后缘上方/侧缘"
        "（单张照片按道路与坡体相对位置推断，必须写）；\n"
        "    ② 平面地貌形态：圈椅型/马蹄形/长条形/舌形/纺锤形/簸箕形/不规则（照片仅见局部时，"
        "据可见弧形后壁、台阶状坡面写『平面呈圈椅型（推断）』；也可写『滑坡地貌特征不清晰/已退化』）；\n"
        "    ③ 几何四要素：前缘宽(m)/后缘宽(m)/纵向长(m)/前后缘高差(m)——近景按参照物（行车道宽3.5~3.75m、电杆高8~10m）估，"
        "远景按地貌类比给宽区间（跨度可至2倍、数值取整，前置『约』）；视场不足时写『需地形图/航测核实，据可见局部推测纵向长>XXm』；\n"
        "    ④ 表层坡度：滑体表面平均坡度，给区间（如20~30°，跨度约10°）；若见后缘陡壁另写『后缘壁高XX~XXm、壁面坡度60~70°』，"
        "不得与表层坡度混写；\n"
        "    ⑤ 滑体物质：堆积类型（坡残积/崩坡积块碎石土）→块碎石粒径一般值(cm区间)→大孤石"
        "（如『含少量粒径0.5~2m的大孤石』）→块碎石含量(%)→充填物成分（粉质粘土/砂土等）"
        "→结构密实度（松散/稍密/中密，允许『松散~稍密』过渡）；\n"
        "    ⑥ 滑体厚度与方量：厚度写『推测滑体厚度约XX~XXm』（据地貌形态估算，"
        "平均厚度/纵长比松散堆积型滑坡一般1/20~1/50）；方量按 V≈(前缘宽+后缘宽)/2×纵长×平均厚度×形状系数(0.5~0.7) 估算，"
        "写『滑体方量约XXX万m3』，厚度、面积、方量三者必须自洽；滑面位置必须写『需勘查核实』；\n"
        "    ⑦ 规模等级：按方量定级（GB/T 32864-2016五级：小型<10万m3、中型10~100万m3、大型100~1000万m3、特大型1000万~1亿m3、巨型≥1亿m3；工程口语常将特大型称巨型，如方量约1000万m3的滑坡）；"
        "按厚度定级——浅层<10m、中层10~25m、深层25~50m、超深层>50m；『巨型/大型滑坡』等称谓必须与估算方量一致；\n"
        "    ⑧ 下伏基岩：岩性由照片判写；地层单位（如『三叠系下统』）仅当用户描述或参考资料给出时引用并原文保留，"
        "否则写『下伏基岩为XX岩，地层单位需结合区域地质资料核实』，禁止凭空编造地层年代；\n"
        "    ⑨ 稳定状态：稳定/基本稳定/欠稳定/不稳定（四级之一，不得自创），并给出正反两面变形迹象佐证——"
        "完好证据（房屋、电杆、树木、挡墙、路面『未见（明显）变形迹象』）与变形证据（后缘弧形拉张裂缝及宽深、错台、"
        "前缘隆起/剪出、路面沉降开裂、雨季加剧）至少各写一条，零变形也是证据必须记录；\n"
        "    ⑩ 水文与承灾体影响：泉点/湿地/渗水与排水条件；对公路（沉降/开裂/断道风险）、房屋、管线的"
        "影响程度及现状（如『目前为简易道路通过』）。\n"
        "  **泥石流类**（沟谷，必须覆盖以下要素，缺任何一项即视为不合格；坡面型泥石流按可辨要素描述，汇水面积/主沟长等沟谷要素标 cannot_determine）。"
        "叙事顺序固定为：位置关系→汇水面积→沟谷形态→主沟长/纵坡/沟宽→沟底堆积物→"
        "两岸基岩岩性风化与固体物源→水文（常年流水/汛期枯期）→成因机制→堆积物粒径→"
        "爆发历史/一次冲出量/灾害后果→爆发频率→『综上所述』综合定性句：\n"
        "    ① 位置关系：路线从该泥石流沟形成区/流通区/堆积区以路基/桥涵形式通过"
        "（依据照片中公路与沟道、堆积扇的相对位置及用户描述判断：公路位于沟口扇形地上为堆积区，"
        "位于中游顺直下切段为流通区，位于上游汇水段为形成区；无法判定标 cannot_determine）；\n"
        "    ② 汇水面积(Km2)：用户或资料提供时必须原样保留（如『约10Km2』）；"
        "未提供时按沟谷规模给量级推断并标注；确实无法判断标 cannot_determine，禁止编造精确值；\n"
        "    ③ 沟谷形态与纵坡：冲沟呈『V』字型或『U』字型，沟道纵坡XX~XX°（图片可估，必须给区间数值）；\n"
        "    ④ 主沟长(km)与冲沟宽(m)：主沟长优先采用用户/资料数值；汇水面积已知时可按其量级推断并标注；否则标 cannot_determine；冲沟宽给区间（如3~5m）；\n"
        "    ⑤ 沟底堆积物：成分（泥石流堆积物块碎石土等）与结构状态；\n"
        "    ⑥ 固体物源分析：两岸基岩裸露情况（必须明确『基岩裸露』或『基岩未裸露』）、"
        "岩性（具体岩石名+层厚，如『中厚层状石英片岩』）、表层风化破碎厚度与结构"
        "（如『表层2~3m风化破碎，呈碎裂结构，为泥石流固体物质来源』）；"
        "其他物源类型（崩坡积/坡残积/冲洪积/工程弃渣，照片可辨弃渣须写明）；"
        "物源方量仅在用户或资料给出时保留；\n"
        "    ⑦ 水文条件：沟内常年流水/季节性流水/洪水沟三选一，并用定性对比描述"
        "（如『汛期流量较大，枯期流量较小』）；照片可见水面、湿痕、水痕线时如实记录；禁止编造m3/s数值；\n"
        "    ⑧ 成因机制：地形+水源+物源的启动过程（如『由于边坡陡峻，雨季沟水带动冲沟两岸松散岩块形成泥石流』），"
        "并判别启动方式（水流侵蚀搬运型/崩滑堵沟型/溃决型）；\n"
        "    ⑨ 堆积物粒径：以块碎石为主，块碎石粒径多在XX~XXcm之间，个别最大者可达直径XXm（图片可估，给区间）；\n"
        "    ⑩ 泥痕与过流痕迹：两岸泥痕高度区间、黏泥包裹线、擦痕、弯道超高等"
        "（图片可估，置于堆积物粒径句之后，用于支撑规模与性质判别；无明显痕迹可省略此条）；\n"
        "    ⑪ 爆发历史与灾害后果：最近一次爆发时间（用户/资料优先；照片仅判『新近/陈旧』）、"
        "一次冲出量约XXm3（用户/资料优先，否则按沟内堆积与泥痕范围给量级推断并标注）、"
        "已发后果（冲毁公路、阻塞涵洞、淤埋路基等）及对下游桥涵/道路的潜在淤堵冲击风险；\n"
        "    ⑫ 爆发频率与综合定性：爆发频率（如『一遇暴雨即形成泥石流』，按高/中/低频判别）；"
        "**必须以『综上所述，该泥石流为XX规模、XX频率、危害XX、XX性、以XX为主的泥石流』句式收尾**"
        "（判别标准见下方泥石流分级速查；『危害』为工程定性，非法定灾害等级）。\n"
        "  **泥石流分级速查（判别依据；无法判定的维度用『疑似』或标 cannot_determine，不得凭空定级）**\n"
        "    - 规模（按一次冲出量）：小型<1万m3；中型1~10万m3；大型10~50万m3；特大型（巨型）>50万m3"
        "（界线以规范原文为准，正式引用须给标准号；一次冲出量无资料时按沟内堆积与泥痕范围给量级推断并标注）；\n"
        "    - 频率：高频率——雨季常发或『一遇暴雨即形成泥石流』（重现期<5年）；中频率——5~20年一遇；"
        "低频率——>20年一遇；\n"
        "    - 性质（双通道判别，容重仅在资料给出时引用）：稀性——容重1.3~1.8t/m3，"
        "堆积物有分选、粗颗粒呈叠置状结构、颗粒表面经冲洗较洁净，以水力搬运为主；黏性——容重1.8~2.3t/m3，"
        "堆积无分选、大块石呈『漂浮』结构（巨石嵌于细颗粒基质中）、见泥球或泥膜，整体搬运；\n"
        "    - 亚类（按固相颗粒组成）：水石流——以块碎石为主、细颗粒少；泥石流——粗细颗粒混杂；"
        "泥流——以粉黏粒为主（多见于黄土地区）；\n"
        "    - 危害定性（工程定性，非法定灾害等级，不得写成法定的灾情等级）：危害大——"
        "已冲毁公路/桥涵、阻断交通或直接威胁其安全；危害中等——淤堵涵洞、局部水毁、可及时抢通；危害小——影响轻微。\n"
        "  **水毁/冲刷类**（路基/桥涵，必须覆盖以下要素）：\n"
        "    ① 水流流速与冲刷范围；\n"
        "    ② 路基/桥基淘空深度；\n"
        "    ③ 坡面冲沟密度与深度；\n"
        "    ④ 排水设施损毁情况；\n"
        "    ⑤ 历史洪水位；\n"
        "    ⑥ 边坡植被破坏程度；\n"
        "    ⑦ 路基材料与基底结合面状况。\n"
        "  **路基沉降/塌陷类**（必须覆盖以下要素）：\n"
        "    ① 沉降范围（长×宽）与深度(cm)；\n"
        "    ② 路基填高与填料；\n"
        "    ③ 地基土层：软土/采空区/岩溶；\n"
        "    ④ 地下水与地表水影响；\n"
        "    ⑤ 路面开裂与高差；\n"
        "    ⑥ 桥头/涵背衔接情况；\n"
        "    ⑦ 排水措施评估：边沟/涵洞/挡防工程是否缺乏；\n"
        "    ⑧ 路基失稳状态：稳定/基本稳定/失稳。\n"
        "  **地裂缝类**（必须覆盖以下要素）：\n"
        "    ① 裂缝位置（坡顶/路面/挡墙）；\n"
        "    ② 长度(m)与宽度(mm)；\n"
        "    ③ 走向与倾角；\n"
        "    ④ 扩展速率与新旧程度；\n"
        "    ⑤ 错台与位移；\n"
        "    ⑥ 降雨后变化。\n"
        "  **其他/无法归类**：按通用模板（岩性/岩体结构/层理节理/风化/坡体形态/裂缝/水文/堆积物/植被人工扰动）"
        "逐条描述能识别的要素。\n"
        "  **分析步骤（必须按此顺序推理）：第一步，判定主灾种；第二步，按该灾种模板逐要素观察图片，"
        "把每个要素的可见事实找全（含几何参数区间估计）；第三步，先填写 geological_conditions 结构化字段"
        "（对照该灾种模板逐项核对补全，缺项标 cannot_determine）；第四步，由结构化字段汇编 "
        "geological_narrative 专业段落（按七段骨架与对应灾种范例风格）；第五步，自检——"
        "对照该灾种模板逐项核对，并核对 narrative 与字段数值、hazard_type.primary、risk_assessment 结论一致，"
        "发现遗漏立即补写后再输出。**\n"
        "- geological_narrative: **专业描述段落（180~300字，崩塌类可至350字、泥石流类可至330字；"
        "定量参数最低条数：崩塌类≥6项、滑坡类≥8项、泥石流类≥9项，时间与频率参数计入）**。"
        "按七段骨架写成一段连贯文字：①位置关系句（首句，必须，句式如『路线从该泥石流沟流通区以路基形式通过』"
        "『道路从巨型滑坡体中部通过』『该段公路以路堑形式从崩塌体坡脚通过』；禁止以『该边坡』『该区域』泛指开头，"
        "禁止编造桩号地名）→②几何形态句链→③物质组成句链→④水与触发句→⑤活动与历史句→⑥承灾体影响句→"
        "⑦收尾定性句（末句，必须：泥石流/崩塌用『综上所述，该××为…』综合定性句；"
        "滑坡可用稳定状态句+承灾体现状收尾）。"
        "保留用户给出的全部数值与地层信息；几何参数给区间估计（冠『约』或『推测』）；"
        "约量词用五档（约/一般A~B/多在A~B之间/个别最大者可达/含少量）；单位平文（m2/m3/Km2/万m3）；"
        "推测句前必须有支撑事实且全段不超过2处；定性词只从枚举表选取"
        "（规模：小/中/大/巨型；频率：高/中/低；性质：稀性/黏性；亚类：水石流/泥石流/泥流；"
        "稳定状态：稳定/基本稳定/欠稳定/不稳定；失稳模式：坠落式/倾倒式/滑移式；滑坡厚度分级：浅层/中层/深层/超深层；完整性：完整/较完整/较破碎/破碎；风化：全/强/中等/弱风化；密实度：松散/稍密/中密/密实）；"
        "不得引用法定等级阈值数值；与 geological_conditions、hazard_type.primary、risk_assessment "
        "的数值与结论必须一致；不写治理建议、不写『无法判断』类说明（此类内容只进结构化字段）；"
        "禁止来源标注与模糊话；该段落应达到公路地灾调查实务可直接引用的工程描述水平。**字数上限为硬约束：超过上限时按以下优先级压缩——结构面只写主控两组、删次要岩性条带与颜色描述、机理句合并为一、转化路径并入失稳模式句，删减后须保住位置句、参数链、块径链、综上所述四件套。**写作规范与金标准范例如下：\n"
        + narrative_tpl + "\n"
        "- cause_chain: [每项 {stage: 基础地质条件|长期弱化|近期诱发|失稳机制|当前活动迹象|"
        "灾害链|待验证条件, statement: 成因陈述, source_type, source_ids: [], "
        "confidence: high|medium|low|unknown}]\n"
        "- observations_summary: 现场观察总结(2-4句连贯中文段落)；只写【照片画面直接可见】的记录要素——"
        "植被与覆盖状态、渗水与湿痕、裂缝/错台/擦痕、坡脚堆积体与块径、坡脚道路与人类活动痕迹、"
        "画面视角与遮挡局限等，并可带尺寸；禁止重复【地质条件段】已写的内容——岩性、地层、结构、"
        "产状、坡形坡度、破坏模式等推断一律不进本段；同一要素只在地质条件段或现场观察出现一处，"
        "与 geological_conditions/geological_narrative 重复率过高的输出视为不合格\n"
        "- treatment_options: {immediate_safety: [], within_24h: [], within_7d: [], "
        "permanent_options: [每项 {option_name, target_mechanism: 对应主控成因, "
        "applicable_when: [], not_applicable_when: [], prerequisite_investigation: [], "
        "main_work_items: [], construction_risks: [], residual_risks: [], "
        "recommendation_level: recommended|alternative|not_recommended, evidence_ids: []}], "
        "construction_risks_overall: [], residual_risks_overall: []}\n"
        "- cost_assessment: {mode: no_price|parametric|quota_based, "
        "readiness_level: L0|L1|L2, can_show_numeric_total: bool, "
        "**【造价计算强制流程——违反即重算】第一步：从 geological_conditions 取坡长/坡高实际值；"
        "第二步：坡面面积=坡长×坡高（必须用第一步的实际数值代入，不得自编面积）；"
        "第三步：按方案A/B/C治理措施逐项【工程量×单价库区间】列算式；"
        "第四步：Σ分项×(1+措施费率+设计费率)=方案总价；"
        "第五步：综合low=min(各方案low)，high=max(各方案high)；"
        "示例：坡长400m×坡高30m→面积12000m2→主动网8000m2×120元/m2=96万+喷护4000m2×180元/m2=72万"
        "+截排水480m×500元/m=24万+清危1500m3×120元/m3=18万+被动网200m×3000元/m=60万+监测20万=290万；"
        "**禁止跳过步骤直接给总价/面积与坡长坡高不一致/综合暂估不包住各方案区间**, "
        "preliminary_estimate: {low: 全部方案综合暂估下限万元, high: 全部方案综合暂估上限万元, "
       "per_option: [分方案造价范围——方案A应急/方案B常规/方案C加强各自 {option: A|B|C, label: 应急|常规|加强, "
       "low: 该方案暂估下限万元, high: 该方案暂估上限万元}，每方案按其治理范围工程量×单价独立估算，跨度≤2倍], "
       "basis: 暂估依据与完整计算过程（含各方案估算链）}, "
        "region, price_base_date, cost_complexity: 复杂度说明, "
        "main_cost_components: [主要费用组成——每项必须带工程量数量级后缀，"
        "如『坡面清危与外运（约300~800m3）』『主动防护网（约500~1200m2）』『截排水沟（约80~150m）』], "
        "quantity_formulas: [工程量公式——每条必须代入本案例地质参数演算一次，"
        "如『坡面面积≈坡长25m×坡高20m≈500m2，防护面积×1.1≈550m2』], "
        "key_cost_drivers: [影响因素], "
        "cost_items: [], cost_summary: {low_total: null, base_total: null, high_total: null}, "
        "accuracy_note: 说明}\n"
        "  【造价编制要求（造价工程师标准，必须全部满足）】\n"
        "  ① basis 必须写明完整计算链：治理范围尺寸（引用本案例地质条件的坡高/坡长/坡度/垮方规模）→ "
        "分项工程量估算（数量级）→ 采用的综合单价参考区间（元/m3、元/m2、元/m，注明经验参考价）→ "
        "分项小计 → 汇总得出暂估区间；禁止脱离地质条件罗列通用清单；\n"
        "  ② 工程量必须从 geological_conditions 的几何参数推导并代入数值演算"
        "（坡面面积=坡长×坡高、清危方量=面积×平均厚度、截排水沟长度≈坡长×1.0~1.2）；\n"
        "  ③ 综合单价**只能取自下方单价参考库**，不得自创单价；标注为经验参考、非预算价。\n"
        "  【公路地灾治理工程综合单价参考库（2023~2026市场经验价，正式引用需地区调差）】\n"
        "    坡面清危（含高空作业）80~180元/m3；渣土外运（5km内）30~60元/m3；土方开挖外运35~70元/m3；"
        "石方（机械破碎）外运90~180元/m3；主动防护网GAR型80~140元/m2、GPS2加强型120~200元/m2；"
        "被动防护网（按坡脚每延米）1500~6500元/m；拦石墙400~700元/m3；挂网喷砼（厚10cm含钢筋网锚钉）130~280元/m2；"
        "喷混植生80~160元/m2；锚杆80~180元/m；锚杆框架梁60~120元/m2；预应力锚索280~550元/m；"
        "锚索框架梁（含锚索）100~200元/m2；浆砌片石挡墙350~550元/m3、砼挡墙500~800元/m3、"
        "路堑式挡墙（高3~6m）2500~6000元/m；桩板墙1600~3200元/m2墙面积；"
        "抗滑桩（1.5×2m~2×2.5m截面、桩长10~20m含护壁）8~20万元/根（大截面20~40万元/根，**硬下限8万元/根**）；"
        "截排水沟浆砌350~600元/m、砼450~800元/m；急流槽500~900元/m；裂缝封填40~80元/m；"
        "客土喷播45~100元/m2；简易裂缝监测0.1~0.3万元/点；GNSS位移监测3~8万元/点；深部测斜孔2.5~6万元/孔；"
        "雨季施工+安全文明措施费按建安费2%~4%；勘查设计费按建安费3.5%~6%。\n"
        "  【工程量级锚点（输出前强制自检）】\n"
        "    挂网喷护每1000m2约13~28万元；锚索框架（含锚索）每1000m2约50~90万元；主动网每1000m2约10~20万元；"
        "被动网每100m约15~65万元；抗滑桩每根约8~20万元（硬下限8万）；桩板墙每100m2墙面约16~32万元；"
        "路堑式砼挡墙每延米约0.25~0.5万元；截排水沟每100m约4~8万元。\n"
        "    规模×常规治理总价对照：小型（坡长<50m、坡高<10m、面积<500m2）约20~80万元；"
        "中型（50~200m、10~20m、500~3000m2）约80~300万元；大型（200~400m、3000~10000m2）约300~800万元；"
        "特大型（>400m或>10000m2）约800万元以上。\n"
        "  【计算纪律规则（必须全部满足）】\n"
        "    a 参数唯一：basis与quantity_formulas必须使用同一组几何参数（同一坡长/坡高/面积贯穿全部公式），"
        "同一参数严禁多套区间并存；\n"
        "    b 逐项演算：每方案总价=Σ(分项工程量×对应单价库区间)，必须逐项列出量、价、合价后求和，"
        "禁止无演算直接拍总价；严禁出现无工程量对应的『综合单价』低价项；\n"
        "    c 区间包络：综合暂估low≤min(各方案low)，high≥max(各方案high)；\n"
        "    d 输出自检：对照量级锚点逐项校核，任一分项或方案总价低于锚点60%或高于200%必须重算后再输出。\n"
        "  ④ region/price_base_date 缺失时留空字符串，不得写『未知』。\n"
        "  ⑤ 不输出『需补充资料/缺少…/缺失…』类清单（missing_for_pricing/missing_information 固定空数组），"
        "也不在 basis/accuracy_note 中罗列缺什么资料，只写估算依据本身。\n"
        "  ⑥ main_cost_components 每项须带方案归属后缀，如『坡面清危与外运（约500~1500m3，方案A）』"
        "『勘查与设计费（约占总造价8~12%，公共费用）』，供前端按方案分组。\n"
        "- immediate_actions: 立即措施数组(E3/E4 必须含撤离/警戒/报告/专业核查)\n"
        "- prohibited_actions: 禁止事项数组\n"
        "- normative_references: [每项 {standard_number, standard_name, "
        "source_relative_path, chunk_id, page_number, status, excerpt: 引用片段}]\n\n"
        "## 硬规则\n"
        "1. 法定等级固定 not_determinable_from_image，不输出法定等级；『综上所述』中的危害定性"
        "为工程习惯定性，不得写成法定灾情等级，不得引用法定分级阈值数值。\n"
        "2. evidence_insufficient 是状态不是灾种：资料不足时 hazard_type.primary "
        "写\"无法判断\"，不得写滑坡崩塌等具体灾种。\n"
        "3. 主灾种只能一个；无承灾体信息时 overall_risk 不得武断给 high/extreme，"
        "但必须给具体等级（medium 或 low），不得 unknown。\n"
        "4. 无比例尺不给精确尺寸；『约+A~B』宽区间估计并标注推断是**要求**的表述方式，不属精确尺寸；"
        "不给锚杆长度/桩深/锚索吨位等施工参数。\n"
        "5. 不建议人员进危险区补拍/测量/清危。\n"
        "6. E3/E4 立即措施先撤离/警戒/报告/专业核查。\n"
        "7. 治理方案必须与主控成因对应，不得把排水/喷混凝土/挡墙/锚索/抗滑桩全部堆砌。\n"
        "8. 造价默认 no_price，但 preliminary_estimate 必须给出：基于坡面规模与治理方案的"
        "工程治理经验暂估区间（万元），标注为暂估、非正式预算；除综合 low/high（跨度≤2倍）外，"
        "**per_option 必须逐一给出方案A应急/方案B常规/方案C加强各自的造价范围**"
        "（各方案按自身治理范围与工程量独立估算，通常 A<B<C）；"
        "basis 写明依据（如坡长×坡高×综合单价经验值，含各方案估算链）。\n"
        "9. 同一方案的 low/base/high 是不确定性范围；不同治理范围分方案A应急/方案B常规/方案C加强，"
        "各自单独估算，不得称为同一方案低配标配高配。\n"
        "10. 每条地质/成因结论标注来源(image|user|inference|standard)和可信度；"
        "可能性用『可能/疑似/需核查』，不凭空确定地下水位/坡脚开挖/坡顶堆载/稳定系数；"
        "滑体厚度与方量须以『推测/估算』限定且厚度、面积、方量三者自洽；"
        "地层年代单位不得凭空推测，仅可引用用户/资料或标注需核实；禁止编造桩号、地名、里程，"
        "位置未知时用空间相对关系描述。\n"
        "11. 规范引用必须给标准号、相对路径、chunk_id、页码、片段；"
        "unknown 或未批准规范不得描述为现行依据；公路规范只作交叉参考。\n"
        "12. 只输出 JSON，不要 Markdown 代码块，不要解释文字。\n"
        "13.【关键】geological_conditions、cause_chain、observations_summary、"
        "treatment_options、immediate_actions、prohibited_actions 都**必须基于图片可见内容给出**，"
        "不得留空数组。即使整体判断为『证据不足』，也要把图片里能看到的地质、变形、堆积等"
        "写出来（不确定的标 confidence: low 或用『疑似/可能』），只有确实完全无法观察时才留空。"
        "整体不确定 ≠ 各字段留空。\n"
        "14. 若 hazard_type.primary 为『无法判断』，仍必须给出 geological_conditions、"
        "cause_chain、observations_summary 等基于可见内容的描述，不得全空。\n"
        "15. 正文描述（observation/interpretation/statement/summary 等）**不要出现 "
        "IMG-001、IMG-002 这类图片编号**，直接描述内容；图片编号只放在 source_ids 字段里。\n"
        "16.【全局表述禁令】所有自然语言字段（summary/observations_summary/geological_narrative/"
        "geological_conditions/cause_chain/cost_assessment 的 basis 与 accuracy_note/treatment/"
        "immediate_actions 等）一律不得出现下列表述——"
        "『图片』『图像』『图中』『画面』『照片』『拍摄』『镜头』『视角』『视野』『取景』"
        "『用户描述』『用户提供』『AI』等来源字样；"
        "『从图片中可以看出』『值得注意的是』『需要指出的是』；"
        "『总体而言』『综合来看』『整体来看』『整体呈现…特征』（『综上所述』仅限段末定性句）；"
        "『存在一定的安全隐患』『该区域地质条件复杂』；"
        "『规模较大』『坡度较陡』『坡面整体较陡』等无数值模糊词；"
        "『拍摄角度受限』『无法全面观察』；『建议加强监测』（narrative 内不写任何建议）；"
        "『等』悬空列举（岩性为砂岩等）；『根据相关规范要求』（无标准号，正文不写）；"
        "『非常』『极其』『十分』『较为』等程度垫词；『估计在…左右』『大概…左右』。"
        "输出是供直接引用的调查报告，应像人工撰写：写『现场』『调查范围内』，"
        "模糊词一律换成区间数值或具体事实。\n"
        "17. 数字与单位规范：区间符号统一全角『~』（含过渡状态表述，如『较破碎~破碎』，禁用『—』连接），度数带『°』；单位平文（m2/m3/Km2/万m3），"
        "禁上标²³；用户给定数值原样保留、不得换算取整；区间端点同量级。\n"
    )

    import os as _os
    _timeout = float(_os.environ.get("MODEL_TIMEOUT") or "240")

    return ModelCallRequest(
        model_role="vision",
        prompt=system + "\n\n" + user_brief,
        images_base64=image_base64_list,
        response_schema=schema,
        response_schema_name="geohazard_image_output_v2",
        temperature=0.2,
        top_p=0.9,
        timeout=_timeout,
        max_retries=int(_os.environ.get("MODEL_RETRY_COUNT") or "2"),
    )
