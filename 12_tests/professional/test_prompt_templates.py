"""
12_tests/professional/test_prompt_templates.py - 灾种专业描述模板与金标准范例测试

不依赖真实模型调用；三层断言：
1. 函数级：build_vision_request().prompt 含全部灾种模板锚点、位置关系句式指令、
   "综上所述"综合定性句式、要素清单关键词、金标准范例首句前缀；
2. 文件级：hazard_narrative_templates.md 含 5 个范例锚点与写作规范（防止拼接绕过）；
3. 兜底级：_build_geo_narrative 升级后的三段式风格（位置引导句+维度重组+综上所述收尾），
   且不引入 output 之外的新事实（防编造红线）。
"""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from importlib import util as _u
_s = _u.spec_from_file_location("pb_tpl", str(ROOT / "03_core" / "prompt_builder.py"))
pb = _u.module_from_spec(_s)
sys.modules["pb_tpl"] = pb
_s.loader.exec_module(pb)

_s2 = _u.spec_from_file_location("app_tpl", str(ROOT / "13_backend" / "app.py"))
app = _u.module_from_spec(_s2)
sys.modules["app_tpl"] = app
_s2.loader.exec_module(app)

TEMPLATES_MD = (
    ROOT / "02_skills" / "geohazard_image_investigator_cn_v1" / "prompts"
    / "hazard_narrative_templates.md"
)


def _build_prompt() -> str:
    req = pb.build_vision_request(
        image_paths=[],
        metadata={"description": "公路边坡泥石流沟照片，请按灾种模板分析"},
        image_base64_list=[{"image_id": "IMG-001", "b64": "ZmFrZQ=="}],
    )
    return req.prompt


# ---------- 1. 函数级：prompt 内容锚点 ----------

def test_prompt_contains_all_hazard_templates():
    """prompt 必须含全部 7 个灾种模板锚点（防模板被误删）。"""
    prompt = _build_prompt()
    for anchor in pb.HAZARD_TEMPLATE_ANCHORS:
        assert anchor in prompt, f"缺少灾种模板锚点：{anchor}"


def test_prompt_contains_position_sentence_rules():
    """位置关系句式指令与禁编造桩号规则必须存在。"""
    prompt = _build_prompt()
    assert "位置关系" in prompt
    assert "以路基形式通过" in prompt
    assert "流通区" in prompt
    assert "圈椅型" in prompt
    assert "禁止编造桩号" in prompt


def test_prompt_contains_summary_clause_rule():
    """"综上所述"综合定性句式必须存在，且在 narrative 字段说明内再次出现。"""
    prompt = _build_prompt()
    assert "综上所述" in prompt
    idx_field = prompt.index("geological_narrative:")
    idx_clause = prompt.index("综上所述", idx_field)  # 字段说明之后必须再出现
    assert idx_clause > idx_field, "综上所述句式应位于 geological_narrative 字段说明之后"
    # 钉死各灾种强制句式的唯一完整串（防整句被删而关键词在别处出现导致漏检）
    assert "必须以『综上所述，该泥石流为XX规模、XX频率、危害XX、XX性、以XX为主的泥石流』句式收尾" in prompt
    assert "并以『综上所述』句收尾：规模等级" in prompt  # 崩塌⑫四件套
    assert "稳定状态句收尾" in prompt  # 滑坡收尾句式


def test_prompt_hazard_element_checklist_complete():
    """三灾种要素清单关键词完整（防清单缩水，关键处钉唯一完整串）。"""
    prompt = _build_prompt()
    debris = [
        "汇水面积", "纵坡", "主沟长", "冲沟宽", "固体物源", "一次冲出量",
        "稀性", "黏性", "水石流", "汛期流量较大", "泥痕", "爆发频率",
        "形成区/流通区/堆积区",  # ①位置关系三分区
        "水流侵蚀搬运型/崩滑堵沟型/溃决型",  # ⑧启动方式三分类
    ]
    landslide = [
        "前缘宽(m)/后缘宽(m)/纵向长(m)/前后缘高差(m)",  # ③几何四要素整串
        "圈椅型", "大孤石", "充填物", "密实度", "滑体方量", "下伏基岩",
        "稳定/基本稳定/欠稳定/不稳定",  # ⑨四分法整串
        "位置关系", "松散~稍密",
        "V≈(前缘宽+后缘宽)/2×纵长×平均厚度×形状系数(0.5~0.7)",  # ⑥自洽公式
        "浅层<10m、中层10~25m、深层25~50m、超深层>50m",  # ⑦厚度四级
    ]
    rockfall = [
        "坡高", "坡度", "基岩裸露", "裂隙", "风化", "块径", "承灾体",
        "坠落式/倾倒式/滑移式", "变形迹象", "凹腔",
        "危岩体长×宽×厚或体积区间(m3)",  # ⑨危岩体规模整串
        "顺坡向陡倾卸荷裂隙，倾角75~85°，间距3~5m",  # ⑥裂隙定量链示例
        "降雨入渗/差异风化/冻融/车辆振动与爆破/坡脚掏蚀",  # ⑩诱发主次排序整串
    ]
    for kw in debris:
        assert kw in prompt, f"泥石流模板缺关键词：{kw}"
    for kw in landslide:
        assert kw in prompt, f"滑坡模板缺关键词：{kw}"
    for kw in rockfall:
        assert kw in prompt, f"崩塌模板缺关键词：{kw}"


def test_prompt_contains_grading_tables():
    """分级速查表存在（滑坡规模四级、泥石流规模/频率/性质）。"""
    prompt = _build_prompt()
    assert "泥石流分级速查" in prompt
    assert "特大型" in prompt
    assert "GB/T 32864-2016五级" in prompt and "巨型≥1亿m3" in prompt
    assert "高频率" in prompt and "重现期<5年" in prompt


def test_prompt_contains_overlength_compression_rule():
    """超限降级压缩指令必须存在（总工终验V1.1收口项）。"""
    prompt = _build_prompt()
    assert "字数上限为硬约束" in prompt
    assert "删减后须保住位置句、参数链、块径链、综上所述四件套" in prompt


def test_prompt_contains_analysis_step_order():
    """分析步骤顺序必须为先字段后段落（防顺序回退）。"""
    prompt = _build_prompt()
    idx_step3 = prompt.index("先填写 geological_conditions 结构化字段")
    idx_step4 = prompt.index("由结构化字段汇编")
    assert idx_step4 > idx_step3


def test_prompt_contains_forbidden_rules():
    """禁令条目必须存在（断言条目本身而非词不存在——禁令会引用禁用词）。"""
    prompt = _build_prompt()
    for rule_kw in ("全局表述禁令", "禁止出现", "值得注意", "模糊话", "悬空列举"):
        assert rule_kw in prompt, f"缺少禁令条目：{rule_kw}"


def test_prompt_length_budget():
    """prompt 总长预算（防止模板无限膨胀稀释指令）。"""
    prompt = _build_prompt()
    assert len(prompt) < 32000, f"prompt 过长：{len(prompt)} 字符"


def test_narrative_examples_present_in_prompt():
    """5 个金标准范例首句前缀逐字注入 prompt（防范例丢失）。"""
    prompt = _build_prompt()
    prefixes = [
        "公路从危岩体坡脚以路堑形式通过",
        "公路从斜坡坡麓以半填半挖形式通过",
        "道路从巨型滑坡体中部通过",
        "道路从滑坡体前部通过",
        "路线从该泥石流沟流通区以路基形式通过",
    ]
    for p in prefixes:
        assert p in prompt, f"金标准范例缺失：{p}"


def test_gold_standard_values_intact():
    """金标准范例数值未被擅动（此前曾发生纵坡/冲出量/岩性被改的事故）。"""
    prompt = _build_prompt()
    for v in ("汇水面积约10Km2", "沟道纵坡30~50°", "冲沟宽3~5m",
              "一次冲出量约1000m3", "中厚层状石英片岩", "块碎石粒径多在20~100cm之间"):
        assert v in prompt, f"金标准数值被改动：{v}"


# ---------- 2. 文件级：模板 md 双保险 ----------

def test_templates_file_loadable_and_anchored():
    """模板 md 含 5 个范例锚点、写作规范与'综上所述'句式。"""
    text = pb.load_narrative_templates()
    assert text, "hazard_narrative_templates.md 读取为空"
    assert "范例一（崩塌·岩质）" in text
    assert "范例二（崩塌·强风化剥落型/土质）" in text
    assert "范例三（滑坡·基本稳定·特大型，金标准原文）" in text
    assert "范例四（滑坡·欠稳定·中型）" in text
    assert "范例五（泥石流，金标准原文）" in text
    assert "七段骨架" in text
    assert "位置关系句" in text
    assert "综上所述" in text
    assert "约量词五档" in text


def test_templates_missing_file_safe(tmp_path):
    """模板文件意外缺失时 load_narrative_templates 返回空串不抛错。"""
    orig = pb.NARRATIVE_TEMPLATES_PATH
    try:
        pb.NARRATIVE_TEMPLATES_PATH = tmp_path / "not_exist.md"
        assert pb.load_narrative_templates() == ""
        # build 仍可用（仅丢范例注入）
        req = pb.build_vision_request(
            image_paths=[], metadata=None,
            image_base64_list=[{"image_id": "IMG-001", "b64": "ZmFrZQ=="}],
        )
        assert "geological_narrative" in req.prompt
    finally:
        pb.NARRATIVE_TEMPLATES_PATH = orig


def test_templates_file_exists_on_disk():
    assert TEMPLATES_MD.exists(), "hazard_narrative_templates.md 文件不存在"


# ---------- 3. 兜底级：_build_geo_narrative 三段式风格与防编造 ----------

def _fallback_output():
    return {
        "hazard_type": {
            "primary": "崩塌/危岩/落石",
            "dominant_threat": "局部危岩掉块威胁坡脚通行车辆与行人",
        },
        "risk_assessment": {
            "overall_risk": {"level": "medium", "rationale": "x"},
        },
        "geological_conditions": [
            {"dimension": "坡体形态", "observation": "自然陡坡，坡高约20~30m，坡度约65~75°",
             "interpretation": "陡立临空条件利于危岩发育"},
            {"dimension": "岩性", "observation": "中厚层状砂岩夹泥岩，基岩裸露",
             "interpretation": "软硬互层差异风化明显"},
            {"dimension": "风化卸荷", "observation": "表层2~3m风化破碎，坡面中下部见凹腔",
             "interpretation": ""},
        ],
    }


def test_fallback_narrative_has_lead_and_summary():
    """兜底 narrative 含位置引导句与'综上所述'收尾句。"""
    narr = app._build_geo_narrative(_fallback_output())
    assert narr.startswith("该段公路内侧边坡"), "兜底narrative应以位置引导句开头"
    assert "综上所述" in narr
    assert narr.rstrip().endswith("。")


def test_fallback_narrative_no_fabrication():
    """综上所述句中的灾种/威胁/等级词必须来自 output 已有字段。"""
    out = _fallback_output()
    narr = app._build_geo_narrative(out)
    # primary 原文出现
    assert "崩塌/危岩/落石" in narr
    # dominant_threat 原文出现
    assert "局部危岩掉块威胁坡脚通行车辆与行人" in narr
    # 风险等级中文由 level=medium 映射
    assert "综合风险中等" in narr
    # 不引入 output 中不存在的等级词
    assert "综合风险高" not in narr
    assert "综合风险极高" not in narr


def test_fallback_narrative_keeps_numbers():
    """兜底 narrative 保留 observation 中的区间数值。"""
    narr = app._build_geo_narrative(_fallback_output())
    for v in ("20~30m", "65~75°", "2~3m"):
        assert v in narr, f"兜底narrative丢失数值：{v}"


def test_fallback_narrative_length_guard():
    """超长中段被压缩，总长不超过保护上限。"""
    out = _fallback_output()
    out["geological_conditions"] = [
        {"dimension": f"维度{i}", "observation": f"超长观察事实{i}" * 30, "interpretation": ""}
        for i in range(20)
    ]
    narr = app._build_geo_narrative(out)
    assert len(narr) <= 460  # 400 预算 + 句号截断余量


def test_model_native_narrative_priority():
    """模型原生 narrative 存在时原样优先（回归锁）。"""
    out = _fallback_output()
    out["geological_narrative"] = "模型原生段落，应原样保留。"
    assert app._build_geo_narrative(out) == "模型原生段落，应原样保留。"


def test_fallback_narrative_unknown_primary():
    """primary 为无法判断时不编造灾种名。"""
    out = _fallback_output()
    out["hazard_type"]["primary"] = "无法判断"
    narr = app._build_geo_narrative(out)
    assert "隐患点" not in narr  # 不拼接"该处为XX隐患点"式灾种断言
    assert "需结合现场核查确定" in narr


def test_fallback_narrative_no_ai_markers():
    """兜底句式模板不使用会触发 AI 清洗的措辞。"""
    out = _fallback_output()
    narr = app._build_geo_narrative(out)
    for bad in ("图片", "图像", "图中", "画面", "用户", "AI", "拍摄"):
        assert bad not in narr, f"兜底narrative含内部视角字样：{bad}"


def test_clean_ai_markers_covers_photo_terms():
    """"照片"系列内部视角字样必须被清洗（曾发生"照片可见水面"穿透事故）。"""
    mock = {
        "hazard_type": {"primary": "泥石流", "dominant_threat": "冲毁路基"},
        "risk_assessment": {"overall_risk": {"level": "medium"}},
        "geological_conditions": [
            {"dimension": "水文渗水", "observation": "沟内有常年流水，照片可见水面", "interpretation": ""},
        ],
    }
    out = app._normalize_output(dict(mock))
    narr = out.get("geological_narrative", "")
    for bad in ("照片", "图片", "图像", "图中", "画面"):
        assert bad not in narr, f"清洗后仍含内部视角字样：{bad}"
    assert "水面" in narr  # 事实本身保留


def test_prompt_per_option_cost_instructions():
    """分方案造价指令：per_option 必须给 A/B/C 各自范围；不再要求 missing_for_pricing。"""
    prompt = _build_prompt()
    assert "per_option 必须逐一给出方案A应急/方案B常规/方案C加强各自的造价范围" in prompt
    assert "per_option: [分方案造价范围" in prompt
    assert "missing_for_pricing: [估价需补资料]" not in prompt, "不应再要求输出需补充资料清单"
    assert "⑤ 不输出『需补充资料/缺少…/缺失…』类清单" in prompt
    assert "⑥ main_cost_components 每项须带方案归属后缀" in prompt


def test_normalize_cost_per_option_and_missing_stripped():
    """后端归一化：per_option_estimates 整形透传；missing 两字段强制清空。"""
    ca = {
        "mode": "no_price",
        "preliminary_estimate": {
            "low": 15, "high": 300, "basis": "x",
            "per_option": [
                {"option": "A", "label": "应急", "low": 15, "high": 30},
                {"key": "B", "low": "40", "high": 80},
                {"option": "C", "low": 300, "high": 150},  # 故意反序→应交换
                {"option": "D", "low": 1, "high": 2},      # 非法→丢弃
            ],
        },
        "missing_for_pricing": ["地区单价"], "missing_information": ["清单"],
    }
    out = app._normalize_cost(ca, {})
    assert out["missing_for_pricing"] == [] and out["missing_information"] == []
    po = out["per_option_estimates"]
    assert [(o["key"], o["label"], o["low"], o["high"]) for o in po] == [
        ("A", "应急", 15.0, 30.0), ("B", "常规", 40.0, 80.0), ("C", "加强", 150.0, 300.0)]


def test_prompt_cost_price_library_anchors():
    """造价单价参考库关键锚点必须存在（防低价跑偏回归）。"""
    prompt = _build_prompt()
    for kw in (
        "公路地灾治理工程综合单价参考库",
        "抗滑桩（1.5×2m~2×2.5m截面、桩长10~20m含护壁）8~20万元/根",
        "硬下限8万元/根",
        "被动防护网（按坡脚每延米）1500~6500元/m",
        "锚索框架梁（含锚索）100~200元/m2",
        "挂网喷砼（厚10cm含钢筋网锚钉）130~280元/m2",
        "路堑式挡墙（高3~6m）2500~6000元/m",
    ):
        assert kw in prompt, f"单价库缺锚点：{kw}"


def test_prompt_cost_magnitude_anchors():
    """工程量级锚点与规模对照表必须存在。"""
    prompt = _build_prompt()
    assert "工程量级锚点（输出前强制自检）" in prompt
    assert "挂网喷护每1000m2约13~28万元" in prompt
    assert "锚索框架（含锚索）每1000m2约50~90万元" in prompt
    assert "大型（200~400m、3000~10000m2）约300~800万元" in prompt
    assert "低于锚点60%或高于200%必须重算" in prompt


def test_prompt_cost_discipline_rules():
    """计算纪律：参数唯一/逐项演算/区间包络。"""
    prompt = _build_prompt()
    assert "计算纪律规则（必须全部满足）" in prompt
    assert "同一参数严禁多套区间并存" in prompt
    assert "禁止无演算直接拍总价" in prompt
    assert "综合暂估low≤min(各方案low)，high≥max(各方案high)" in prompt


def test_user_case_price_sanity():
    """用户案例（坡长400m×坡高25m≈治理6000m2）数值演算：新单价库下A/B/C应达百万/数百万级。
    造价专家复核结论：A约80~150万、B约200~400万、C约450~900万。"""
    # 按单价库区间取中间值演算（元），锁定量级：A≥80万、B≥150万、C≥250万
    # A应急：清危1200m3×100 + 被动网200m×3000 + 截排水450m×450 + 简易监测15点×2000
    a_mid = (1200 * 100) + (200 * 3000) + (450 * 450) + (15 * 2000)
    # B常规：挂网喷护4000m2×200 + 主动网4000m2×110 + 截排水480m×600 + GNSS4点×50000 + 测斜2孔×40000
    b_mid = (4000 * 200) + (4000 * 110) + (480 * 600) + (4 * 50000) + (2 * 40000)
    # C加强：锚索框架3000m2×150 + 抗滑桩14根×140000 + 挡墙110m×4000
    c_mid = (3000 * 150) + (14 * 140000) + (110 * 4000)
    assert a_mid >= 80 * 10000, f"A方案量级应≥80万，实算{a_mid/10000:.0f}万（原错误输出8~15万）"
    assert b_mid >= 150 * 10000, f"B方案量级应≥150万，实算{b_mid/10000:.0f}万（原错误输出25~45万）"
    assert c_mid >= 250 * 10000, f"C方案量级应≥250万，实算{c_mid/10000:.0f}万（原错误输出60~95万）"
