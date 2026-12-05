"""
03_core/intake_split.py - 用户描述拆分（V2.1 任务书第四节）

按任务书要求，将用户照片下方的简短描述（<= 300 字）拆为 5 类：
- reported_facts          用户报告的事实
- historical_context      时间、降雨、历史变化
- exposure_context        人员、道路、房屋
- user_hypothesis         用户自己的灾种判断
- cost_context            用户提供的造价信息

约束：
- 关键词 + 规则实现（不依赖 LLM，避免产生不真实字段）
- 拆分结果与原描述互斥（每个 token 只能落一类）
- 用户主观判断保留于 user_hypothesis；不得将其直接作为 AI 最终结论
- 与图片冲突时由 stage_h 注明，不在本模块处理
"""

from __future__ import annotations
import re
from typing import Dict, List, Set, Tuple


# 关键词词典（故意非穷举、可扩展）
KEYWORDS = {
    "historical_context": [
        "昨天", "前天", "今天", "今早", "昨晚", "上周", "三天前", "一周前",
        "雨后", "下雨", "暴雨", "降雨", "连日", "今年", "去年", "刚刚", "现在", "之前",
        "以前", "曾经", "以前没有", "最近", "刚发现",
    ],
    "exposure_context": [
        "村", "村民", "住户", "人员", "工人", "行人", "车辆", "小车", "车",
        "住户", "学生", "医院", "学校", "村道", "公路", "高速", "铁路",
        "桥", "管线", "电塔", "变压器", "通信塔",
        "我家", "我们", "旁边", "对面", "附近", "后山",
    ],
    "user_hypothesis": [
        "我觉得", "我认为", "可能是", "应该是", "估计", "怀疑", "感觉像",
        "看起来", "可能是", "也许", "是不是", "是不是", "是滑坡吗",
        "是不是滑坡", "是不是危岩", "应该不是", "好像是", "应该属于",
    ],
    "cost_context": [
        "预算", "造价", "费用", "成本", "大约", "估计要", "要花", "投资",
        "万元", "亿元", "元", "单价", "定额", "基价", "工料", "人材机",
        "项目地点", "工程地点", "在四川", "在云南", "在贵州", "在重庆",
    ],
}

# 默认归类（不在任何关键词 → reported_facts 的剩余部分）
DEFAULT_BUCKET = "reported_facts"

# 早停：当某个 token 不能归类，保留在 default
def _split_tokens(description: str) -> List[str]:
    """将描述拆分为 token 序列；中文按标点切，英文按空格。"""
    if not description:
        return []
    parts = re.split(r"[，。；,;\n\t]+", description)
    return [p.strip() for p in parts if p.strip()]


def split_description(description: str) -> Dict[str, List[str]]:
    """分类拆分为 5 个容器。返回的每个容器为有序的 token 列表。"""
    if description is None:
        description = ""
    if len(description) > 300:
        description = description[:300]

    out: Dict[str, List[str]] = {
        "reported_facts": [],
        "historical_context": [],
        "exposure_context": [],
        "user_hypothesis": [],
        "cost_context": [],
    }
    used: Set[int] = set()
    tokens = _split_tokens(description)
    n = len(tokens)
    # 第一轮：明确分类（priority: user_hypothesis > cost_context > historical_context > exposure_context）
    order = ["user_hypothesis", "cost_context", "historical_context", "exposure_context"]
    for i, t in enumerate(tokens):
        if i in used:
            continue
        for bucket in order:
            for kw in KEYWORDS[bucket]:
                if kw in t:
                    out[bucket].append(t)
                    used.add(i)
                    break
            if i in used:
                break
    # 剩余 → reported_facts
    for i, t in enumerate(tokens):
        if i not in used:
            out[DEFAULT_BUCKET].append(t)

    return out


def build_intake_payload(description: str, location: str = "", capture_time: str = "") -> Dict[str, object]:
    """聚合 payload：5 类拆分 + 长度校验 + 占位提示信息。"""
    split = split_description(description or "")
    n_tokens = sum(len(v) for v in split.values())
    return {
        "version": "2.1.0",
        "raw_description": description or "",
        "raw_location": location or "",
        "raw_capture_time": capture_time or "",
        "char_count": len(description or ""),
        "token_count": n_tokens,
        "split": split,
        "disclaimers": [
            "主观判断不得作为 AI 最终结论。",
            "当图片证据与用户描述存在差异，系统应显示提示并要求补充资料或人工核查。",
        ] if description else [],
    }


def check_split_against_image_conflict(
    split_payload: Dict[str, object],
    image_quality: str,
) -> Dict[str, object]:
    """当图片不可用 / unusable 时，如果 split 中包含 user_hypothesis 或 cost_context 结论性内容，
    必须提示冲突。
    """
    sp = split_payload.get("split", {})
    has_user_hyp = bool(sp.get("user_hypothesis"))
    has_cost_ctx = bool(sp.get("cost_context"))
    conflict = image_quality in ("unusable", "description_only") and (has_user_hyp or has_cost_ctx)
    return {
        "conflict": conflict,
        "message": "图片证据与用户描述存在差异，需要补充资料或人工核查。" if conflict else "",
    }


if __name__ == "__main__":
    demo = "前天暴雨后我家后面的山上掉了几块石头，可能是个滑坡，村道边上有村民房屋。"
    print(build_intake_payload(demo, location="四川甘孜", capture_time="2026-07-25"))
